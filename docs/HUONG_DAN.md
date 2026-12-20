# Hướng dẫn sử dụng ATC ESP32 Flash Tool

English version: [USER_GUIDE.md](USER_GUIDE.md)

Công cụ làm hai việc: **đóng gói firmware** ESP32 từ bản build của Arduino IDE, và **nạp hàng loạt** gói đó xuống nhiều board cùng lúc. Ảnh trong tài liệu chụp từ bản 0.1.0.dev0 trên Windows 11.

Mục lục: [Cài đặt](#1-cài-đặt-và-mở-ứng-dụng) · [Đóng gói](#2-tab-đóng-gói) · [Nạp hàng loạt](#3-tab-nạp-hàng-loạt) · [Dọn COM](#4-tab-dọn-com) · [Console](#5-tab-console) · [Menu](#6-thanh-menu) · [Cài đặt](#7-cài-đặt) · [Khóa cấu hình](#8-khóa-cấu-hình) · [Kết quả](#9-kết-quả-csv-và-excel) · [Dòng lệnh](#10-dòng-lệnh) · [Lỗi thường gặp](#11-lỗi-thường-gặp)

## 1. Cài đặt và mở ứng dụng

**Cách 1, bản exe (khuyên dùng cho máy nạp).** Giải nén cả thư mục `ATC-ESP32-Flash-Tool` ra ổ đĩa (đừng chạy trong file zip) rồi mở `ATC-ESP32-Flash-Tool.exe`. Không cần cài Python. Windows SmartScreen có thể cảnh báo vì file chưa ký số: chọn **More info**, **Run anyway**.

**Cách 2, từ mã nguồn.** Cần Python 3.11 trở lên:

```powershell
git clone https://github.com/vuhq228/atc-esp32-flash-tool
cd atc-esp32-flash-tool
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
atc-flash-tool
```

Máy nạp cần cài driver USB-UART của board (CP210x, CH340, CH343/CH9102...) và dùng hub USB có nguồn riêng: xem [cai-driver.md](cai-driver.md). Máy chỉ đóng gói cần có Arduino IDE đã cài (công cụ tìm `mklittlefs.exe` trong thư mục Arduino15 để tạo LittleFS).

Cửa sổ có 4 tab: **Đóng gói**, **Nạp hàng loạt**, **Dọn COM**, **Console**, và thanh menu File, Settings, Help.

## 2. Tab Đóng gói

![Tab Đóng gói](images/tab-dong-goi.png)

Tab này biến thư mục build của Arduino thành một **gói firmware** để mang đi nạp.

1. Trong Arduino IDE chọn **Sketch > Export Compiled Binary**. Arduino tạo thư mục `build\esp32.esp32.<board>\` cạnh sketch.
2. Bấm **Chọn...** ở ô *Thư mục sketch* (hoặc File > Chọn thư mục sketch). Bảng liệt kê mọi bản build tìm thấy, gồm chip, flash, PSRAM, bảng phân vùng và kết quả kiểm tra. Bản sao lưu (thư mục build đã đổi tên) không được tích sẵn.
3. Bấm một dòng để xem chi tiết ở khung bên dưới: danh sách file và địa chỉ nạp, bảng phân vùng. Dòng **Cảnh báo** hoặc lỗi nói rõ cấu hình lệch, ví dụ `FlashSize` và `PartitionScheme` không khớp nhau. Đọc kỹ trước khi tạo gói.
4. Điền phần **Tạo gói**:
   - *Tên gói*: mặc định là tên sketch.
   - *Phiên bản firmware*: ví dụ `2.0.0`. Tên thư mục gói là `<tên>-<phiên bản>`.
   - *PSRAM*: *Theo build* hoặc chọn thủ công. Bắt buộc chọn khi bản build không có `build.options.json` (Arduino IDE 2 mới không xuất file này).
   - *Tạo ảnh LittleFS từ thư mục data*: tích nếu sketch có thư mục `data\`.
   - *Chế độ Flash giữ NVS giữ cả hệ tệp*: mặc định chế độ giữ NVS vẫn ghi lại phân vùng hệ tệp (để mạch có giao diện web mới, dữ liệu firmware lưu trong đó sẽ mất). Tích ô này nếu muốn giữ cả hệ tệp.
   - *NVS nạp sẵn*: tùy chọn, chọn file CSV theo định dạng ESP-IDF; chỉ được ghi ở chế độ Erase và Flash.
   - *Lưu gói vào*: thư mục chứa các gói.
5. Bấm **Tạo gói**. Kết quả là thư mục `<tên>-<phiên bản>\` có `manifest.json` và một thư mục con cho mỗi dòng chip (`esp32\`, `esp32s3\`...). Mỗi thư mục có file `...-full.bin` (ảnh đủ flash) và thư mục `parts\` (từng vùng).
6. Bấm **Dùng gói này ở tab Nạp** để chuyển sang tab Nạp hàng loạt với gói vừa tạo.

Tên gói, PSRAM và lựa chọn giữ hệ tệp được nhớ theo từng sketch.

## 3. Tab Nạp hàng loạt

![Tab Nạp hàng loạt](images/tab-nap-hang-loat.png)

Đây là tab chính khi chạy dây chuyền.

**Chuẩn bị**

1. Chọn **gói firmware** (**Chọn gói...** hoặc File > Chọn gói firmware, `Ctrl+O`). Dòng bên dưới hiện tên gói, các dòng chip có trong gói, flash tối thiểu, yêu cầu PSRAM và phân vùng được giữ.
2. Cắm board vào hub. Công cụ quét cổng COM mỗi giây và chỉ hiện cổng có chip USB-UART thường gặp trên board ESP32 (CP210x, CH340, CH9102, CH343, FTDI, USB gốc của ESP). Cần thấy cổng khác thì tích **Hiện mọi cổng USB**.
3. Mỗi vị trí cắm USB được gán một **số trạm** cố định, nhớ giữa các lần mở. “Trạm 3” luôn là cùng một lỗ trên hub, kể cả khi số COM đổi. Cắm mỗi board vào một lỗ cố định.

**Chọn chế độ**

| Chế độ | Việc làm | Có xóa dữ liệu không |
|---|---|---|
| Flash giữ NVS | Ghi từng phần trong `parts\`, bỏ qua `nvs`, `nvs_keys` (và hệ tệp nếu gói tạo với giữ hệ tệp), vẫn ghi `otadata` | Giữ NVS. Từ chối nếu bảng phân vùng trên chip khác gói |
| Erase và Flash | Xóa sạch flash rồi nạp ảnh đủ flash | **Xóa hết**, gồm NVS. Hỏi xác nhận trước |
| Chỉ Erase | Xóa flash | **Xóa hết**. Hỏi xác nhận trước |
| Chỉ đọc thông tin | Đọc chip, MAC, flash, PSRAM | Không ghi gì |
| Đọc full flash | Đọc toàn bộ flash ra file `.bin` | Không ghi gì |

Với gói có nhiều dòng chip, mỗi trạm tự lấy phần đúng với chip đọc được. Chip không tương thích với bản build thì bị từ chối.

**Chạy**

1. Tích các trạm cần chạy (**Chọn tất cả**, **Bỏ chọn** giúp nhanh hơn), rồi bấm **Bắt đầu**. Mỗi trạm chạy một tiến trình riêng; số board chạy cùng lúc tối đa theo Cài đặt (mặc định 20).
2. Theo dõi cột *Tiến trình* và *Kết quả* (OK, lỗi, bỏ qua, đã dừng). Bấm vào một dòng để xem nhật ký ở khung dưới.
3. **Dừng** dừng mọi trạm đang chạy. Chuột phải vào một dòng để chạy lại trạm đó, đọc full flash ra file, dừng trạm hoặc sao chép MAC. **Xóa dòng đã rút** dọn các dòng của board đã rút.

**Tự chạy khi cắm.** Tích ô này (hỏi xác nhận một lần), board cắm vào trạm là chạy ngay chế độ đang chọn, không hỏi lại. Board đang cắm sẵn không bị chạy. Khi bật, gói và chế độ bị khóa.

**Bỏ qua board đã nạp.** Board có MAC đã nạp OK trong các file kết quả thì không ghi lại, báo BỎ QUA.

**Board không vào chế độ nạp.** Giữ nút BOOT, bấm RST rồi nhả BOOT, sau đó chạy lại trạm đó (chuột phải, chạy lại).

## 4. Tab Dọn COM

![Tab Dọn COM](images/tab-don-com.png)

Windows cấp **số COM mới** cho mỗi board có chip USB-UART mang số serial riêng (CH343, CH9102, USB gốc của ESP32-S3/C3) và giữ lại cổng của board đã rút, nên số COM tăng mãi. Tab này (chỉ có trên Windows) xử lý ba việc. Danh sách chỉ được đọc khi mở tab lần đầu; bấm **Đọc lại** để cập nhật.

- **Dọn cổng ẩn.** Liệt kê cổng của board đã rút. Cổng của chip nạp ESP32 được tích sẵn, cổng khác (Bluetooth, modem, thiết bị lạ) phải tự tích. Cổng đang cắm không bao giờ bị gỡ. Bấm **Dọn các cổng đã tích...**.
- **Cố định số COM theo lỗ cắm.** Sau khi cố định một loại chip, mọi board loại đó cắm vào cùng một lỗ dùng lại cùng một số COM. Tích loại chip rồi bấm **Cố định loại đã tích**; làm một lần cho mỗi loại, rồi rút ra cắm lại board.
- **Danh sách cổng của Add Printer.** Windows thêm `COMn:` vào danh sách cổng máy in mỗi khi cấp số COM mới mà không bao giờ xóa. Nút **Dọn cổng COM thừa...** xóa các mục không còn thiết bị (giữ COM1-COM4, số đang dùng và cổng của máy in đã cài; sao lưu `.reg` trước, rồi khởi động lại dịch vụ in).

Việc dọn và cố định áp dụng cho cả máy, chạy với quyền Administrator (Windows hỏi một lần), và bị từ chối khi đang nạp hoặc đang bật Tự chạy khi cắm. Trước khi gỡ, danh sách và bảng số COM được lưu trong thư mục con `com` của thư mục kết quả.

## 5. Tab Console

![Tab Console](images/tab-console.png)

Tab Console đọc dữ liệu serial (log in ra của firmware) từ các board đang cắm và gửi lệnh cho chúng.

- **Khung trái** liệt kê cổng có chip USB-UART của board ESP32 (cùng danh sách và cùng ô **Hiện mọi cổng USB** với tab Nạp hàng loạt: tích ở tab nào, tab kia đổi theo). Tích một cổng để mở console; **Mở tất cả** / **Đóng tất cả** mở hoặc đóng cả loạt. Dropdown bên cạnh tên cổng chọn baud cho riêng cổng đó (mặc định 115200, đổi mặc định ở Cài đặt hoặc ô **Baud mặc định**); baud được nhớ theo vị trí cắm USB.
- **Mỗi cổng đang mở là một tab dọc** (dải giữa), có khung nội dung nền đen riêng: ô tìm/lọc dòng, **Tự cuộn**, **Dấu thời gian**, **Xóa** (chỉ xóa màn hình), **Mở thư mục logs**, **Reset board**. Dòng lỗi (`E (`, `ERROR`...) tô đỏ, cảnh báo tô vàng. Màn hình giữ tối đa 5000 dòng mỗi cổng (đổi ở Cài đặt).
- **Gửi lệnh:** khu dưới cùng có ô nhập lệnh dùng chung. Tích cổng nhận lệnh (có thể nhiều cổng), chọn ký tự kết thúc dòng (Không, LF, CR, CRLF), bấm **Gửi** hoặc Enter. Lệnh đã gửi hiện trong log dạng `> lệnh`.
- **Reset board** nhấp chân EN qua RTS và giữ DTR thấp để board khởi động bình thường. Nếu board không reset, bật *Đảo cực RTS/DTR khi Reset board* ở Cài đặt.
- **Log tự động:** mỗi cổng ghi file riêng `{COM}-logs-{MAC}-{yyyymmdd-hhmmss}.txt` trong thư mục logs (cùng chỗ với file kết quả CSV). Chưa biết MAC thì file tạm mang tên `UNKNOWN` rồi đổi tên khi biết MAC: lấy từ lần nạp gần nhất ở tab Nạp hàng loạt, từ số serial USB của chip USB gốc ESP32, hoặc từ dòng `MAC: ...` mà firmware in ra lúc khởi động. Mỗi lần mở lại cổng là một file mới.
- **Cổng đang nạp flash bị khóa** (biểu tượng 🔒, không tích mở được) vì Windows chỉ cho một chương trình mở cổng. Nếu tab Nạp hàng loạt cần nạp một cổng mà console đang mở, hộp thoại hỏi **Đóng console để nạp** hoặc **Từ chối** (từ chối thì trạm báo lỗi “Cổng đang được console dùng”). Nạp xong console không tự mở lại, tích lại cổng để mở.
- Rút board khi đang mở: tab giữ log, báo mất kết nối và tự nối lại khi cắm lại đúng lỗ cắm, kể cả khi số COM đổi.
- Khi bật **Khóa cấu hình**, vẫn xem được log; gửi lệnh và Reset board bị khóa.
- Không dùng chung cổng với tab Dọn COM: đóng các cổng trong Console trước khi dọn hoặc cố định cổng COM.

## 6. Thanh menu

Menu chỉ gọi các chức năng đã có ở các tab và theo đúng trạng thái khóa. Không có mục xóa flash hay dọn cổng trực tiếp trong menu.

**File**

![Menu File](images/menu-file.png)

Chọn gói firmware (`Ctrl+O`), chọn thư mục sketch, Xuất Excel (`Ctrl+E`), mở thư mục kết quả, mở thư mục bản đọc flash, Thoát (`Ctrl+Q`).

**Settings**

![Menu Settings](images/menu-settings.png)

Cài đặt (`Ctrl+,`), Khóa cấu hình, Đổi mật khẩu khóa, Tự chạy khi cắm, Bỏ qua board đã nạp, Hiện mọi cổng USB, Đánh số lại các trạm, Cổng COM trên Windows (mở tab Dọn COM).

**Help**

![Menu Help](images/menu-help.png)

Hướng dẫn nhanh (`F1`), Mở thư mục cài đặt và nhật ký, Giới thiệu.

![Hộp thoại Hướng dẫn nhanh](images/hop-thoai-huong-dan-nhanh.png)

## 7. Cài đặt

![Hộp thoại Cài đặt](images/dialog-cai-dat.png)

Settings > Cài đặt gồm: baud thử lần lượt, số board chạy cùng lúc, thời gian hết giờ mỗi board, thư mục lưu kết quả CSV và bản đọc full flash, ba mục của tab Console (baud mặc định, số dòng giữ trên màn hình, đảo cực RTS/DTR khi Reset board), danh sách chip USB-UART (VID:PID), và đánh số lại các trạm. Board mới dùng chip USB-UART khác thì thêm một dòng `VID:PID tên` vào danh sách.

File cài đặt: `%APPDATA%\ATC ESP32 Flash Tool\settings.json`. Hub thiếu nguồn làm board mất kết nối giữa lúc ghi; nếu gặp, hạ số board chạy cùng lúc.

## 8. Khóa cấu hình

Dành cho dây chuyền có công nhân vận hành. Bấm **Khóa cấu hình** (góc phải trên hoặc menu Settings), đặt mật khẩu. Khi khóa, công nhân chỉ bấm **Bắt đầu**, **Dừng**, **Tự chạy khi cắm**; gói, chế độ, Cài đặt, tab Đóng gói và tab Dọn COM cần mật khẩu. Trạng thái khóa được giữ khi mở lại ứng dụng. Bấm **Mở khóa cấu hình** và nhập mật khẩu để mở.

## 9. Kết quả CSV và Excel

Mỗi board xong (OK, lỗi, bỏ qua, đã dừng) được ghi ngay một dòng vào file CSV của phiên: `Documents\ATC ESP32 Flash Tool\logs\<ngày>_<giờ>.csv`, UTF-8 có BOM để Excel đọc đúng tiếng Việt. Cột gồm thời gian, trạm, cổng, chip USB, chip, tính năng, thạch anh, MAC, flash, PSRAM, bảo mật, chế độ, gói, firmware, SHA-256, kết quả, thời gian xử lý, baud, lỗi và gợi ý. Nếu file đang mở trong Excel, dòng được giữ lại và ghi bù ở lần sau.

**Xuất Excel** (nút hoặc `Ctrl+E`) tạo file `.xlsx` của phiên, có dòng tiêu đề cố định, bộ lọc và tô màu cột Kết quả. **Mở thư mục kết quả** mở thư mục chứa các file này.

## 10. Dòng lệnh

Mọi chức năng chính có lệnh tương ứng (bản exe dùng `atc-flash-tool-cli.exe`):

```powershell
atc-flash-tool analyze D:\duong\dan\sketch
atc-flash-tool package D:\duong\dan\sketch --out D:\FirmwarePackages --fw-version 2.0.1 --psram required
atc-flash-tool worker --port COM7 --mode info --text
atc-flash-tool com-status
```

Danh sách đầy đủ có trong [README](../README.md).

## 11. Lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Không thấy cổng COM của board | Cài driver đúng chip ([cai-driver.md](cai-driver.md)); thử tích *Hiện mọi cổng USB*; thêm VID:PID vào danh sách chip trong Cài đặt |
| Board mất kết nối giữa lúc ghi | Hub thiếu nguồn: dùng hub có nguồn riêng, hạ số board chạy cùng lúc |
| Không kết nối được, board không tự vào chế độ nạp | Giữ BOOT, bấm RST, nhả BOOT, chạy lại trạm |
| Flash giữ NVS bị từ chối | Bảng phân vùng trên chip khác gói; dùng Erase và Flash |
| Chip bị từ chối vì không tương thích | Gói không có phần cho dòng chip đó; tạo gói từ đúng bản build |
| Số COM tăng mãi | Tab Dọn COM: dọn cổng ẩn, cố định số COM theo lỗ cắm |
| Windows cảnh báo khi mở exe | File chưa ký số: More info, Run anyway |
