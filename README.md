# ATC ESP32 Flash Tool

Công cụ Windows có giao diện để **đóng gói firmware** ESP32 từ bản build Arduino IDE và **nạp hàng loạt** xuống nhiều board song song, dùng cho dây chuyền sản xuất.

> **Trạng thái:** đang ở giai đoạn thiết kế, chưa có code. Xem bản thiết kế đầy đủ tại [docs/design.md](docs/design.md).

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
- PyInstaller để đóng gói thành file .exe

## Giấy phép

Mã nguồn phát hành theo giấy phép **GNU General Public License v2.0 hoặc mới hơn** (GPL-2.0-or-later), tương thích với esptool (GPL-2.0). Toàn văn giấy phép nằm trong file [LICENSE](LICENSE).

Copyright (C) 2026 Vũ Hoàng

Chương trình này là phần mềm tự do; bạn có thể phân phối lại và/hoặc sửa đổi theo các điều khoản của GNU General Public License do Free Software Foundation công bố, phiên bản 2 hoặc (tùy bạn chọn) bất kỳ phiên bản nào mới hơn. Chương trình được phân phối với hy vọng sẽ hữu ích nhưng **không kèm bất kỳ bảo đảm nào**, kể cả bảo đảm ngầm định về khả năng thương mại hay sự phù hợp cho một mục đích cụ thể.
