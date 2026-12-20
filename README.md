# ATC ESP32 Flash Tool

Công cụ Windows có giao diện để **đóng gói firmware** ESP32 từ bản build Arduino IDE và **nạp hàng loạt** xuống nhiều board song song, dùng cho dây chuyền sản xuất.

![Tab Nạp hàng loạt](docs/images/tab-nap-hang-loat.png)

## Tiến độ

Đã làm xong 7 giai đoạn của [kế hoạch](docs/design.md#kế-hoạch-triển-khai-và-rủi-ro); công cụ chạy được từ mã nguồn và dưới dạng bản exe cho Windows. Phần thử trên dây chuyền thật (20 board, hub có nguồn) chưa có kết quả ghi trong repo.

| Giai đoạn | Nội dung | Trạng thái | PR |
|---|---|---|---|
| 1 | Lõi phân tích bản build Arduino | Xong | #1 |
| 2 | Tạo gói firmware, so với bản đọc flash | Xong | #2 |
| 3 | Worker nạp một cổng COM | Xong | #3 |
| 4 | Flash giữ NVS | Xong | #4 |
| 5 | Giao diện 2 tab, quét cổng COM | Xong | #5 |
| 6 | Chạy song song, CSV/Excel, tự chạy khi cắm, khóa cấu hình | Xong | #6, #7 |
| Bổ sung | Dọn cổng COM ẩn, cố định số COM, dọn danh sách cổng Add Printer | Xong | #8, #9 |
| Bổ sung | Thanh menu File, Settings, Help | Xong | #10 |
| 7 | Đóng gói exe bằng PyInstaller, hướng dẫn cài driver | Xong | #11 |
| Bổ sung | Tab Console: đọc serial nhiều cổng, gửi lệnh, Reset board, log mỗi cổng ra file (đã thử trên board thật COM7, COM5) | Xong | #13, #14, #15, #16 |

Hướng dẫn sử dụng có ảnh: [tiếng Việt](docs/HUONG_DAN.md) · [English](docs/USER_GUIDE.md). Bản thiết kế: [docs/design.md](docs/design.md). Cài driver và chuẩn bị máy nạp: [docs/cai-driver.md](docs/cai-driver.md).

## Tính năng

Ứng dụng có 2 tab trong cùng một cửa sổ.

**Tab Đóng gói firmware**

- Đầu vào là thư mục Arduino IDE tạo ra khi chọn *Sketch > Export Compiled Binary* (`<sketch>\build\esp32.esp32.<board>\`).
- Tự nhận chip, flash size, bảng phân vùng; cảnh báo cấu hình lệch (ví dụ `FlashSize` và `PartitionScheme` không khớp).
- Tạo ảnh LittleFS từ thư mục `data\` của sketch.
- Xuất một gói firmware gồm file full-size, thư mục `parts\` và `manifest.json`.
- So sánh với bản đọc full flash từ chip mẫu.

**Tab Nạp hàng loạt**

- Quét cổng COM theo USB VID/PID (CP210x, CH340, CH9102/CH343, FTDI, USB gốc của Espressif); gán trạm theo vị trí cổng USB.
- Nạp song song, mỗi cổng một tiến trình riêng; số board song song cấu hình được (mặc định 20).
- 5 chế độ: Chỉ đọc thông tin, Chỉ Erase, Erase và Flash, Flash giữ NVS và LittleFS, Đọc full flash ra file.
- Tự chọn đúng firmware theo dòng chip đọc được (ESP32, ESP32-S3, ESP32-C3...), từ chối khi chip không tương thích với bản build.
- Ghi kết quả từng chip (chip, MAC, flash, kết quả, thời gian) vào CSV và xuất Excel.

## Công nghệ

- Python 3.11+
- [esptool](https://github.com/espressif/esptool) 5.7 (khóa cứng phiên bản), dùng qua API Python
- PySide6 (giao diện Qt), pyserial, openpyxl
- esp-idf-nvs-partition-gen (tạo ảnh NVS nạp sẵn)
- PyInstaller để đóng gói thành file .exe

## Dùng thử bản đang phát triển

Cần Python 3.11 trở lên.

```powershell
git clone https://github.com/vuhq228/atc-esp32-flash-tool
cd atc-esp32-flash-tool
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]

# Mở cửa sổ ứng dụng (2 tab: Đóng gói, Nạp hàng loạt)
atc-flash-tool
# hoặc không có cửa sổ dòng lệnh đi kèm:
atc-flash-tool-gui

# Phân tích bản build (đường dẫn sketch, build\ hoặc build\esp32.esp32.<board>\)
atc-flash-tool analyze D:\duong\dan\toi\sketch
atc-flash-tool analyze D:\duong\dan\toi\sketch --json

# Tạo gói firmware (full.bin + parts\ + manifest.json)
atc-flash-tool package D:\duong\dan\toi\sketch --out D:\FirmwarePackages --fw-version 2.0.1 --psram required

# So bản đọc full flash từ chip mẫu với gói
atc-flash-tool compare chip_mau.bin D:\FirmwarePackages\ATC_HASS_FW-2.0.1

# Nạp một board (worker; giao diện gọi lệnh này cho từng cổng)
atc-flash-tool worker --port COM7 --mode info --text
atc-flash-tool worker --port COM7 --mode flash --package D:\FirmwarePackages\ATC_HASS_FW-2.0.1 --text
atc-flash-tool worker --port COM7 --mode update --package D:\FirmwarePackages\ATC_HASS_FW-2.0.2 --text
atc-flash-tool worker --port COM7 --mode read --output chip_mau.bin --text
atc-flash-tool worker --port COM7 --mode erase --text

# Chạy test
pytest
```

### Giao diện

Ảnh chụp từng tab và menu nằm trong [hướng dẫn sử dụng](docs/HUONG_DAN.md).

- **Tab Đóng gói:** chọn thư mục sketch (đã chạy Sketch > Export Compiled Binary). Bảng liệt kê mọi bản build với chip, flash, PSRAM, bảng phân vùng và kết quả kiểm tra; bấm một dòng để xem chi tiết và cảnh báo. Bản sao lưu (thư mục build đã đổi tên) không được tích sẵn. Nhập phiên bản firmware, chọn PSRAM, thư mục lưu rồi bấm **Tạo gói**; **Dùng gói này ở tab Nạp** chuyển sang tab Nạp với gói vừa tạo. Lựa chọn tên gói, PSRAM và giữ hệ tệp được nhớ theo từng sketch.
- **Tab Nạp hàng loạt:** công cụ quét cổng COM mỗi giây và chỉ hiện cổng có VID:PID của chip USB-UART thường gặp trên board ESP32 (CP210x, CH340, CH9102, CH343, FTDI, USB gốc của ESP). Mỗi vị trí cắm USB được gán một số trạm cố định, lưu giữa các lần mở, nên “Trạm 3” luôn là cùng một cổng trên hub kể cả khi số COM đổi. Chọn gói, chọn chế độ, tích các trạm rồi bấm **Bắt đầu**; mỗi trạm chạy một worker riêng, tối đa số board cùng lúc theo Cài đặt (mặc định 20). Gói có nhiều dòng chip thì mỗi trạm tự lấy phần đúng với chip đọc được. Erase và Flash, Chỉ Erase hỏi xác nhận trước vì xóa NVS. Bấm vào một dòng để xem nhật ký; chuột phải để chạy lại một trạm, đọc full flash ra file, dừng trạm hoặc sao chép MAC.
- **Kết quả:** mỗi board xong (OK, lỗi, bỏ qua, đã dừng) được ghi ngay một dòng vào file CSV của phiên (`Documents\ATC ESP32 Flash Tool\logs\<ngày>_<giờ>.csv`, UTF-8 có BOM để Excel đọc đúng tiếng Việt): thời gian, trạm, cổng, chip USB, chip, tính năng, thạch anh, MAC, flash, PSRAM, bảo mật, chế độ, gói, firmware, SHA-256, kết quả, thời gian xử lý, baud, lỗi và gợi ý. Nếu file đang mở trong Excel, dòng được giữ lại và ghi bù ở lần sau. **Xuất Excel** tạo file .xlsx của phiên, có dòng tiêu đề cố định, bộ lọc và tô màu cột Kết quả.
- **Tự chạy khi cắm:** board cắm vào trạm là chạy ngay chế độ đang chọn, không hỏi lại (hỏi xác nhận một lần lúc bật). Board đang cắm sẵn không bị chạy; cổng mất dưới 1,5 giây (chip USB gốc đang reset) không tính là board mới. Khi bật, gói và chế độ bị khóa.
- **Bỏ qua board đã nạp:** board có MAC đã nạp OK trong các file kết quả thì không ghi lại, báo BỎ QUA.
- **Khóa cấu hình:** đặt mật khẩu rồi khóa; khi khóa, công nhân chỉ bấm Bắt đầu, Dừng, Tự chạy khi cắm; gói, chế độ, Cài đặt và tab Đóng gói cần mật khẩu. Trạng thái khóa được giữ khi mở lại ứng dụng.
- **Tab Console:** đọc dữ liệu serial của các cổng ESP32 đang cắm (mỗi cổng một tab dọc, nền đen, baud chọn riêng từng cổng, tìm/lọc, tự cuộn, dấu thời gian), gửi lệnh tới nhiều cổng cùng lúc, Reset board qua RTS, và tự ghi log mỗi cổng ra file `{COM}-logs-{MAC}-{yyyymmdd-hhmmss}.txt` trong thư mục logs. Cổng đang nạp flash bị khóa; nạp vào cổng đang mở console thì hỏi đóng console hay từ chối. Chi tiết trong [docs/HUONG_DAN.md](docs/HUONG_DAN.md).
- **Thanh menu** File (chọn gói, chọn sketch, xuất Excel, mở thư mục kết quả và bản đọc flash, thoát), Settings (cài đặt, khóa cấu hình, đổi mật khẩu, tự chạy khi cắm, bỏ qua board đã nạp, hiện mọi cổng USB, đánh số lại trạm, tab Dọn COM), Help (hướng dẫn nhanh, mở thư mục cài đặt và nhật ký, giới thiệu). Menu chỉ gọi các chức năng đã có và theo đúng trạng thái khóa; không có mục xóa flash hay dọn cổng trực tiếp trong menu.
- **Tab Dọn COM** (chỉ chạy trên Windows, chỉ đọc cổng khi mở tab lần đầu; bị khóa khi bật Khóa cấu hình): Windows cấp số COM mới cho mỗi board có chip USB-UART mang số serial riêng (CH343, CH9102, USB gốc của ESP32-S3/C3) và giữ lại cổng của board đã rút. Tab này liệt kê mọi cổng Windows đang lưu, cho gỡ các cổng ẩn (chỉ tích sẵn cổng của chip nạp ESP32; cổng đang cắm không bao giờ bị gỡ) và cho cố định số COM theo lỗ cắm cho từng loại chip (`IgnoreHWSerNumVVVVPPPP` trong `usbflags`). Trước khi gỡ, danh sách và bảng số COM được lưu trong thư mục kết quả. Bước thay đổi chạy với quyền Administrator (Windows hỏi một lần); không chạy được khi đang nạp hoặc đang bật Tự chạy khi cắm. Dòng lệnh: `atc-flash-tool com-status`, `com-clean --dry-run`, `com-pin --add 1A86:55D3`.
  Tab còn có mục **Danh sách cổng của Add Printer**: Windows thêm `COMn:` vào danh sách cổng máy in mỗi khi cấp số COM mới và không bao giờ xóa, nên danh sách dài mãi. Nút *Dọn cổng COM thừa* xóa các mục `COMn:` không còn thiết bị (giữ COM1-COM4, số đang dùng và cổng của máy in đã cài; sao lưu `.reg` trước, rồi khởi động lại dịch vụ in). Dòng lệnh: `printer-ports`, `printer-ports-clean --dry-run`.
- **Cài đặt:** baud thử lần lượt, số board cùng lúc, thời gian hết giờ mỗi board, thư mục lưu kết quả CSV và bản đọc full flash, mật khẩu khóa, danh sách VID:PID, đánh số lại các trạm. Cài đặt lưu ở `%APPDATA%\ATC ESP32 Flash Tool\settings.json`.

Chế độ `update` (Flash giữ NVS) ghi từng phần trong `parts\` của gói, bỏ qua các phân vùng trong `preserveOnUpdate` (luôn có `nvs`, `nvs_keys`; thêm phân vùng hệ tệp nếu gói được tạo với `--keep-fs`), và vẫn ghi `otadata` để chip khởi động app mới. Công cụ đọc bảng phân vùng trên chip trước; nếu khác bảng trong gói thì từ chối và yêu cầu dùng Erase và Flash.

Lệnh `package` tạo thư mục `<tên>-<phiên bản>\` gồm `manifest.json` và một thư mục con cho mỗi dòng chip (`esp32\`, `esp32s3\`...). Mỗi thư mục con có file `<tên>-<phiên bản>-<chip>-<dung lượng>-full.bin` (ảnh đủ flash, dùng cho chế độ Erase và Flash) và thư mục `parts\` (từng vùng, dùng cho chế độ Flash giữ NVS). Tùy chọn:

- `--psram none|required`: bắt buộc khi bản build không có `build.options.json` (Arduino IDE 2 mới không xuất file này).
- `--no-fs`: không tạo ảnh LittleFS từ thư mục `data\` của sketch. File sao lưu (`*.bak`, `*.orig`, `*.tmp`...) trong `data\` luôn bị bỏ qua.
- `--keep-fs`: chế độ Flash giữ NVS giữ cả phân vùng hệ tệp. Mặc định phân vùng này được ghi lại để mạch có giao diện web mới, dữ liệu firmware lưu trong đó sẽ mất.
- `--nvs-csv file.csv`: nạp sẵn NVS từ file CSV theo định dạng của ESP-IDF (chỉ ghi ở chế độ Erase và Flash).
- `--build <thư mục>`: chọn bản build cụ thể. Mặc định công cụ bỏ qua các thư mục build đã đổi tên (bản sao lưu).

Lệnh `analyze` in ra chip, flash mode/tần số/dung lượng, danh sách file và địa chỉ nạp, bảng phân vùng (kèm kiểm tra MD5), vị trí `mklittlefs` trong Arduino15, cùng các lỗi và cảnh báo cấu hình. Mã thoát là 1 nếu có lỗi.

## Bản exe cho Windows

Không cần cài Python: giải nén thư mục `ATC-ESP32-Flash-Tool` rồi mở `ATC-ESP32-Flash-Tool.exe` (dòng lệnh: `atc-flash-tool-cli.exe`). Bản exe dựng bằng PyInstaller (một thư mục, hai file chạy dùng chung thư viện):

```
pip install -e . pyinstaller
pyinstaller packaging/atc-flash-tool.spec --noconfirm
dist\ATC-ESP32-Flash-Tool\atc-flash-tool-cli.exe selftest --gui
```

Workflow `build-exe` dựng trên Windows, chạy `selftest` và thử worker từ exe không có cửa sổ, rồi đưa file zip lên mục artifacts. Khi đẩy tag `v*` (ví dụ `v1.0.0`), workflow còn tạo GitHub Release và đính file zip vào đó. Cài driver USB-UART, hub, số COM và những lưu ý khi chạy bản exe: [docs/cai-driver.md](docs/cai-driver.md).

## Giấy phép

Mã nguồn phát hành theo giấy phép **GNU General Public License v2.0 hoặc mới hơn** (GPL-2.0-or-later), tương thích với esptool (GPL-2.0). Toàn văn giấy phép nằm trong file [LICENSE](LICENSE).

Copyright (C) 2026 Vũ Hoàng

Chương trình này là phần mềm tự do; bạn có thể phân phối lại và/hoặc sửa đổi theo các điều khoản của GNU General Public License do Free Software Foundation công bố, phiên bản 2 hoặc (tùy bạn chọn) bất kỳ phiên bản nào mới hơn. Chương trình được phân phối với hy vọng sẽ hữu ích nhưng **không kèm bất kỳ bảo đảm nào**, kể cả bảo đảm ngầm định về khả năng thương mại hay sự phù hợp cho một mục đích cụ thể.
