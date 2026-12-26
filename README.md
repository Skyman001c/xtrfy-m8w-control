# CHERRY XTRFY · M8W Hub

Unofficial native Windows control utility for the **Cherry Xtrfy M8 Wireless** (PixArt PAW3395 · CompX CX52850).

Because the M8 Wireless is designed as a driverless mouse with bottom-side switches and button combos, this lightweight desktop hub gives you a clean, OEM-inspired UI for live battery telemetry, onboard EEPROM settings, Windows 11 pointer optimization, and safe backups — over **both USB-C wired (`25A7:FA49`) and the 2.4 GHz wireless receiver (`25A7:FA48`)**.

> **Disclaimer:** Unofficial community project — not affiliated with or endorsed by Cherry SE / Xtrfy.

## Features

- **Dual-Mode USB HID Discovery (pure Win32 `ctypes`, zero C drivers):**
  - **2.4 GHz Wireless Receiver** (`VID 0x25A7`, `PID 0xFA48`) — live online status, battery percentage, estimated runtime, standby detection, and automatic cache fallback.
  - **USB-C Wired Mode** (`VID 0x25A7`, `PID 0xFA49`) — full read/write EEPROM access with automatic `0x55` checksum validation and read-back verification after every write.
- **OEM-Inspired Nordic Minimalist UI** (PyWebView, zero external CDNs, 100% offline):
  - **Overview:** Bespoke M8 Wireless vector diagram with live DPI-stage LED color, battery & runtime gauge, connection status, and one-click *Optimal Gaming Profile* preset.
  - **Sensor & DPI:** Polling rate (`125 / 250 / 500 / 1000 Hz`), LOD (`1 / 2 mm`), Motion Sync, Angle Snapping, Ripple Control, and all 8 DPI stages (`50–26,000 DPI` in `50 DPI` steps) with LED colors.
  - **Buttons & Debounce:** Debounce time (`2 / 4 / 8 / 12 ms` with chatter warning at `2 ms`), sleep timer, read-only hardware button map, built-in chatter quick-check, and underside hardware switch reference.
  - **Windows & Backup:** Live Win32 `SystemParametersInfoW` control for *Enhance Pointer Precision* (off for 1:1 tracking), pointer speed (`1–20`, `10` = 6/11), double-click time, scroll lines, plus local EEPROM backup & safe restore.

## Supported Hardware IDs

| Mode | USB VID:PID | Interface | Capabilities |
| :--- | :--- | :--- | :--- |
| **USB-C Wired** | `25A7:FA49` | `FF02:0002` (Feat 17B) / `FF01:0000` (In 17B) | Full live telemetry + EEPROM read/write + backup/restore |
| **2.4 GHz Wireless** | `25A7:FA48` | `FF02:0002` (Feat 17B) / `FF01:0000` (In 17B) | Live status, battery % & standby detection; cached EEPROM view when receiver doesn't forward `0x08`/`0x07` over RF |

## Quickstart (Windows 10/11)

```powershell
pip install -r requirements.txt
python app.py
```

Or double-click `Start_Xtrfy_M8W_Control.bat` (launches via `pythonw.exe` without a console window).

Optional web-only mode:

```powershell
python app.py --web --port 8791
```

## Safety Notes

- Every EEPROM write is chunked (max 10 bytes), checksummed (`sum(bytes) mod 256 == 0x55`), and immediately verified via read-back (`0x08`).
- Personal EEPROM backups are stored locally inside `backups/` (ignored by `.gitignore` so hardware dumps are never committed).
- Restore writes only validated configuration ranges and never overwrites button-mapping slots blindly.

## License

MIT — see [LICENSE](LICENSE).
