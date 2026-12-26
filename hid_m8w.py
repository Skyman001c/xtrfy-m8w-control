"""Win32 ctypes HID & EEPROM controller for Cherry Xtrfy M8 Wireless.

Supports both USB-C wired mode (VID 0x25A7 / PID 0xFA49) and the 2.4 GHz wireless
receiver (VID 0x25A7 / PID 0xFA48) over the 17-byte CompX CX52850 vendor HID protocol.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

VENDOR_ID = 0x25A7
PID_WIRED = 0xFA49
PID_WIRELESS = 0xFA48
KNOWN_PIDS = {
    PID_WIRED: ("wired", "USB-C Kabel"),
    PID_WIRELESS: ("wireless", "2,4 GHz Wireless"),
}

FEATURE_USAGE_PAGE = 0xFF02
FEATURE_USAGE = 0x0002
INPUT_USAGE_PAGE = 0xFF01
INPUT_USAGE = 0x0000

REPORT_ID_TX = 0x08
REPORT_ID_RX = 0x09
PACKET_LEN = 17
MAX_CHUNK = 10
CONFIG_SIZE = 0xC0

CMD_HANDSHAKE = 0x01
CMD_PC_DRIVER_STATUS = 0x02
CMD_ONLINE = 0x03
CMD_BATTERY = 0x04
CMD_WRITE_EEPROM = 0x07
CMD_READ_EEPROM = 0x08
CMD_STATUS_CHANGED = 0x0A
CMD_GET_PROFILE = 0x0E

POLLING_TO_CODE = {1000: 0x01, 500: 0x02, 250: 0x04, 125: 0x08}
CODE_TO_POLLING = {v: k for k, v in POLLING_TO_CODE.items()}

ADDR_POLLING = 0x00
ADDR_STAGE_COUNT = 0x02
ADDR_ACTIVE_STAGE = 0x04
ADDR_LOD = 0x0A
ADDR_DPI = 0x0C
ADDR_DPI_COLOR = 0x2C
ADDR_DPI_LIGHT = 0x4C
ADDR_BUTTONS = 0x60
ADDR_DEBOUNCE = 0xA9
ADDR_MOTION_SYNC = 0xAB
ADDR_SLEEP = 0xAD
ADDR_ANGLE_SNAP = 0xAF
ADDR_RIPPLE = 0xB1
ADDR_PEAK_ENABLE = 0xB5

BUTTON_SLOT_NAMES = [
    "Linksklick (LMB)",
    "Rechtsklick (RMB)",
    "Mittelklick (MMB)",
    "Seitentaste Zurück (X1)",
    "Seitentaste Vorwärts (X2)",
    "Unterseite / DPI-Taste",
]

SAFE_RESTORE_RANGES = [
    (0x00, 0x06),
    (0x0A, 0x4C),
    (0xA9, 0xB3),
    (0xB5, 0xB7),
]

_BASE_DIR = Path(__file__).resolve().parent
DEFAULT_BACKUP_DIR = _BASE_DIR / "backups"
CACHE_FILE_NAME = "eeprom_last_known.json"
INITIAL_BACKUP_NAME = "eeprom_backup_initial.json"

_TX_GAP_S = 0.012  # CompX wireless receivers drop packets faster than ~8 ms

_GENERIC_RW = 0xC0000000
_FILE_SHARE_RW = 0x00000003
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000
_INVALID_HANDLE_VALUE = wt.HANDLE(-1).value
_ERROR_IO_PENDING = 997
_WAIT_OBJECT_0 = 0
_DIGCF_PRESENT = 0x02
_DIGCF_DEVICEINTERFACE = 0x10


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wt.ULONG),
        ("VendorID", wt.USHORT),
        ("ProductID", wt.USHORT),
        ("VersionNumber", wt.USHORT),
    ]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("NumberLinkCollectionNodes", wt.USHORT),
        ("NumberInputButtonCaps", wt.USHORT),
        ("NumberInputValueCaps", wt.USHORT),
        ("NumberInputDataIndices", wt.USHORT),
        ("NumberOutputButtonCaps", wt.USHORT),
        ("NumberOutputValueCaps", wt.USHORT),
        ("NumberOutputDataIndices", wt.USHORT),
        ("NumberFeatureButtonCaps", wt.USHORT),
        ("NumberFeatureValueCaps", wt.USHORT),
        ("NumberFeatureDataIndices", wt.USHORT),
    ]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]


_setupapi = ctypes.windll.setupapi
_hid = ctypes.windll.hid
_kernel32 = ctypes.windll.kernel32
_setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_kernel32.CreateFileW.restype = wt.HANDLE
_kernel32.CreateEventW.restype = wt.HANDLE


def checksum(data: bytes | bytearray | list[int]) -> int:
    return (0x55 - sum(data)) & 0xFF


def group_valid(data: bytes | bytearray | list[int]) -> bool:
    return (sum(data) & 0xFF) == 0x55


def pair_bytes(value: int) -> bytes:
    v = value & 0xFF
    return bytes([v, checksum([v])])


def decode_dpi(x_lo: int, ex: int) -> int:
    raw = x_lo | (((ex >> 6) & 0x03) << 8)
    return (raw + 1) * 50


def encode_dpi(dpi: int) -> bytes:
    clamped = max(50, min(26000, int(dpi)))
    stepped = round(clamped / 50) * 50
    raw = max(0, (stepped // 50) - 1)
    lo = raw & 0xFF
    hi = (raw >> 8) & 0x03
    ex = ((hi << 2) | (hi << 6)) & 0xFF
    chk = checksum([lo, lo, ex])
    return bytes([lo, lo, ex, chk])


def encode_rgb(hex_color: str) -> bytes:
    s = hex_color.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Ungültiger Hex-Farbwert: {hex_color!r}")
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    return bytes([r, g, b, checksum([r, g, b])])


def decode_button_action(code: int, p1: int, p2: int) -> dict[str, Any]:
    mapping = {
        (0, 0): "Deaktiviert",
        (1, 0x01): "Linksklick",
        (1, 0x02): "Rechtsklick",
        (1, 0x04): "Mittelklick",
        (1, 0x08): "Zurück (X1)",
        (1, 0x10): "Vorwärts (X2)",
        (2, 1): "DPI wechseln",
        (2, 2): "DPI hoch",
        (2, 3): "DPI runter",
        (3, 1): "Scroll links",
        (3, 2): "Scroll rechts",
        (7, 0): "Polling-Rate wechseln",
        (11, 1): "Scroll hoch",
        (11, 2): "Scroll runter",
    }
    label = mapping.get((code, p1), f"Benutzerdefiniert (0x{code:02X}/0x{p1:02X}/0x{p2:02X})")
    return {"code": code, "p1": p1, "p2": p2, "label": label}


def build_packet(cmd: int, addr: int = 0, payload: bytes = b"", length: int | None = None) -> bytes:
    if len(payload) > MAX_CHUNK:
        raise ValueError(f"Payload darf maximal {MAX_CHUNK} Bytes sein")
    pkt = bytearray(PACKET_LEN)
    pkt[0] = REPORT_ID_TX
    pkt[1] = cmd & 0xFF
    pkt[3] = (addr >> 8) & 0xFF
    pkt[4] = addr & 0xFF
    pkt[5] = len(payload) if length is None else (length & 0xFF)
    pkt[6 : 6 + len(payload)] = payload
    pkt[16] = checksum(pkt[:16])
    return bytes(pkt)


def _enumerate_candidates() -> list[dict[str, Any]]:
    """Enumerate all VID_25A7 HID devices that expose the 17-byte CompX vendor channel."""
    hid_guid = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(hid_guid))
    hdev = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(hid_guid), None, None, _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE
    )
    if not hdev:
        return []

    vid_needle = f"vid_{VENDOR_ID:04x}"
    by_pid: dict[int, dict[str, Any]] = {}
    try:
        idx = 0
        while True:
            did = _SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(did)
            if not _setupapi.SetupDiEnumDeviceInterfaces(
                ctypes.c_void_p(hdev), None, ctypes.byref(hid_guid), idx, ctypes.byref(did)
            ):
                break
            idx += 1
            req = wt.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                ctypes.c_void_p(hdev), ctypes.byref(did), None, 0, ctypes.byref(req), None
            )
            if req.value == 0:
                continue
            buf = ctypes.create_string_buffer(req.value)
            cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = cb_detail
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                ctypes.c_void_p(hdev), ctypes.byref(did), buf, req.value, None, None
            ):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            if vid_needle not in path.lower():
                continue
            h = _kernel32.CreateFileW(path, 0, _FILE_SHARE_RW, None, _OPEN_EXISTING, 0, None)
            if h == _INVALID_HANDLE_VALUE:
                continue
            try:
                attrs = _HIDD_ATTRIBUTES()
                attrs.Size = ctypes.sizeof(attrs)
                if not _hid.HidD_GetAttributes(h, ctypes.byref(attrs)):
                    continue
                if attrs.VendorID != VENDOR_ID:
                    continue
                pid = int(attrs.ProductID)
                prod = ctypes.create_unicode_buffer(128)
                prod_str = prod.value if _hid.HidD_GetProductString(h, prod, 256) else ""
                is_known = pid in KNOWN_PIDS
                is_xtrfy_name = "xtrfy" in prod_str.lower() or "m8w" in prod_str.lower()
                if not (is_known or is_xtrfy_name):
                    continue

                entry = by_pid.setdefault(pid, {
                    "pid_int": pid,
                    "pid": f"0x{pid:04X}",
                    "vid": f"0x{VENDOR_ID:04X}",
                    "version": f"0x{attrs.VersionNumber:04X}",
                    "product": prod_str or "Xtrfy M8W",
                    "feature_path": None,
                    "input_path": None,
                })
                if prod_str and not entry["product"]:
                    entry["product"] = prod_str

                pp = ctypes.c_void_p()
                caps = _HIDP_CAPS()
                if _hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
                    _hid.HidP_GetCaps(pp, ctypes.byref(caps))
                    _hid.HidD_FreePreparsedData(pp)
                    if (
                        caps.UsagePage == FEATURE_USAGE_PAGE
                        and caps.Usage == FEATURE_USAGE
                        and caps.FeatureReportByteLength == PACKET_LEN
                    ):
                        entry["feature_path"] = path
                    elif (
                        caps.UsagePage == INPUT_USAGE_PAGE
                        and caps.Usage == INPUT_USAGE
                        and caps.InputReportByteLength == PACKET_LEN
                    ):
                        entry["input_path"] = path
            finally:
                _kernel32.CloseHandle(h)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(ctypes.c_void_p(hdev))

    valid = [e for e in by_pid.values() if e["feature_path"] and e["input_path"]]
    for e in valid:
        pid = e["pid_int"]
        if pid in KNOWN_PIDS:
            mode, label = KNOWN_PIDS[pid]
        elif "receiver" in e["product"].lower():
            mode, label = "wireless", "2,4 GHz Wireless"
        else:
            mode, label = "wired", "USB-C Kabel"
        e["connection_mode"] = mode
        e["connection_label"] = label
    # Prefer wired (PID_FA49) when both cable and wireless receiver are plugged in
    valid.sort(key=lambda e: (0 if e["pid_int"] == PID_WIRED else 1 if e["pid_int"] == PID_WIRELESS else 2, e["pid_int"]))
    return valid


def discover_interfaces() -> dict[str, Any]:
    """Return the active Xtrfy M8W HID endpoint (prefers USB-C wired, falls back to 2.4 GHz wireless)."""
    candidates = _enumerate_candidates()
    if candidates:
        return candidates[0]
    return {
        "pid_int": None,
        "pid": None,
        "vid": f"0x{VENDOR_ID:04X}",
        "version": None,
        "product": None,
        "feature_path": None,
        "input_path": None,
        "connection_mode": None,
        "connection_label": None,
    }


class XtrfyM8WError(RuntimeError):
    pass


class XtrfyM8W:
    """Thread-safe controller for the Cherry Xtrfy M8 Wireless (wired & 2.4 GHz wireless)."""

    def __init__(self, backup_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._backup_dir = backup_dir or DEFAULT_BACKUP_DIR

    def _with_handles(self, fn):
        with self._lock:
            info = discover_interfaces()
            fp = info["feature_path"]
            ip = info["input_path"]
            if not fp or not ip:
                raise XtrfyM8WError(
                    "Xtrfy M8 Wireless weder per USB-C Kabel (25A7:FA49) noch per 2,4 GHz Dongle (25A7:FA48) gefunden."
                )
            hf = _kernel32.CreateFileW(fp, _GENERIC_RW, _FILE_SHARE_RW, None, _OPEN_EXISTING, 0, None)
            if hf == _INVALID_HANDLE_VALUE:
                raise XtrfyM8WError(f"Feature-Interface konnte nicht geöffnet werden (Win32 {_kernel32.GetLastError()}).")
            hi = _kernel32.CreateFileW(
                ip, _GENERIC_RW, _FILE_SHARE_RW, None, _OPEN_EXISTING, _FILE_FLAG_OVERLAPPED, None
            )
            if hi == _INVALID_HANDLE_VALUE:
                _kernel32.CloseHandle(hf)
                raise XtrfyM8WError(f"Input-Interface konnte nicht geöffnet werden (Win32 {_kernel32.GetLastError()}).")
            try:
                return fn(hf, hi, info)
            finally:
                _kernel32.CloseHandle(hi)
                _kernel32.CloseHandle(hf)

    @staticmethod
    def _read_packet(hi: int, timeout_ms: int = 450) -> bytes | None:
        rb = (ctypes.c_ubyte * PACKET_LEN)()
        read = wt.DWORD(0)
        ov = _OVERLAPPED()
        ev = _kernel32.CreateEventW(None, True, False, None)
        if not ev:
            return None
        ov.hEvent = ev
        try:
            ok = _kernel32.ReadFile(hi, rb, PACKET_LEN, ctypes.byref(read), ctypes.byref(ov))
            if not ok:
                err = _kernel32.GetLastError()
                if err != _ERROR_IO_PENDING:
                    return None
                wait = _kernel32.WaitForSingleObject(ev, timeout_ms)
                if wait == _WAIT_OBJECT_0:
                    _kernel32.GetOverlappedResult(hi, ctypes.byref(ov), ctypes.byref(read), False)
                    ok = True
                else:
                    _kernel32.CancelIo(hi)
                    return None
            if ok and read.value >= PACKET_LEN:
                return bytes(rb[:PACKET_LEN])
            return None
        finally:
            _kernel32.CloseHandle(ev)

    @classmethod
    def _xfer(
        cls,
        hf: int,
        hi: int,
        cmd: int,
        addr: int = 0,
        payload: bytes = b"",
        length: int | None = None,
        timeout_ms: int = 700,
        retries: int = 3,
        allow_bad_checksum: bool = False,
    ) -> bytes:
        tx = build_packet(cmd, addr=addr, payload=payload, length=length)
        sb = (ctypes.c_ubyte * PACKET_LEN)(*tx)
        last_err = "Keine Antwort vom Gerät."
        match_addr = cmd in (CMD_READ_EEPROM, CMD_WRITE_EEPROM)
        for attempt in range(retries):
            if not _hid.HidD_SetFeature(hf, sb, PACKET_LEN):
                last_err = f"HidD_SetFeature fehlgeschlagen (Win32 {_kernel32.GetLastError()})."
                time.sleep(0.03)
                continue
            time.sleep(_TX_GAP_S)
            deadline = time.monotonic() + (timeout_ms / 1000.0)
            while time.monotonic() < deadline:
                remaining_ms = max(80, int((deadline - time.monotonic()) * 1000))
                rx = cls._read_packet(hi, timeout_ms=min(remaining_ms, 350))
                if rx is None:
                    break
                if rx[0] not in (REPORT_ID_TX, REPORT_ID_RX):
                    continue
                if rx[1] == CMD_STATUS_CHANGED and cmd != CMD_STATUS_CHANGED:
                    # Skip unsolicited device status notifications
                    continue
                if rx[1] != (cmd & 0xFF):
                    continue
                if match_addr and ((rx[3] << 8) | rx[4]) != (addr & 0xFFFF):
                    continue
                if not allow_bad_checksum and not group_valid(rx[:PACKET_LEN]):
                    last_err = f"Ungültige Antwort-Checksumme: {rx.hex(' ')}"
                    break
                return rx
            time.sleep(0.04 * (attempt + 1))
        raise XtrfyM8WError(f"Befehl 0x{cmd:02X} @0x{addr:04X}: {last_err}")

    @classmethod
    def _wireless_handshake(cls, hf: int, hi: int, info: dict[str, Any]) -> None:
        if info.get("connection_mode") != "wireless":
            return
        try:
            cls._xfer(
                hf,
                hi,
                CMD_HANDSHAKE,
                payload=os.urandom(4),
                length=8,
                timeout_ms=500,
                retries=2,
            )
        except XtrfyM8WError:
            pass

    @staticmethod
    def _parse_battery(bat_rx: bytes) -> tuple[int | None, bool]:
        if bat_rx[2] != 0x00:
            return None, False
        raw_pct = int(bat_rx[6])
        if raw_pct <= 0:
            return None, bool(bat_rx[7] != 0x00)
        pct = raw_pct * 10 if raw_pct <= 10 else min(100, raw_pct)
        charging = bat_rx[7] != 0x00
        return pct, charging

    def get_status(self) -> dict[str, Any]:
        def _op(hf, hi, info):
            on_rx = self._xfer(hf, hi, CMD_ONLINE, timeout_ms=600, retries=2)
            online = (on_rx[2] == 0x00 and on_rx[6] != 0x00)
            battery_pct = None
            charging = False
            # The wireless receiver caches the latest battery level even when the mouse is in standby.
            # Some FA48 receiver firmware builds leave byte 16 at 0x00 for battery replies, so validate via status/len.
            try:
                bat_rx = self._xfer(
                    hf,
                    hi,
                    CMD_BATTERY,
                    timeout_ms=600,
                    retries=2,
                    allow_bad_checksum=(info.get("connection_mode") == "wireless"),
                )
                if bat_rx[2] == 0x00 and bat_rx[5] >= 1:
                    battery_pct, charging = self._parse_battery(bat_rx)
            except XtrfyM8WError:
                pass

            profile = 0
            try:
                prof_rx = self._xfer(hf, hi, CMD_GET_PROFILE, timeout_ms=500, retries=2)
                if prof_rx[2] == 0x00:
                    profile = int(prof_rx[6])
            except XtrfyM8WError:
                pass

            return {
                "connected": True,
                "online": online,
                "product": info.get("product") or "Xtrfy M8W",
                "vid": info.get("vid") or f"0x{VENDOR_ID:04X}",
                "pid": info.get("pid") or "–",
                "connection_mode": info.get("connection_mode") or "wired",
                "connection_label": info.get("connection_label") or "USB-C Kabel",
                "firmware_bcd": info.get("version") or "unbekannt",
                "battery_pct": battery_pct,
                "charging": charging,
                "profile": profile,
                "checked_at": datetime.now().isoformat(timespec="seconds"),
            }

        try:
            return self._with_handles(_op)
        except XtrfyM8WError as exc:
            return {
                "connected": False,
                "online": False,
                "product": "Xtrfy M8W",
                "vid": f"0x{VENDOR_ID:04X}",
                "pid": "–",
                "connection_mode": None,
                "connection_label": "Getrennt",
                "firmware_bcd": "–",
                "battery_pct": None,
                "charging": False,
                "profile": None,
                "error": str(exc),
                "checked_at": datetime.now().isoformat(timespec="seconds"),
            }

    def read_eeprom(self, start: int = 0x0000, length: int = CONFIG_SIZE) -> bytes:
        def _op(hf, hi, info):
            self._wireless_handshake(hf, hi, info)
            out = bytearray()
            addr = start
            end = start + length
            timeout_ms = 750 if info.get("connection_mode") == "wireless" else 500
            while addr < end:
                n = min(MAX_CHUNK, end - addr)
                rx = self._xfer(
                    hf,
                    hi,
                    CMD_READ_EEPROM,
                    addr=addr,
                    length=n,
                    timeout_ms=timeout_ms,
                    retries=2 if info.get("connection_mode") == "wireless" else 3,
                )
                if rx[2] != 0x00:
                    raise XtrfyM8WError(f"EEPROM Read-Fehler bei 0x{addr:04X}: Status 0x{rx[2]:02X}")
                got = rx[5]
                if got != n:
                    raise XtrfyM8WError(f"EEPROM Read-Länge unerwartet bei 0x{addr:04X}: {got} != {n}")
                out.extend(rx[6 : 6 + n])
                addr += n
            return bytes(out)

        return self._with_handles(_op)

    def write_eeprom_patch(self, addr: int, data: bytes, verify: bool = True) -> dict[str, Any]:
        if addr < 0 or addr + len(data) > CONFIG_SIZE:
            raise XtrfyM8WError(f"Ungültiger EEPROM-Bereich: 0x{addr:04X}..0x{addr + len(data):04X}")

        def _op(hf, hi, info):
            self._wireless_handshake(hf, hi, info)
            timeout_ms = 800 if info.get("connection_mode") == "wireless" else 500
            offset = 0
            while offset < len(data):
                chunk = data[offset : offset + MAX_CHUNK]
                cur = addr + offset
                try:
                    rx = self._xfer(
                        hf,
                        hi,
                        CMD_WRITE_EEPROM,
                        addr=cur,
                        payload=chunk,
                        length=len(chunk),
                        timeout_ms=timeout_ms,
                        retries=3,
                    )
                except XtrfyM8WError as exc:
                    if info.get("connection_mode") == "wireless":
                        raise XtrfyM8WError(
                            "Der 2,4-GHz-Receiver hat das Schreiben im Wireless-Modus nicht bestätigt. "
                            "Bitte Maus kurz bewegen oder für EEPROM-Änderungen per USB-C-Kabel verbinden."
                        ) from exc
                    raise
                if rx[2] != 0x00:
                    raise XtrfyM8WError(f"EEPROM Write-Fehler bei 0x{cur:04X}: Status 0x{rx[2]:02X}")
                time.sleep(0.035 if info.get("connection_mode") == "wireless" else 0.025)
                if verify:
                    vrx = self._xfer(
                        hf, hi, CMD_READ_EEPROM, addr=cur, length=len(chunk), timeout_ms=timeout_ms, retries=3
                    )
                    if vrx[2] != 0x00 or vrx[6 : 6 + len(chunk)] != chunk:
                        raise XtrfyM8WError(
                            f"Read-Back-Verifikation fehlgeschlagen bei 0x{cur:04X}: "
                            f"erwartet {chunk.hex(' ')}, gelesen {vrx[6:6+len(chunk)].hex(' ')}"
                        )
                offset += len(chunk)
            return {"ok": True, "addr": f"0x{addr:04X}", "bytes": len(data), "verified": verify}

        return self._with_handles(_op)

    @staticmethod
    def decode_eeprom(buf: bytes) -> dict[str, Any]:
        if len(buf) < CONFIG_SIZE:
            raise XtrfyM8WError(f"EEPROM-Dump zu kurz: {len(buf)} Bytes")

        def read_pair(a: int) -> tuple[int, bool]:
            return buf[a], group_valid(buf[a : a + 2])

        poll_raw, poll_ok = read_pair(ADDR_POLLING)
        cnt_raw, cnt_ok = read_pair(ADDR_STAGE_COUNT)
        stg_raw, stg_ok = read_pair(ADDR_ACTIVE_STAGE)
        lod_raw, lod_ok = read_pair(ADDR_LOD)
        deb_raw, deb_ok = read_pair(ADDR_DEBOUNCE)
        ms_raw, ms_ok = read_pair(ADDR_MOTION_SYNC)
        slp_raw, slp_ok = read_pair(ADDR_SLEEP)
        ang_raw, ang_ok = read_pair(ADDR_ANGLE_SNAP)
        rip_raw, rip_ok = read_pair(ADDR_RIPPLE)
        pk_raw, pk_ok = read_pair(ADDR_PEAK_ENABLE)

        stages = []
        for i in range(8):
            da = ADDR_DPI + i * 4
            ca = ADDR_DPI_COLOR + i * 4
            dpi_valid = group_valid(buf[da : da + 4])
            col_valid = group_valid(buf[ca : ca + 4])
            dpi_val = decode_dpi(buf[da], buf[da + 2])
            r, g, b = buf[ca], buf[ca + 1], buf[ca + 2]
            stages.append({
                "index": i,
                "dpi": dpi_val,
                "color": f"#{r:02X}{g:02X}{b:02X}",
                "valid": dpi_valid and col_valid,
            })

        buttons = []
        for i in range(len(BUTTON_SLOT_NAMES)):
            ba = ADDR_BUTTONS + i * 4
            act = decode_button_action(buf[ba], buf[ba + 1], buf[ba + 2])
            buttons.append({
                "slot": i,
                "name": BUTTON_SLOT_NAMES[i],
                "action": act["label"],
                "code": act["code"],
                "p1": act["p1"],
                "p2": act["p2"],
                "valid": group_valid(buf[ba : ba + 4]),
            })

        checks = [poll_ok, cnt_ok, stg_ok, lod_ok, deb_ok, ms_ok, slp_ok, ang_ok, rip_ok, pk_ok]
        checks.extend(s["valid"] for s in stages)

        return {
            "polling_hz": CODE_TO_POLLING.get(poll_raw, 1000),
            "stage_count": max(1, min(8, cnt_raw)) if cnt_ok else 8,
            "active_stage": max(0, min(7, stg_raw)) if stg_ok else 1,
            "active_dpi": stages[stg_raw]["dpi"] if (stg_ok and 0 <= stg_raw < 8) else 800,
            "lod_mm": 2 if lod_raw == 2 else 1,
            "debounce_ms": deb_raw if deb_ok else 8,
            "motion_sync": bool(ms_raw) if ms_ok else True,
            "sleep_s": (slp_raw * 10) if (slp_ok and slp_raw > 0) else 60,
            "angle_snapping": bool(ang_raw) if ang_ok else False,
            "ripple_control": bool(rip_raw) if rip_ok else False,
            "peak_timeout_s": (pk_raw * 10) if pk_ok else 60,
            "stages": stages,
            "buttons": buttons,
            "checksums_all_valid": all(checks),
            "checksum_valid_count": sum(1 for c in checks if c),
            "checksum_total_count": len(checks),
        }

    def _write_cache(self, buf: bytes, decoded: dict[str, Any], status: dict[str, Any]) -> None:
        try:
            self._backup_dir.mkdir(parents=True, exist_ok=True)
            cache_path = self._backup_dir / CACHE_FILE_NAME
            payload = {
                "saved_at": datetime.now().isoformat(timespec="seconds"),
                "device": status.get("product"),
                "vid": status.get("vid"),
                "pid": status.get("pid"),
                "firmware_bcd": status.get("firmware_bcd"),
                "raw_hex": buf.hex(),
                "decoded": decoded,
            }
            cache_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _load_cached_settings(self) -> tuple[dict[str, Any] | None, str | None]:
        for name in (CACHE_FILE_NAME, INITIAL_BACKUP_NAME):
            p = self._backup_dir / name
            if not p.exists():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                raw_hex = data.get("raw_hex")
                if raw_hex:
                    decoded = self.decode_eeprom(bytes.fromhex(raw_hex))
                    return decoded, data.get("saved_at")
                if data.get("decoded"):
                    return data["decoded"], data.get("saved_at")
            except Exception:
                continue
        return None, None

    def read_state(self) -> dict[str, Any]:
        status = self.get_status()
        if not status.get("connected"):
            cached, cached_at = self._load_cached_settings()
            return {
                "status": status,
                "settings": cached,
                "eeprom_live": False,
                "settings_source": "cached" if cached else "none",
                "cached_at": cached_at,
                "eeprom_notice": "Keine Maus erkannt — zeige zuletzt gespeicherte Einstellungen." if cached else None,
            }

        is_wireless = status.get("connection_mode") == "wireless"
        if is_wireless and not status.get("online"):
            cached, cached_at = self._load_cached_settings()
            return {
                "status": status,
                "settings": cached,
                "eeprom_live": False,
                "settings_source": "cached" if cached else "none",
                "cached_at": cached_at,
                "eeprom_notice": (
                    "Maus im Wireless-Standby — kurz bewegen zum Synchronisieren."
                    + (f" (Zuletzt gelesen: {cached_at})" if cached_at else "")
                ),
            }

        try:
            buf = self.read_eeprom(0, CONFIG_SIZE)
            decoded = self.decode_eeprom(buf)
            if decoded["checksums_all_valid"]:
                self._write_cache(buf, decoded, status)
            return {
                "status": status,
                "settings": decoded,
                "eeprom_live": True,
                "settings_source": "live",
                "cached_at": status.get("checked_at"),
                "eeprom_notice": None,
            }
        except XtrfyM8WError:
            cached, cached_at = self._load_cached_settings()
            notice = (
                "Live-Akku & Status über 2,4 GHz aktiv. "
                "Dieser Receiver (FA48) reicht EEPROM-Lese/Schreibbefehle nicht über Funk durch — "
                "für Hardware-Änderungen kurz per USB-C-Kabel verbinden."
                if is_wireless
                else "EEPROM konnte aktuell nicht gelesen werden."
            )
            return {
                "status": status,
                "settings": cached,
                "eeprom_live": False,
                "settings_source": "cached" if cached else "none",
                "cached_at": cached_at,
                "eeprom_notice": notice,
            }

    def save_backup(self, path: Path) -> dict[str, Any]:
        status = self.get_status()
        buf = self.read_eeprom(0, CONFIG_SIZE)
        decoded = self.decode_eeprom(buf)
        if not decoded["checksums_all_valid"]:
            raise XtrfyM8WError("EEPROM-Checksummen unvollständig — Backup abgebrochen.")
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "device": status.get("product"),
            "vid": status.get("vid"),
            "pid": status.get("pid"),
            "firmware_bcd": status.get("firmware_bcd"),
            "start_addr": 0,
            "length": len(buf),
            "raw_hex": buf.hex(),
            "decoded": decoded,
        }
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        self._write_cache(buf, decoded, status)
        return {"ok": True, "path": str(path), "saved_at": payload["saved_at"], "decoded": decoded}

    def restore_backup(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            raise XtrfyM8WError(f"Backup-Datei nicht gefunden: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw = bytes.fromhex(payload["raw_hex"])
        if len(raw) < CONFIG_SIZE:
            raise XtrfyM8WError("Backup-Rohdaten sind unvollständig.")
        decoded = self.decode_eeprom(raw)
        if not decoded["checksums_all_valid"]:
            raise XtrfyM8WError("Backup-Checksummen ungültig — Wiederherstellung abgebrochen.")
        written = []
        for start, end in SAFE_RESTORE_RANGES:
            chunk = raw[start:end]
            res = self.write_eeprom_patch(start, chunk, verify=True)
            written.append(res)
        refreshed_raw = self.read_eeprom(0, CONFIG_SIZE)
        refreshed = self.decode_eeprom(refreshed_raw)
        self._write_cache(refreshed_raw, refreshed, self.get_status())
        return {"ok": True, "restored_from": str(path), "regions": written, "settings": refreshed}

    def apply_settings(self, new: dict[str, Any]) -> dict[str, Any]:
        status = self.get_status()
        if not status.get("connected"):
            raise XtrfyM8WError("Keine Xtrfy M8 Wireless verbunden.")
        if status.get("connection_mode") == "wireless" and not status.get("online"):
            raise XtrfyM8WError("Maus befindet sich im Wireless-Standby. Bitte kurz bewegen und erneut speichern.")
        try:
            cur_raw = self.read_eeprom(0, CONFIG_SIZE)
        except XtrfyM8WError as exc:
            if status.get("connection_mode") == "wireless":
                raise XtrfyM8WError(
                    "EEPROM-Zugriff über den 2,4-GHz-Receiver (FA48) wurde nicht beantwortet. "
                    "Bitte die Maus kurz per USB-C-Kabel anschließen, um Hardware-Werte zu ändern."
                ) from exc
            raise
        cur = self.decode_eeprom(cur_raw)
        if not cur["checksums_all_valid"]:
            raise XtrfyM8WError("Aktuelle EEPROM-Checksummen ungültig — Schreibvorgang aus Sicherheitsgründen gestoppt.")

        patches: list[tuple[int, bytes, str]] = []

        if "polling_hz" in new:
            hz = int(new["polling_hz"])
            if hz not in POLLING_TO_CODE:
                raise XtrfyM8WError(f"Ungültige Polling-Rate: {hz} Hz (erlaubt: 125, 250, 500, 1000).")
            b = pair_bytes(POLLING_TO_CODE[hz])
            if cur_raw[ADDR_POLLING : ADDR_POLLING + 2] != b:
                patches.append((ADDR_POLLING, b, f"polling_hz={hz}"))

        if "stage_count" in new:
            cnt = int(new["stage_count"])
            if not (1 <= cnt <= 8):
                raise XtrfyM8WError("DPI-Stufenanzahl muss zwischen 1 und 8 liegen.")
            b = pair_bytes(cnt)
            if cur_raw[ADDR_STAGE_COUNT : ADDR_STAGE_COUNT + 2] != b:
                patches.append((ADDR_STAGE_COUNT, b, f"stage_count={cnt}"))

        target_cnt = int(new.get("stage_count", cur["stage_count"]))
        if "active_stage" in new:
            stg = int(new["active_stage"])
            if not (0 <= stg < target_cnt):
                raise XtrfyM8WError(f"Aktive DPI-Stufe muss zwischen 0 und {target_cnt - 1} liegen.")
            b = pair_bytes(stg)
            if cur_raw[ADDR_ACTIVE_STAGE : ADDR_ACTIVE_STAGE + 2] != b:
                patches.append((ADDR_ACTIVE_STAGE, b, f"active_stage={stg}"))

        if "lod_mm" in new:
            lod = int(new["lod_mm"])
            if lod not in (1, 2):
                raise XtrfyM8WError("LOD muss 1 oder 2 mm sein.")
            b = pair_bytes(lod)
            if cur_raw[ADDR_LOD : ADDR_LOD + 2] != b:
                patches.append((ADDR_LOD, b, f"lod_mm={lod}"))

        if "stages" in new:
            stages = new["stages"]
            if not isinstance(stages, list) or len(stages) != 8:
                raise XtrfyM8WError("Es müssen exakt 8 DPI-Stufen übergeben werden.")
            for i, s in enumerate(stages):
                dpi = int(s["dpi"])
                if not (50 <= dpi <= 26000) or (dpi % 50 != 0):
                    raise XtrfyM8WError(f"Stufe {i + 1}: DPI muss 50..26000 in 50er-Schritten sein.")
                db = encode_dpi(dpi)
                da = ADDR_DPI + i * 4
                if cur_raw[da : da + 4] != db:
                    patches.append((da, db, f"stage[{i}].dpi={dpi}"))
                if "color" in s:
                    cb = encode_rgb(s["color"])
                    ca = ADDR_DPI_COLOR + i * 4
                    if cur_raw[ca : ca + 4] != cb:
                        patches.append((ca, cb, f"stage[{i}].color={s['color']}"))

        if "debounce_ms" in new:
            deb = int(new["debounce_ms"])
            if not (2 <= deb <= 20):
                raise XtrfyM8WError("Debounce muss zwischen 2 und 20 ms liegen.")
            b = pair_bytes(deb)
            if cur_raw[ADDR_DEBOUNCE : ADDR_DEBOUNCE + 2] != b:
                patches.append((ADDR_DEBOUNCE, b, f"debounce_ms={deb}"))

        if "motion_sync" in new:
            val = 1 if bool(new["motion_sync"]) else 0
            b = pair_bytes(val)
            if cur_raw[ADDR_MOTION_SYNC : ADDR_MOTION_SYNC + 2] != b:
                patches.append((ADDR_MOTION_SYNC, b, f"motion_sync={bool(val)}"))

        if "sleep_s" in new:
            slp_s = int(new["sleep_s"])
            if not (10 <= slp_s <= 600) or (slp_s % 10 != 0):
                raise XtrfyM8WError("Sleep-Timeout muss 10..600 s in 10s-Schritten sein.")
            b = pair_bytes(slp_s // 10)
            if cur_raw[ADDR_SLEEP : ADDR_SLEEP + 2] != b:
                patches.append((ADDR_SLEEP, b, f"sleep_s={slp_s}"))

        if "angle_snapping" in new:
            val = 1 if bool(new["angle_snapping"]) else 0
            b = pair_bytes(val)
            if cur_raw[ADDR_ANGLE_SNAP : ADDR_ANGLE_SNAP + 2] != b:
                patches.append((ADDR_ANGLE_SNAP, b, f"angle_snapping={bool(val)}"))

        if "ripple_control" in new:
            val = 1 if bool(new["ripple_control"]) else 0
            b = pair_bytes(val)
            if cur_raw[ADDR_RIPPLE : ADDR_RIPPLE + 2] != b:
                patches.append((ADDR_RIPPLE, b, f"ripple_control={bool(val)}"))

        applied = []
        for addr, data, label in patches:
            self.write_eeprom_patch(addr, data, verify=True)
            applied.append(label)

        updated_raw = self.read_eeprom(0, CONFIG_SIZE)
        updated = self.decode_eeprom(updated_raw)
        self._write_cache(updated_raw, updated, status)
        return {"ok": True, "changed": applied, "settings": updated}
