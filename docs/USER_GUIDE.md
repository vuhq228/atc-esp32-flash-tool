# ATC ESP32 Flash Tool: User Guide

Tiếng Việt: [HUONG_DAN.md](HUONG_DAN.md)

The tool does two jobs: it **packages firmware** from an Arduino IDE build into a firmware package, and it **flashes** that package to many ESP32 boards at the same time. The screenshots were taken from version 0.1.0.dev0 on Windows 11. The interface text is in Vietnamese; this guide gives the English meaning of each label.

Contents: [Install](#1-install-and-start) · [Package tab](#2-package-tab-dong-goi) · [Bulk flash tab](#3-bulk-flash-tab-nap-hang-loat) · [COM cleanup tab](#4-com-cleanup-tab-don-com) · [Console tab](#5-console-tab) · [Menus](#6-menu-bar) · [Settings](#7-settings) · [Config lock](#8-config-lock) · [Results](#9-results-csv-and-excel) · [Command line](#10-command-line) · [Troubleshooting](#11-troubleshooting)

## 1. Install and start

**Option 1, the exe build (recommended for flashing stations).** Extract the whole `ATC-ESP32-Flash-Tool` folder to a drive (do not run it from inside the zip) and open `ATC-ESP32-Flash-Tool.exe`. No Python needed. Windows SmartScreen may warn because the file is not code-signed: choose **More info**, **Run anyway**.

**Option 2, from source.** Needs Python 3.11 or newer:

```powershell
git clone https://github.com/vuhq228/atc-esp32-flash-tool
cd atc-esp32-flash-tool
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
atc-flash-tool
```

A flashing PC needs the USB-UART driver for the boards (CP210x, CH340, CH343/CH9102...) and powered USB hubs: see [cai-driver.md](cai-driver.md) (Vietnamese). A packaging PC needs Arduino IDE installed, because the tool looks for `mklittlefs.exe` in the Arduino15 folder to build LittleFS images.

The window has four tabs, **Đóng gói** (Package), **Nạp hàng loạt** (Bulk flash), **Dọn COM** (COM cleanup) and **Console**, plus the menu bar File, Settings, Help.

## 2. Package tab (Đóng gói)

![Package tab](images/tab-dong-goi.png)

This tab turns an Arduino build folder into a **firmware package** you can carry to the flashing PC.

1. In Arduino IDE choose **Sketch > Export Compiled Binary**. Arduino creates `build\esp32.esp32.<board>\` next to the sketch.
2. Click **Chọn...** (Choose) next to *Thư mục sketch* (Sketch folder), or use File > Chọn thư mục sketch. The table lists every build found: chip, flash size, PSRAM, partition table and a check result. Backup copies (renamed build folders) are not ticked by default.
3. Click a row to see details below: files with flash addresses and the partition table. A row marked **Cảnh báo** (Warning) or an error explains the mismatch, for example `FlashSize` and `PartitionScheme` that disagree. Read it before creating a package.
4. Fill in the **Tạo gói** (Create package) group:
   - *Tên gói* (Package name): defaults to the sketch name.
   - *Phiên bản firmware* (Firmware version): for example `2.0.0`. The package folder is named `<name>-<version>`.
   - *PSRAM*: *Theo build* (follow the build) or set it by hand. Required when the build has no `build.options.json` (newer Arduino IDE 2 does not write it).
   - *Tạo ảnh LittleFS từ thư mục data* (Create a LittleFS image from the data folder): tick if the sketch has a `data\` folder.
   - *Chế độ Flash giữ NVS giữ cả hệ tệp* (Keep-NVS mode also keeps the filesystem): by default Keep-NVS mode still rewrites the filesystem partition, so a board gets the new web UI and anything the firmware stored there is lost. Tick this to keep the filesystem too.
   - *NVS nạp sẵn* (Preloaded NVS): optional ESP-IDF format CSV; written only in Erase and Flash mode.
   - *Lưu gói vào* (Save package in): the folder that holds your packages.
5. Click **Tạo gói** (Create package). The result is a folder `<name>-<version>\` with `manifest.json` and one sub-folder per chip family (`esp32\`, `esp32s3\`...). Each holds a `...-full.bin` (full flash image) and a `parts\` folder (one file per region).
6. Click **Dùng gói này ở tab Nạp** (Use this package in the Flash tab) to jump to the Bulk flash tab with the new package selected.

The package name, PSRAM choice and keep-filesystem option are remembered per sketch.

## 3. Bulk flash tab (Nạp hàng loạt)

![Bulk flash tab](images/tab-nap-hang-loat.png)

This is the main tab on the production line.

**Prepare**

1. Choose the **firmware package** (**Chọn gói...**, or File > Chọn gói firmware, `Ctrl+O`). The line under it shows the package name, the chip families inside, the minimum flash size, whether PSRAM is required and which partitions are preserved.
2. Plug the boards into the hub. The tool rescans COM ports every second and lists only ports whose USB chip is a common ESP32 USB-UART (CP210x, CH340, CH9102, CH343, FTDI, the ESP native USB). Tick **Hiện mọi cổng USB** (Show all USB ports) to see others.
3. Each physical USB socket gets a fixed **station number** that is remembered between runs. "Trạm 3" (Station 3) is always the same hub socket, even if the COM number changes. Always plug a board into the same socket.

**Choose a mode** (the *Chế độ* row)

| Mode | What it does | Erases data? |
|---|---|---|
| Flash giữ NVS (Flash, keep NVS) | Writes the files in `parts\` one by one, skips `nvs` and `nvs_keys` (and the filesystem if the package was made with keep-filesystem), still writes `otadata` | Keeps NVS. Refused if the partition table on the chip differs from the package |
| Erase và Flash (Erase and Flash) | Erases the whole flash, then writes the full image | **Erases everything**, NVS included. Asks for confirmation first |
| Chỉ Erase (Erase only) | Erases the flash | **Erases everything**. Asks for confirmation first |
| Chỉ đọc thông tin (Read info only) | Reads chip, MAC, flash size, PSRAM | Writes nothing |
| Đọc full flash (Read full flash) | Reads the whole flash to a `.bin` file | Writes nothing |

For a package with several chip families, each station picks the part that matches the chip it detects. A chip that does not fit the build is refused.

**Run**

1. Tick the stations to run (**Chọn tất cả** = Select all and **Bỏ chọn** = Clear help), then click **Bắt đầu** (Start). Each station runs in its own process; the number of boards at once is capped by Settings (default 20).
2. Watch the *Tiến trình* (Progress) and *Kết quả* (Result) columns: OK, error, skipped, stopped. Click a row to see its log in the panel below.
3. **Dừng** (Stop) stops every running station. Right-click a row to re-run that station, read its full flash to a file, stop it, or copy its MAC. **Xóa dòng đã rút** (Remove unplugged rows) cleans up rows of boards that were unplugged.

**Tự chạy khi cắm (Auto-run on plug).** Tick it (a one-time confirmation is asked): a board plugged into a station starts immediately in the selected mode, with no further prompt. Boards already plugged in are not started. While it is on, the package and mode are locked.

**Bỏ qua board đã nạp (Skip flashed boards).** A board whose MAC was already flashed OK in the result files is not written again and shows SKIPPED.

**A board that will not enter download mode.** Hold BOOT, press RST, release BOOT, then re-run that station (right-click, re-run).

## 4. COM cleanup tab (Dọn COM)

![COM cleanup tab](images/tab-don-com.png)

Windows gives a **new COM number** to every board whose USB-UART chip has its own serial number (CH343, CH9102, the native USB of ESP32-S3/C3) and keeps the port of unplugged boards, so COM numbers climb forever. This tab (Windows only) deals with that in three parts. The list is read once when you first open the tab; click **Đọc lại** (Reload) to refresh it.

- **Dọn cổng ẩn (Remove hidden ports).** Lists ports of unplugged boards. Ports of ESP32 flashing chips are ticked for you; others (Bluetooth, modems, unknown devices) you must tick yourself. A plugged-in port is never removed. Click **Dọn các cổng đã tích...** (Clean ticked ports).
- **Cố định số COM theo lỗ cắm (Pin COM number per socket).** Once a chip type is pinned, every board of that type plugged into the same socket reuses the same COM number. Tick the chip type and click **Cố định loại đã tích** (Pin ticked types); do it once per type, then unplug and replug the boards.
- **Danh sách cổng của Add Printer (Add Printer port list).** Windows adds `COMn:` to the printer port list each time it assigns a new COM number and never removes it. **Dọn cổng COM thừa...** (Clean surplus COM ports) removes entries that have no device (keeps COM1-COM4, numbers in use and ports of installed printers; makes a `.reg` backup first, then restarts the print service).

Cleaning and pinning affect the whole PC, run with Administrator rights (Windows asks once), and are refused while flashing or while Auto-run is on. Before removing anything, the port list and COM number table are saved in the `com` sub-folder of the results folder.

## 5. Console tab

![Console tab](images/tab-console.png)

The Console tab shows the serial output (the firmware's log) of the plugged-in boards and sends commands to them.

- **Left panel** lists the ports with an ESP32 USB-UART chip (same list and same **Hiện mọi cổng USB** / Show all USB ports box as the Bulk flash tab: tick it on either tab and the other follows). Tick a port to open its console; **Mở tất cả** / **Đóng tất cả** (Open all / Close all) do it for every port. The drop-down next to the port name sets the baud rate of that port (default 115200, change the default in Settings or with **Baud mặc định**); the choice is remembered per USB socket.
- **Each open port is a vertical tab** (middle strip) with its own black console box: a search/filter field, **Tự cuộn** (auto-scroll), **Dấu thời gian** (timestamps), **Xóa** (clear the screen only), **Mở thư mục logs** (open the logs folder) and **Reset board**. Error lines (`E (`, `ERROR`...) are red, warnings yellow. The screen keeps at most 5000 lines per port (change in Settings).
- **Sending commands:** the bottom area has one command line shared by all ports. Tick the ports that should receive it (several is fine), choose the line ending (Không = none, LF, CR, CRLF), press **Gửi** (Send) or Enter. Sent commands appear in the log as `> command`.
- **Reset board** pulses the EN pin through RTS and keeps DTR low so the board boots normally. If a board does not reset, tick *Đảo cực RTS/DTR khi Reset board* (invert RTS/DTR) in Settings.
- **Automatic log files:** every port writes its own file `{COM}-logs-{MAC}-{yyyymmdd-hhmmss}.txt` in the logs folder (the same place as the result CSV files). When the MAC is not known yet the file is first named `UNKNOWN` and renamed once it is: from the last flash run on the Bulk flash tab, from the USB serial number of an ESP native-USB chip, or from a `MAC: ...` line the firmware prints at boot. Every time a port is opened a new file is started.
- **A port that is being flashed is locked** (🔒, cannot be ticked) because Windows lets only one program open a port. If the Bulk flash tab needs a port that the console has open, a dialog asks **Đóng console để nạp** (close the console and flash) or **Từ chối** (refuse; the station reports "port in use by console"). After flashing the console does not reopen by itself; tick the port again.
- Unplugging a board that is open keeps its tab and log, shows that the connection is lost, and reconnects when the board is plugged back into the same socket, even if the COM number changed.
- With **Khóa cấu hình** (config lock) on, logs can still be read; sending commands and Reset board are locked.
- Close the ports in the Console before using the Dọn COM tab to clean or pin COM numbers.

## 6. Menu bar

The menus only call functions the tabs already have and follow the lock state. There is no item that erases flash or cleans ports directly from a menu.

**File**

![File menu](images/menu-file.png)

Choose firmware package (`Ctrl+O`), choose sketch folder, Export Excel (`Ctrl+E`), open results folder, open flash dumps folder, Exit (`Ctrl+Q`).

**Settings**

![Settings menu](images/menu-settings.png)

Settings (`Ctrl+,`), Lock configuration, Change lock password, Auto-run on plug, Skip flashed boards, Show all USB ports, Renumber stations, COM ports on Windows (opens the COM cleanup tab).

**Help**

![Help menu](images/menu-help.png)

Quick guide (`F1`), Open settings and log folder, About.

![Quick guide dialog](images/hop-thoai-huong-dan-nhanh.png)

## 7. Settings

![Settings dialog](images/dialog-cai-dat.png)

Settings > Cài đặt contains: the baud rates tried in order, the number of boards at once, the timeout per board, the folders for result CSV files and full-flash dumps, the list of USB-UART chips (VID:PID), and renumbering of stations. A new board using a different USB-UART chip: add a line `VID:PID name` to the list.

Settings file: `%APPDATA%\ATC ESP32 Flash Tool\settings.json`. An under-powered hub makes boards drop out while writing; if you see that, lower the number of boards at once.

## 8. Config lock

For production lines run by operators. Click **Khóa cấu hình** (Lock configuration; top right or the Settings menu) and set a password. While locked, operators can only click **Bắt đầu** (Start), **Dừng** (Stop) and **Tự chạy khi cắm** (Auto-run); the package, mode, Settings, the Package tab and the COM cleanup tab need the password. The lock survives restarting the application. Click **Mở khóa cấu hình** (Unlock) and enter the password to unlock.

## 9. Results (CSV and Excel)

Each finished board (OK, error, skipped, stopped) is written at once as one row to the session CSV: `Documents\ATC ESP32 Flash Tool\logs\<date>_<time>.csv`, UTF-8 with BOM so Excel reads Vietnamese correctly. Columns: time, station, port, USB chip, chip, features, crystal, MAC, flash, PSRAM, security, mode, package, firmware, SHA-256, result, duration, baud, error and hint. If the file is open in Excel, the row is kept and written later.

**Xuất Excel** (Export Excel; button or `Ctrl+E`) creates the session's `.xlsx` with a frozen header row, filters and a coloured Result column. **Mở thư mục kết quả** (Open results folder) opens the folder holding these files.

## 10. Command line

Every main function has a command (the exe build uses `atc-flash-tool-cli.exe`):

```powershell
atc-flash-tool analyze D:\path\to\sketch
atc-flash-tool package D:\path\to\sketch --out D:\FirmwarePackages --fw-version 2.0.1 --psram required
atc-flash-tool worker --port COM7 --mode info --text
atc-flash-tool com-status
```

The full list is in the [README](../README.md).

## 11. Troubleshooting

| Symptom | What to do |
|---|---|
| The board's COM port does not appear | Install the right driver ([cai-driver.md](cai-driver.md)); try *Hiện mọi cổng USB*; add its VID:PID to the chip list in Settings |
| Board drops out while writing | Under-powered hub: use a powered hub, lower the number of boards at once |
| Cannot connect, board will not enter download mode | Hold BOOT, press RST, release BOOT, re-run the station |
| Keep-NVS mode is refused | The chip's partition table differs from the package; use Erase and Flash |
| Chip refused as incompatible | The package has no part for that chip family; build the package from the right build |
| COM numbers keep growing | COM cleanup tab: remove hidden ports, pin COM numbers per socket |
| Windows warns when opening the exe | The file is not code-signed: More info, Run anyway |
