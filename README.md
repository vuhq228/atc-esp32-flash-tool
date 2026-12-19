# ATC ESP32 Flash Tool

Công cụ Windows có giao diện để **đóng gói firmware** ESP32 từ bản build Arduino IDE và **nạp hàng loạt** xuống nhiều board song song, dùng cho dây chuyền sản xuất.

> **Trạng thái:** đang phát triển. Đã xong giai đoạn 1 (phân tích bản build), giai đoạn 2 (tạo gói firmware, so với bản dump) giai đoạn 3 (worker nạp một cổng COM) và giai đoạn 4 (Flash giữ NVS), chưa có giao diện. Xem bản thiết kế và kế hoạch tại [docs/design.md](docs/design.md).

## Tính năng dự kiến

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

## Công nghệ dự kiến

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

# Phân tích bản build (đường dẫn sketch, build\ hoặc build\esp32.esp32.<board>\)
atc-flash-tool analyze D:\duong\dan\toi\sketch
atc-flash-tool analyze D:\duong\dan\toi\sketch --json

# Tạo gói firmware (full.bin + parts\ + manifest.json)
atc-flash-tool package D:\duong\dan\toi\sketch --out D:\FirmwarePackages --fw-version 2.0.1 --psram required

# So bản đọc full flash từ chip mẫu với gói
atc-flash-tool compare chip_mau.bin D:\FirmwarePackages\ATC_HASS_FW-2.0.1

# Nạp một board (worker; giao diện sau này gọi lệnh này cho từng cổng)
atc-flash-tool worker --port COM7 --mode info --text
atc-flash-tool worker --port COM7 --mode flash --package D:\FirmwarePackages\ATC_HASS_FW-2.0.1 --text
atc-flash-tool worker --port COM7 --mode update --package D:\FirmwarePackages\ATC_HASS_FW-2.0.2 --text
atc-flash-tool worker --port COM7 --mode read --output chip_mau.bin --text
atc-flash-tool worker --port COM7 --mode erase --text

# Chạy test
pytest
```

Chế độ `update` (Flash giữ NVS) ghi từng phần trong `parts\` của gói, bỏ qua các phân vùng trong `preserveOnUpdate` (luôn có `nvs`, `nvs_keys`; thêm phân vùng hệ tệp nếu gói được tạo với `--keep-fs`), và vẫn ghi `otadata` để chip khởi động app mới. Công cụ đọc bảng phân vùng trên chip trước; nếu khác bảng trong gói thì từ chối và yêu cầu dùng Erase và Flash.

Lệnh `package` tạo thư mục `<tên>-<phiên bản>\` gồm `manifest.json` và một thư mục con cho mỗi dòng chip (`esp32\`, `esp32s3\`...). Mỗi thư mục con có file `<tên>-<phiên bản>-<chip>-<dung lượng>-full.bin` (ảnh đủ flash, dùng cho chế độ Erase và Flash) và thư mục `parts\` (từng vùng, dùng cho chế độ Flash giữ NVS). Tùy chọn:

- `--psram none|required`: bắt buộc khi bản build không có `build.options.json` (Arduino IDE 2 mới không xuất file này).
- `--no-fs`: không tạo ảnh LittleFS từ thư mục `data\` của sketch. File sao lưu (`*.bak`, `*.orig`, `*.tmp`...) trong `data\` luôn bị bỏ qua.
- `--keep-fs`: chế độ Flash giữ NVS giữ cả phân vùng hệ tệp. Mặc định phân vùng này được ghi lại để mạch có giao diện web mới, dữ liệu firmware lưu trong đó sẽ mất.
- `--nvs-csv file.csv`: nạp sẵn NVS từ file CSV theo định dạng của ESP-IDF (chỉ ghi ở chế độ Erase và Flash).
- `--build <thư mục>`: chọn bản build cụ thể. Mặc định công cụ bỏ qua các thư mục build đã đổi tên (bản sao lưu).

Lệnh `analyze` in ra chip, flash mode/tần số/dung lượng, danh sách file và địa chỉ nạp, bảng phân vùng (kèm kiểm tra MD5), vị trí `mklittlefs` trong Arduino15, cùng các lỗi và cảnh báo cấu hình. Mã thoát là 1 nếu có lỗi.

## Giấy phép

Mã nguồn phát hành theo giấy phép **GNU General Public License v2.0 hoặc mới hơn** (GPL-2.0-or-later), tương thích với esptool (GPL-2.0). Toàn văn giấy phép nằm trong file [LICENSE](LICENSE).

Copyright (C) 2026 Vũ Hoàng

Chương trình này là phần mềm tự do; bạn có thể phân phối lại và/hoặc sửa đổi theo các điều khoản của GNU General Public License do Free Software Foundation công bố, phiên bản 2 hoặc (tùy bạn chọn) bất kỳ phiên bản nào mới hơn. Chương trình được phân phối với hy vọng sẽ hữu ích nhưng **không kèm bất kỳ bảo đảm nào**, kể cả bảo đảm ngầm định về khả năng thương mại hay sự phù hợp cho một mục đích cụ thể.
