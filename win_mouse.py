"""Windows 11 live mouse settings via user32 SystemParametersInfoW and HKCU Registry."""

from __future__ import annotations

import ctypes
import winreg
from typing import Any

_user32 = ctypes.windll.user32

SPI_GETMOUSE = 0x0003
SPI_SETMOUSE = 0x0004
SPI_GETWHEELSCROLLLINES = 0x0068
SPI_SETWHEELSCROLLLINES = 0x0069
SPI_GETMOUSESPEED = 0x0070
SPI_SETMOUSESPEED = 0x0071

SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02
_SPI_FLAGS = SPIF_UPDATEINIFILE | SPIF_SENDCHANGE

_MOUSE_KEY = r"Control Panel\Mouse"
_DESKTOP_KEY = r"Control Panel\Desktop"


def _reg_set_str(subkey: str, name: str, value: str) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _reg_get_str(subkey: str, name: str, default: str = "") -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val)
    except OSError:
        return default


def get_windows_mouse_settings() -> dict[str, Any]:
    mouse_params = (ctypes.c_int * 3)()
    _user32.SystemParametersInfoW(SPI_GETMOUSE, 0, mouse_params, 0)
    speed = ctypes.c_int(10)
    _user32.SystemParametersInfoW(SPI_GETMOUSESPEED, 0, ctypes.byref(speed), 0)
    wheel = ctypes.c_uint(3)
    _user32.SystemParametersInfoW(SPI_GETWHEELSCROLLLINES, 0, ctypes.byref(wheel), 0)
    dbl_ms = _user32.GetDoubleClickTime()

    return {
        "enhance_pointer_precision": mouse_params[2] != 0,
        "mouse_threshold1": mouse_params[0],
        "mouse_threshold2": mouse_params[1],
        "mouse_speed": speed.value,
        "double_click_ms": int(dbl_ms),
        "wheel_scroll_lines": int(wheel.value),
        "registry": {
            "MouseSensitivity": _reg_get_str(_MOUSE_KEY, "MouseSensitivity"),
            "MouseSpeed": _reg_get_str(_MOUSE_KEY, "MouseSpeed"),
            "MouseThreshold1": _reg_get_str(_MOUSE_KEY, "MouseThreshold1"),
            "MouseThreshold2": _reg_get_str(_MOUSE_KEY, "MouseThreshold2"),
            "DoubleClickSpeed": _reg_get_str(_MOUSE_KEY, "DoubleClickSpeed"),
            "WheelScrollLines": _reg_get_str(_DESKTOP_KEY, "WheelScrollLines"),
        },
    }


def apply_windows_mouse_settings(new: dict[str, Any]) -> dict[str, Any]:
    changed: list[str] = []

    if "enhance_pointer_precision" in new:
        enabled = bool(new["enhance_pointer_precision"])
        params = (ctypes.c_int * 3)(6, 10, 1) if enabled else (ctypes.c_int * 3)(0, 0, 0)
        ok = _user32.SystemParametersInfoW(SPI_SETMOUSE, 0, params, _SPI_FLAGS)
        if not ok:
            raise RuntimeError("SPI_SETMOUSE fehlgeschlagen.")
        _reg_set_str(_MOUSE_KEY, "MouseSpeed", "1" if enabled else "0")
        _reg_set_str(_MOUSE_KEY, "MouseThreshold1", "6" if enabled else "0")
        _reg_set_str(_MOUSE_KEY, "MouseThreshold2", "10" if enabled else "0")
        changed.append(f"enhance_pointer_precision={enabled}")

    if "mouse_speed" in new:
        spd = max(1, min(20, int(new["mouse_speed"])))
        ok = _user32.SystemParametersInfoW(SPI_SETMOUSESPEED, 0, ctypes.c_void_p(spd), _SPI_FLAGS)
        if not ok:
            raise RuntimeError("SPI_SETMOUSESPEED fehlgeschlagen.")
        _reg_set_str(_MOUSE_KEY, "MouseSensitivity", str(spd))
        changed.append(f"mouse_speed={spd}")

    if "double_click_ms" in new:
        ms = max(200, min(900, int(new["double_click_ms"])))
        ok = _user32.SetDoubleClickTime(ms)
        if not ok:
            raise RuntimeError("SetDoubleClickTime fehlgeschlagen.")
        _reg_set_str(_MOUSE_KEY, "DoubleClickSpeed", str(ms))
        changed.append(f"double_click_ms={ms}")

    if "wheel_scroll_lines" in new:
        lines = max(1, min(20, int(new["wheel_scroll_lines"])))
        ok = _user32.SystemParametersInfoW(SPI_SETWHEELSCROLLLINES, lines, None, _SPI_FLAGS)
        if not ok:
            raise RuntimeError("SPI_SETWHEELSCROLLLINES fehlgeschlagen.")
        _reg_set_str(_DESKTOP_KEY, "WheelScrollLines", str(lines))
        changed.append(f"wheel_scroll_lines={lines}")

    return {"ok": True, "changed": changed, "windows": get_windows_mouse_settings()}


def apply_optimal_windows_preset() -> dict[str, Any]:
    return apply_windows_mouse_settings({
        "enhance_pointer_precision": False,
        "mouse_speed": 10,
        "double_click_ms": 500,
        "wheel_scroll_lines": 3,
    })
