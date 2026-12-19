"""Stands in for `atc_flash_tool worker` in GUI tests: prints a scripted list of JSON events.

argv: <scenario> [port]
"""

import json
import sys
import time

scenario = sys.argv[1]
port = sys.argv[2] if len(sys.argv) > 2 else "COM1"


def emit(ev):
    print(json.dumps(ev, ensure_ascii=False), flush=True)


chip = {
    "chip": "ESP32-S3",
    "description": "ESP32-S3 (QFN56) (revision v0.2)",
    "features": ["Wi-Fi"],
    "crystal_mhz": 40,
    "mac": "C4:9E:7E:38:52:C0",
    "flash_vendor": 0x20,
    "flash_device": 0x4018,
    "flash_size": 16 * 1024 * 1024,
    "psram": "Embedded PSRAM 8MB",
    "psram_detectable": True,
    "flash_encryption": False,
    "secure_boot": False,
}

if scenario == "ok":
    emit({"event": "stage", "stage": "connect", "baud": 921600})
    emit({"event": "chip", **chip})
    emit(
        {"event": "stage", "stage": "write", "regions": [{"offset": 0, "size": 100}, {"offset": 0x10000, "size": 300}]}
    )
    for p in (0, 50, 100, 0, 50, 100):
        emit({"event": "progress", "stage": "writing", "percent": p})
    print("not json: esptool said something", flush=True)
    emit({"event": "result", "ok": True, "port": port, "mode": "flash", "chip": chip, "seconds": 1.5, "warnings": []})
elif scenario == "fail":
    emit({"event": "stage", "stage": "connect", "baud": 921600})
    emit(
        {
            "event": "result",
            "ok": False,
            "port": port,
            "mode": "flash",
            "error": "Failed to connect",
            "hint": "giữ nút BOOT",
            "seconds": 0.2,
            "warnings": [],
        }
    )
elif scenario == "crash":
    emit({"event": "stage", "stage": "connect", "baud": 921600})
    print("Traceback: boom", file=sys.stderr, flush=True)
    sys.exit(3)
elif scenario == "hang":
    emit({"event": "chip", **chip})
    emit({"event": "stage", "stage": "erase"})
    time.sleep(60)
