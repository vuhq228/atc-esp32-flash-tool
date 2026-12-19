# Cài driver USB-UART và chuẩn bị máy nạp

Tài liệu cho người cài công cụ lần đầu trên máy Windows 10/11 dùng nạp hàng loạt.

## 1. Biết board dùng chip USB-UART nào

Cắm một board, mở **Device Manager** (Quản lý thiết bị), mục **Ports (COM & LPT)**, bấm đúp vào cổng, tab **Details**, chọn **Hardware Ids**. Đọc `VID_xxxx&PID_xxxx` rồi đối chiếu:

| Chip | VID:PID | Driver |
|---|---|---|
| CP2102 / CP2104 (Silicon Labs) | `10C4:EA60` | CP210x VCP |
| CH340 / CH341 (WCH) | `1A86:7523` | CH341SER |
| CH343 / CH9102 (WCH) | `1A86:55D3`, `1A86:55D4` | CH343SER |
| FTDI FT232 | `0403:6001` | FTDI VCP |
| USB gốc của ESP32-S3 / C3 | `303A:1001` | Có sẵn trong Windows 10/11, không cần cài |

Công cụ chỉ hiện các cổng có VID:PID trong danh sách này (xem Cài đặt, “Chip USB-UART”). Board mới dùng chip khác thì thêm dòng `VID:PID tên` vào danh sách đó.

## 2. Cài driver

Windows 10/11 thường tự tải driver CP210x và CH340 khi cắm board lần đầu (cần Internet). Nếu cổng không hiện hoặc hiện dấu cảnh báo vàng:

- **CP210x:** tải **CP210x Universal Windows Driver** ở trang [Silicon Labs, CP210x USB to UART Bridge VCP Drivers](https://www.silabs.com/developers/usb-to-uart-bridge-vcp-drivers).
- **CH340, CH343, CH9102:** tải từ trang chủ nhà sản xuất WCH, [wch-ic.com](https://www.wch-ic.com/), mục Downloads, tìm `CH341SER` (CH340/CH341) hoặc `CH343SER` (CH343/CH9102).
- **FTDI:** driver VCP ở [ftdichip.com](https://ftdichip.com/drivers/vcp-drivers/).

Giải nén, chạy file cài đặt bằng quyền quản trị, rồi **rút board ra cắm lại**. Cổng phải hiện ở mục Ports với tên chip và số COM, không có dấu cảnh báo.

Kiểm tra nhanh bằng công cụ: tab **Nạp hàng loạt**, bấm **Quét cổng**, chọn chế độ **Chỉ đọc thông tin** và chạy thử một trạm; chip và MAC phải hiện ra.

## 3. Hub USB và nguồn

- Dùng hub có nguồn riêng, mỗi hub cấp đủ dòng cho số cổng của nó. Nên chia 20 board thành 2 hub 10 cổng, không xếp tầng hub lên nhau.
- Hub thiếu nguồn làm board mất kết nối giữa lúc ghi. Nếu gặp, hạ **Số board chạy cùng lúc** trong Cài đặt.
- Cắm mỗi board vào đúng một lỗ cố định. Công cụ gán “Trạm” theo vị trí lỗ USB, nên Trạm 3 luôn là cùng một lỗ trên hub dù số COM đổi.
- Board không tự vào chế độ nạp (thiếu mạch DTR/RTS): giữ nút BOOT, bấm RST rồi nhả BOOT, sau đó chạy lại trạm đó.

## 4. Số COM tăng mãi

Windows cấp **số COM mới** cho mỗi board có chip mang số serial riêng (CH343, CH9102, USB gốc của ESP) và giữ lại cổng của board đã rút, nên số COM tăng dần và danh sách cổng của “Add Printer” dài ra. Công cụ có tab **Dọn COM** để xử lý:

1. **Dọn cổng ẩn:** gỡ cổng của board đã rút, Windows trả lại số COM. Cổng đang cắm không bao giờ bị gỡ.
2. **Cố định số COM theo lỗ cắm:** sau khi bật cho một loại chip, mọi board loại đó cắm vào cùng một lỗ dùng lại một số COM. Làm một lần cho mỗi loại chip, cần quyền quản trị, rồi rút ra cắm lại các board.
3. **Danh sách cổng của Add Printer:** xóa các mục `COMn:` không còn thiết bị (có sao lưu `.reg` trước).

Việc dọn và cố định áp dụng cho cả máy, chạy với quyền quản trị (Windows hỏi một lần) và bị từ chối khi đang nạp board hoặc đang bật “Tự chạy khi cắm”. Danh sách cổng và bản sao lưu trước mỗi lần dọn nằm trong thư mục kết quả, thư mục con `com`.

## 5. Chạy bản exe

Giải nén cả thư mục `ATC-ESP32-Flash-Tool` ra ổ đĩa (đừng chạy trong file zip) và mở `ATC-ESP32-Flash-Tool.exe`. Không cần cài Python.

- Dòng lệnh dùng `atc-flash-tool-cli.exe`, ví dụ `atc-flash-tool-cli.exe com-status`.
- `atc-flash-tool-cli.exe selftest` kiểm tra các thư viện đi kèm nạp được.
- Cài đặt và số trạm nằm ở `%APPDATA%\ATC ESP32 Flash Tool`, kết quả (CSV) ở `Documents\ATC ESP32 Flash Tool\logs`; không nằm trong thư mục exe. Chép hai thư mục này khi chuyển sang máy khác để giữ cài đặt, số trạm, mật khẩu khóa và danh sách board đã nạp; mở exe lần đầu trên máy mới thì mọi thứ bắt đầu lại từ đầu.
- Công cụ tìm `mklittlefs.exe` trong Arduino15 của người dùng để tạo LittleFS; máy chỉ nạp (không đóng gói) không cần Arduino.
- Windows SmartScreen hoặc phần mềm diệt virus có thể cảnh báo vì file exe chưa được ký số. Chọn **More info**, **Run anyway**, hoặc thêm thư mục vào danh sách tin cậy.
