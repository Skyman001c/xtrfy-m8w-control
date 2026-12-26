"""Native desktop control app for Cherry Xtrfy M8 Wireless (PyWebView + local 127.0.0.1 API)."""

from __future__ import annotations

import argparse
import http.server
import json
import socket
import socketserver
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from hid_m8w import XtrfyM8W, XtrfyM8WError
from win_mouse import (
    apply_optimal_windows_preset,
    apply_windows_mouse_settings,
    get_windows_mouse_settings,
)

BASE_DIR = Path(__file__).resolve().parent
UI_DIR = BASE_DIR / "ui"
ASSETS_DIR = BASE_DIR / "assets"
BACKUP_DIR = BASE_DIR / "backups"

mouse = XtrfyM8W()


def list_backups() -> list[dict[str, Any]]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    items = []
    for p in sorted(BACKUP_DIR.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            saved_at = data.get("saved_at", "")
        except Exception:
            saved_at = datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
        items.append({"name": p.name, "saved_at": saved_at})
    return items


class ControlHandler(http.server.BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_body_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        route = self.path.split("?", 1)[0]
        if route == "/" or route == "/index.html":
            self._send_file(UI_DIR / "index.html", "text/html; charset=utf-8")
        elif route == "/styles.css":
            self._send_file(UI_DIR / "styles.css", "text/css; charset=utf-8")
        elif route == "/app.js":
            self._send_file(UI_DIR / "app.js", "application/javascript; charset=utf-8")
        elif route == "/assets/icon.svg":
            self._send_file(ASSETS_DIR / "icon.svg", "image/svg+xml")
        elif route == "/api/state":
            hw = mouse.read_state()
            self._send_json(200, {
                "ok": True,
                "status": hw["status"],
                "settings": hw["settings"],
                "eeprom_live": hw.get("eeprom_live", False),
                "settings_source": hw.get("settings_source", "none"),
                "cached_at": hw.get("cached_at"),
                "eeprom_notice": hw.get("eeprom_notice"),
                "windows": get_windows_mouse_settings(),
                "backups": list_backups(),
            })
        elif route == "/api/status":
            self._send_json(200, {"ok": True, "status": mouse.get_status()})
        else:
            self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:
        route = self.path.split("?", 1)[0]
        try:
            body = self._read_body_json()
            if route == "/api/mouse/apply":
                res = mouse.apply_settings(body)
                self._send_json(200, res)
            elif route == "/api/windows/apply":
                res = apply_windows_mouse_settings(body)
                self._send_json(200, res)
            elif route == "/api/preset/optimal":
                win = apply_optimal_windows_preset()
                hw_changed: list[str] = []
                hw_notice = None
                try:
                    hw = mouse.apply_settings({
                        "polling_hz": 1000,
                        "lod_mm": 1,
                        "motion_sync": True,
                        "angle_snapping": False,
                        "ripple_control": False,
                    })
                    hw_changed = hw["changed"]
                except XtrfyM8WError as exc:
                    hw_notice = str(exc)
                total = len(hw_changed) + len(win["changed"])
                if hw_notice:
                    msg = f"Windows 11 optimal eingestellt ({len(win['changed'])} Änderung(en)). Hinweis: {hw_notice}"
                elif total:
                    msg = f"Optimales Gaming-Profil aktiv ({total} Einstellung(en) aktualisiert)."
                else:
                    msg = "Alle Maus- und Windows-Werte sind bereits optimal eingestellt."
                self._send_json(200, {
                    "ok": True,
                    "message": msg,
                    "hw": hw_changed,
                    "win": win["changed"],
                    "hw_notice": hw_notice,
                })
            elif route == "/api/backup/create":
                name = f"eeprom_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
                res = mouse.save_backup(BACKUP_DIR / name)
                self._send_json(200, {"ok": True, "name": name, "saved_at": res["saved_at"]})
            elif route == "/api/backup/restore":
                name = str(body.get("name", "")).strip()
                if not name or "/" in name or "\\" in name or ".." in name:
                    raise XtrfyM8WError("Ungültiger Backup-Dateiname.")
                res = mouse.restore_backup(BACKUP_DIR / name)
                self._send_json(200, res)
            else:
                self._send_json(404, {"ok": False, "error": "Not found"})
        except (XtrfyM8WError, ValueError, RuntimeError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:
        return


class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def find_free_port(preferred: int = 8791) -> int:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", preferred))
            return preferred
    except OSError:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def start_server(port: int) -> tuple[ThreadedTCPServer, threading.Thread]:
    httpd = ThreadedTCPServer(("127.0.0.1", port), ControlHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, t


def main() -> None:
    parser = argparse.ArgumentParser(description="Xtrfy M8W Control")
    parser.add_argument("--web", action="store_true", help="Run as local HTTP server only (no PyWebView window).")
    parser.add_argument("--port", type=int, default=8791, help="Preferred localhost port.")
    args = parser.parse_args()

    port = find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    httpd, _ = start_server(port)
    print(f"Xtrfy M8W Control läuft auf {url}", flush=True)

    if args.web:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            httpd.shutdown()
        return

    try:
        import webview

        webview.create_window(
            "CHERRY XTRFY · M8W Hub",
            url=url,
            width=1200,
            height=780,
            min_size=(880, 620),
            background_color="#0a0b0e",
            text_select=False,
        )
        webview.start(debug=False)
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    main()
