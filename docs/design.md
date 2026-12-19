# ATC ESP32 Flash Tool: đóng gói firmware và nạp hàng loạt trong một ứng dụng

> Bản thiết kế ngày 2026-12-18, chép từ [tài liệu thiết kế trực tuyến](https://claude.ai/artifact/BqiWE573ixKKU9ZZyaYB4o). Trạng thái: thiết kế, chưa có code.

## Tóm tắt và đề xuất

Hai công cụ được gộp thành **một ứng dụng Windows có 2 tab**, viết bằng **Python 3.11+ với thư viện esptool 5.x và giao diện PySide6 (Qt)**, đóng gói thành file .exe. Đầu vào duy nhất là thư mục mà Arduino IDE tạo ra khi chọn *Sketch > Export Compiled Binary* (`<sketch>\build\esp32.esp32.<board>\`).

- **Tab 1, Đóng gói firmware:** chọn thư mục sketch hoặc thư mục build, ứng dụng tự nhận chip, flash size, bảng phân vùng, kiểm tra lỗi cấu hình, tạo ảnh LittleFS từ `data\`, rồi ghép thành một **gói firmware**: file full-size (giống bản đọc full flash), thư mục `parts\` và `manifest.json`.
- **Tab 2, Nạp hàng loạt:** nạp gói firmware xuống nhiều chip song song. Mỗi cổng COM chạy trong một tiến trình con riêng, nên một chip lỗi không làm treo các chip khác.

- **Quét cổng:** lọc theo USB VID/PID của các chip USB-UART phổ biến và USB gốc của Espressif, tùy chọn kết nối thử để xác nhận đúng là ESP.
- **5 chế độ xử lý:** Chỉ đọc thông tin, Chỉ Erase, Erase và Flash (ghi file full-size), Flash giữ NVS (ghi từng phần trong `parts\`), Đọc full flash ra file (để so với chip mẫu).
- **Tự chọn firmware theo chip:** khi sketch có nhiều bản build (ví dụ `esp32da` và `esp32s3`), mỗi chip cắm vào được nạp đúng gói của dòng chip đó.
- **Thông tin chip:** loại chip và revision, tính năng, thạch anh, MAC, mã và dung lượng flash, trạng thái bảo mật.
- **Kết quả:** ghi liền vào CSV sau mỗi chip, xuất thêm Excel .xlsx khi cần.

Thời gian ước tính để có bản dùng được trên dây chuyền: khoảng 24 ngày làm việc cho một người (5 tuần). Script PowerShell `make_flash_release.ps1` hiện có vẫn giữ nguyên để làm bản phát hành cho ESP Web Tools. Tài liệu này chỉ là nghiên cứu và thiết kế; chưa có code nào được viết. Chi tiết kỹ thuật phần ghép bin nằm ở tài liệu [Công cụ ghép file bin full flash cho ESP32](https://claude.ai/artifact/2DXwqqzQnNKfgNxNuhEv99).

## Đầu vào và tab Đóng gói firmware

Ứng dụng chỉ cần thư mục Export Compiled Binary; mọi thông tin còn lại đều đọc được từ các file trong đó. Với dự án ATC_HASS_FW hiện tại (core esp32 3.3.12), thư mục build đã có sẵn những file sau.

| File trong thư mục build | Ứng dụng dùng để làm gì |
|---|---|
| `*.ino.bootloader.bin` | Ghi ở 0x1000 (ESP32, S2) hoặc 0x0 (S3, C3, C6...); header cho biết chip, flash mode, flash size |
| `*.ino.partitions.bin` | Bảng phân vùng ở 0x8000; vị trí app, otadata, nvs, spiffs/littlefs |
| `boot_app0.bin` | otadata ở 0xE000, chọn khởi động app0 |
| `*.ino.bin` | Ứng dụng, ghi ở phân vùng app đầu tiên (thường 0x10000) |
| `*.ino.merged.bin` | Ảnh ghép sẵn đủ flash size, dùng để đối chiếu |
| `flash_args` | Offset và flash mode/freq/size chính xác của bản build |
| `build.options.json` | FQBN: board, FlashSize, PartitionScheme |
| `<sketch>\data\` (nếu có) | Tạo ảnh LittleFS bằng `mklittlefs.exe` của Arduino15 |

### Các bước khi bấm “Tạo gói”

1. **Tìm bản build:** chọn thư mục sketch thì ứng dụng liệt kê mọi thư mục con `build\esp32.esp32.*`, mỗi thư mục là một dòng (một dòng chip).
2. **Phân tích:** đọc chip_id trong header bootloader và đối chiếu với FQBN; lấy offset từ `flash_args`; đọc bảng phân vùng và kiểm tra MD5.
3. **Kiểm tra lỗi cấu hình:** phân vùng không chồng nhau, nằm gọn trong flash size, app vừa phân vùng. Ví dụ bản S3 hiện tại bị cảnh báo (không chặn) vì `FlashSize=4M` nhưng `PartitionScheme=default_8MB`.
4. **Tạo ảnh dữ liệu:** LittleFS từ `data\` đúng kích thước phân vùng (`-p 256 -b 4096` như script hiện có); tùy chọn NVS nạp sẵn từ file CSV.
5. **Ghép:** gọi `merge_bin` của esptool, đệm 0xFF tới đủ flash size.
6. **Kiểm tra đầu ra:** so từng vùng với file nguồn, `image-info` trên bootloader và app.
7. **Xuất gói:** `<tên>-<version>-<chip>-<size>-full.bin`, thư mục `parts\`, và `manifest.json` ghi chip, flash size, danh sách phần, SHA-256 và các vùng cần giữ (`preserveOnUpdate`).

Gói firmware là đầu vào của tab Nạp hàng loạt. Tab nạp đọc `manifest.json` để biết chip nào nhận gói nào, ghi file full-size cho chế độ Erase và Flash, và ghi từng phần trong `parts\` (bỏ qua vùng `preserveOnUpdate`) cho chế độ Flash giữ NVS. Người dùng cũng có thể kéo thả thẳng thư mục build vào tab nạp; ứng dụng sẽ tạo gói tạm trước khi nạp.

Tab này còn có nút **So với bản dump**: chọn file đọc full flash từ chip mẫu, ứng dụng chia theo bảng phân vùng và báo từng vùng giống, khác hay bỏ qua (nvs, otadata, coredump, app1 là vùng runtime).

### Quy tắc tương thích giữa bản build và chip thật

Tham số lấy theo bản build (flash size, bảng phân vùng, chip). Khi nạp, ứng dụng đọc chip thật rồi so; nếu tương thích thì cho ghi, nếu xung đột thì từ chối và báo rõ lý do.

| Kiểm tra | Cho ghi | Từ chối |
|---|---|---|
| Dòng chip | Chip đọc được trùng chip của bản build (ESP32, S3, C3) | Khác dòng chip |
| Flash size | Flash thật lớn hơn hoặc bằng flash size trong build (ví dụ build 4 MB, chip 16 MB: chỉ phí dung lượng) | Flash thật nhỏ hơn flash size trong build |
| Bảng phân vùng | Vùng cuối cùng kết thúc trong dung lượng flash thật (ví dụ bảng 8 MB trên chip 16 MB: cho ghi) | Bảng kết thúc vượt dung lượng flash thật, hoặc các vùng chồng nhau |
| PSRAM | PSRAM thật lớn hơn hoặc bằng cấu hình build, hoặc build không bật PSRAM | Build bật PSRAM nhưng chip không có PSRAM (có thể làm chip không khởi động) |
| Chế độ giữ NVS/LittleFS | Bảng phân vùng trên chip trùng bảng trong gói | Bảng khác: yêu cầu Erase và Flash |

Tôi hiểu câu “4 MB nhưng thực tế 8 MB thì vẫn cho ghi” là nói về flash; PSRAM riêng vì cấu hình PSRAM sai (đặc biệt kiểu OPI của S3 N16R8) có thể khiến chip không lên, nên chỉ cho qua khi build không đòi nhiều hơn chip có. Thông tin PSRAM lấy từ FQBN trong build.options.json và từ chip qua get_chip_features().

## Nghiên cứu

### esptool làm được gì cho công cụ này

[esptool](https://pypi.org/p/esptool) bản mới nhất là 5.7.0 (24/11/2026), cần Python 3.10 trở lên, giấy phép GPL-2.0. Từ bản 5, esptool có [API Python công khai](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/scripting.html) trong module `esptool.cmds`, được Espressif khuyến nghị dùng khi lập trình thay vì gọi dòng lệnh ([blog v5](https://developer.espressif.com/blog/2025/04/esptool-v5/)).

| Việc cần làm | Hàm esptool | Ghi chú |
|---|---|---|
| Kết nối và nhận chip | `detect_chip(port, baud)` hoặc `connect_esp(...)` | Tự reset vào chế độ nạp qua DTR/RTS |
| Chạy stub tăng tốc | `run_stub(esp)` | Bắt buộc để nạp nhanh ở 921600 baud |
| Gắn flash | `attach_flash(esp)` | Phải gọi trước mọi lệnh flash |
| Đọc thông tin | `chip_id`, `read_mac`, `flash_id`, `get_security_info` | Các hàm này in ra log, không trả về giá trị |
| Xóa | `erase_flash(esp)`, `erase_region(esp, addr, size)` | Địa chỉ và kích thước bội số của 0x1000 |
| Nạp | `write_flash(esp, [(addr, file)], ...)` | Có nén, có kiểm tra MD5 sau khi ghi |
| Kiểm tra | `verify_flash(esp, ...)` | Tùy chọn, đọc lại so sánh |
| Khởi động lại | `reset_chip(esp, 'hard-reset')` | Chip chạy firmware mới |

Có hai điểm cần lưu ý khi dùng API. Thứ nhất, hàm đọc thông tin chỉ in ra log, nên công cụ cần một logger riêng (kế thừa `TemplateLogger`, cài bằng `log.set_logger`) để bắt chữ và thanh tiến trình, hoặc gọi thẳng các hàm của đối tượng `ESPLoader` như `get_chip_description()`, `get_chip_features()`, `read_mac()`. Các hàm của `ESPLoader` không thuộc API công khai nên cần khóa cứng phiên bản esptool. Thứ hai, logger là biến toàn cục của cả tiến trình, nên nhiều luồng trong cùng một tiến trình sẽ bị trộn log. Đây là lý do thiết kế chọn mỗi cổng một tiến trình con.

### Flash mà không mất NVS

[Tài liệu esptool](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/basic-commands.html) ghi rõ `write-flash` chỉ xóa các sector 4 KB mà nó ghi vào, còn `--erase-all` mới xóa toàn bộ. Vì vậy giữ NVS là làm được, với điều kiện không ghi vào vùng NVS.

Vấn đề nằm ở file full-size trong gói firmware: file đó phủ cả vùng NVS bằng 0xFF, nên ghi nguyên file sẽ xóa NVS. Cách xử lý trong công cụ:

1. Đọc bảng phân vùng trong file (offset 0x8000, mỗi mục 32 byte, magic 0x50AA).
2. Đánh dấu các phân vùng cần giữ: mặc định là `nvs` và `nvs_keys`; tùy chọn thêm `spiffs`/`littlefs`/`fat` và `coredump`.
3. Cắt file thành các đoạn nằm ngoài vùng cần giữ và chỉ ghi các đoạn đó, đồng thời bỏ qua phần đuôi toàn 0xFF.
4. Vẫn ghi `otadata` (từ `boot_app0.bin`). Nếu không, chip từng cập nhật OTA sang `app1` sẽ tiếp tục chạy firmware cũ.

Chế độ Flash giữ NVS luôn giữ `nvs` và `nvs_keys`. Phân vùng hệ tệp tin (`spiffs`, `littlefs`, `fat`) chọn theo từng gói (quyết định 19/12/2026): mặc định **ghi lại** ảnh LittleFS từ `data\` để mạch có giao diện web mới (dữ liệu firmware lưu trong đó sẽ mất); bật “giữ hệ tệp” (`--keep-fs`) khi gói chỉ đổi firmware. Vùng giữ được ghi trong `preserveOnUpdate` của `manifest.json` và chỉnh được trong Cài đặt. Điều kiện đi kèm: bảng phân vùng trên chip phải trùng bảng trong gói mới, nếu khác (ví dụ đổi kích thước spiffs) thì vùng cũ sẽ không còn đúng vị trí nên công cụ từ chối chế độ này và yêu cầu Erase và Flash.

Công cụ cũng nhận được bộ file rời của Arduino (bootloader, partitions, boot_app0, app) cùng địa chỉ, theo dạng `flash_args`. Chế độ giữ NVS chỉ an toàn khi bảng phân vùng trên chip giống bảng trong file mới; công cụ nên đọc 3 KB tại 0x8000 trên chip để so trước khi ghi và từ chối nếu khác.

### Nhận diện cổng COM có thể là ESP32

Thư viện `pyserial` (`serial.tools.list_ports.comports()`) trả về VID, PID, số serial, mô tả và vị trí USB của từng cổng. Bước lọc đầu tiên dùng bảng VID/PID; bước thứ hai (tùy chọn) là kết nối thử bằng esptool để chắc chắn đó là ESP.

| Chip USB trên board | VID:PID | Hay gặp ở |
|---|---|---|
| Silicon Labs CP2102/CP2104 | 10C4:EA60 | DevKitC, NodeMCU-32S |
| WCH CH340 | 1A86:7523 | Board giá rẻ |
| WCH CH9102 / CH343 | 1A86:55D4 / 1A86:55D3 | DevKitC đời mới |
| FTDI FT232R / FT2232 / FT231X | 0403:6001 / 6010 / 6015 | ESP-Prog, ESP-WROVER-KIT |
| Espressif USB-Serial/JTAG gốc | 303A:1001 | ESP32-S3, C3, C5, C6, H2, P4 |
| Espressif USB-OTG (ROM của S2) | 303A:0002 | ESP32-S2 |

Bảng VID/PID tổng hợp từ [ESPHome USB UART](https://new.esphome.io/components/usb_uart) và [Espressif ESP-IoT-Solution](https://docs.espressif.com/projects/esp-iot-solution/en/latest/usb/usb_overview/usb_device_const_COM.html); mã của CH9102, CH343 và FTDI là mã mặc định của hãng, nên để trong file cấu hình cho người dùng sửa.

Với chip dùng USB gốc 303A:1001, Windows lấy MAC làm số serial nên mỗi chip mới nhận một số COM mới. Espressif hướng dẫn thêm khóa `IgnoreHWSerNum` trong `HKLM\SYSTEM\CurrentControlSet\Control\usbflags\303A1001xxxx` để số COM cố định theo cổng hub ([nguồn](https://docs.espressif.com/projects/esp-iot-solution/en/latest/usb/usb_overview/usb_device_const_COM.html)). Công cụ nên nhận diện vị trí cắm theo đường dẫn vị trí USB (location) thay vì số COM, để gán “Trạm 1, Trạm 2...” cố định theo cổng hub.

### Công cụ có sẵn để tham khảo

[Flash Download Tool](https://docs.espressif.com/projects/esp-test-tools/en/latest/esp32/production_stage/tools/flash_download_tool.html) của Espressif (bản 3.9.11) có chế độ Factory nạp tối đa 20 board song song, có khóa cấu hình và tính CRC32. Công cụ đó chỉ chạy UART, không xuất được danh sách MAC và thông tin chip ra CSV, và không có chế độ giữ NVS theo bảng phân vùng. Đó là phần công cụ mới cần bù vào.

## So sánh công nghệ

Python + esptool + PySide6 thắng vì dùng thẳng thư viện chính thức của Espressif: chip mới (S31, P4...) được hỗ trợ ngay khi nâng esptool, không phải phân tích chữ in ra màn hình.

| Phương án | Ưu điểm | Nhược điểm | Đánh giá |
|---|---|---|---|
| **Python + esptool (thư viện) + PySide6** | Gọi API esptool trực tiếp; logger riêng cho tiến trình và log; Qt có bảng, màu trạng thái, giao diện Windows đẹp; dễ nâng esptool | File .exe khoảng 60 đến 90 MB; PySide6 giấy phép LGPL | **Đề xuất** |
| Python + esptool + Tkinter | Nhẹ, có sẵn trong Python | Bảng nhiều dòng cập nhật liên tục kém mượt, giao diện cũ | Dùng được cho bản thử |
| C# .NET 8 WPF/WinForms gọi `esptool.exe` | Giao diện Windows gốc, file nhỏ, quen với dev C# | Phải phân tích chữ esptool in ra, dễ vỡ khi esptool đổi định dạng; vẫn phải kèm `esptool.exe` | Hợp nếu nhóm chỉ biết C# |
| C# tự viết giao thức nạp ROM | Không phụ thuộc Python | Phải tự viết stub, nén, từng loại chip; khối lượng rất lớn | Không nên |
| Web (esptool-js + Web Serial) | Không cần cài | Trình duyệt hạn chế nhiều cổng song song, khó ghi file tự động | Không hợp dây chuyền |

Về giấy phép: esptool là GPL-2.0. Công cụ chỉ dùng nội bộ nhưng sẽ chia sẻ miễn phí trên GitHub, nên cách đơn giản và đúng giấy phép là công bố mã nguồn công cụ cùng giấy phép GPL-2.0-or-later (hoặc GPL-3.0). Khi đó có thể đính kèm file exe đã đóng gói esptool trong phần Releases, kèm liên kết tới mã nguồn. PySide6 (LGPL), pyserial (BSD), openpyxl (MIT) và PyInstaller tương thích với cách này. Nếu đính kèm `mklittlefs.exe`, cần kiểm tra giấy phép và ghi rõ nguồn; cách tránh rắc rối là chỉ dùng bản có sẵn trong Arduino15 của người dùng.

Thư viện đi kèm: `esptool` 5.7 (khóa cứng phiên bản), `pyserial` (quét cổng), `PySide6` (giao diện), `openpyxl` (Excel), `PyInstaller` (đóng gói exe).

Phần đóng gói cũng viết bằng Python trong cùng ứng dụng, thay vì PowerShell như thiết kế riêng trước đó: một ứng dụng giao diện cần chung một ngôn ngữ, và esptool có sẵn hàm `merge_bin`, `image_info` gọi trực tiếp được. `mklittlefs.exe` vẫn lấy từ Arduino15 (hoặc đi kèm trong thư mục ứng dụng). Các hàm đọc header, bảng phân vùng và `flash_args` sẽ chuyển từ `make_flash_release.ps1` sang Python; script PowerShell không bị sửa.

## Kiến trúc và luồng xử lý

```mermaid
flowchart LR
  subgraph Main["Tiến trình chính (giao diện PySide6)"]
    scan["Quét cổng COM<br/>pyserial, lọc VID/PID, theo dõi cắm rút"] --> st["Bảng trạm<br/>trạm gán theo vị trí cổng USB"]
    st --> disp["Bộ điều phối (tab Nạp)<br/>hàng đợi, chọn gói theo chip, hết giờ"]
    disp --> wr["Ghi kết quả<br/>CSV ghi ngay sau mỗi chip, xuất Excel"]
    pk["Đóng gói firmware (tab Đóng gói)<br/>kiểm tra, ghép full.bin, parts, manifest"] --> disp
  end
  in["Thư mục Export Compiled Binary<br/>build/esp32.esp32.&lt;board&gt;/ và data/"] --> pk
  disp <-- JSON --> w1["Worker COM3<br/>esptool 5.7 + logger JSON"]
  disp --> w2["Worker COM7"]
  disp --> wn["Worker COMn<br/>hủy được riêng"]
  w1 --> c1[ESP32]
  w2 --> c2[ESP32-S3]
  wn --> c3[ESP32]
  wr --> out["logs/*.csv, *.xlsx<br/>1 dòng mỗi chip"]
```

*Hình: kiến trúc · 1 tiến trình giao diện, N worker*

Giao diện không tự nói chuyện với chip. Bộ điều phối bật một worker (cùng file exe, chạy với tham số `--worker`) cho mỗi cổng, gửi lệnh và nhận lại từng dòng sự kiện JSON (giai đoạn, phần trăm, thông tin chip, kết quả). Worker treo quá thời gian quy định sẽ bị dừng và báo lỗi riêng trạm đó.

### Các bước của một worker

| Bước | Chỉ đọc | Chỉ Erase | Erase và Flash | Flash giữ NVS |
|---|---|---|---|---|
| 1. Kết nối, reset vào chế độ nạp, chạy stub | có | có | có | có |
| 2. Đọc chip, MAC, flash, bảo mật | có | có | có | có |
| 3. Kiểm tra dung lượng flash đủ cho firmware |  |  | có | có |
| 4. Đọc và so bảng phân vùng trên chip |  |  |  | có |
| 5. Xóa toàn bộ flash |  | có | có |  |
| 6. Ghi firmware (kiểm tra MD5) |  |  | toàn bộ file | trừ vùng NVS |
| 7. Reset cứng để chạy firmware | tùy chọn | có | có | có |
| 8. Gửi kết quả về để ghi CSV | có | có | có | có |

### Chạy song song

- Thiết kế cho 20 board cùng lúc; số này là cài đặt, không ghi cứng trong code nên mở rộng về sau chỉ cần đổi cấu hình. Cổng dư chờ trong hàng đợi; bảng trạm cuộn được.
- Baud mặc định 921600, tự thử lại ở 460800 rồi 115200 khi lỗi; số lần thử lại cấu hình được.
- Chế độ “Tự chạy khi cắm”: board mới xuất hiện ở một trạm là tự xử lý, phù hợp dây chuyền thay board liên tục.
- Hồ sơ firmware lưu dạng JSON (file, địa chỉ, chế độ, baud, vùng giữ, MD5 để kiểm tra file không bị thay) và có thể khóa bằng mật khẩu để công nhân không sửa nhầm.

## Mockup giao diện

Ứng dụng có hai tab trên cùng một cửa sổ. Tab Đóng gói hiện mọi bản build của sketch, kết quả kiểm tra từng bản, và cảnh báo khi cấu hình lệch như bản S3 hiện tại (chỉ chặn khi bảng phân vùng hỏng thật sự).

> *Hình: mockup tab Đóng gói firmware · dựa trên bản build ATC_HASS_FW hiện có* (xem bản vẽ trong [tài liệu thiết kế trực tuyến](https://claude.ai/artifact/BqiWE573ixKKU9ZZyaYB4o))

Tab Nạp hàng loạt dùng gói vừa tạo. Khi gói có nhiều dòng chip, mỗi trạm tự nhận phần firmware đúng với chip đọc được; chip không có trong gói bị báo lỗi thay vì nạp nhầm.

> *Hình: mockup cửa sổ chính · số liệu minh họa* (xem bản vẽ trong [tài liệu thiết kế trực tuyến](https://claude.ai/artifact/BqiWE573ixKKU9ZZyaYB4o))

Một cửa sổ duy nhất, mỗi board là một dòng. Bấm vào dòng nào thì khung nhật ký hiện log esptool của trạm đó; dòng lỗi tô đỏ và có gợi ý cách xử lý bằng tiếng Việt.

- **Thanh công cụ:** chọn gói firmware (hoặc kéo thả thư mục build), Quét cổng, Bắt đầu (chạy các dòng được tích), Dừng, Xuất Excel.
- **Chế độ:** 4 nút chọn một; Chỉ Erase và Erase + Flash hỏi xác nhận trước khi chạy vì xóa mất NVS.
- **Bảng:** cột Trạm, Cổng, Chip, MAC, Flash, Tiến trình, Kết quả; chuột phải để chạy lại riêng một trạm, sao chép MAC, mở log, đọc full flash ra file.
- **Thanh trạng thái:** số cổng, số đang chạy, đếm OK/Lỗi trong ca và đường dẫn file CSV đang ghi.
- **Cài đặt (hộp thoại riêng):** baud, số cổng song song, số lần thử lại, danh sách VID/PID, phân vùng cần giữ, mật khẩu khóa cấu hình.

## Xuất CSV/Excel

Mỗi chip xử lý xong được ghi ngay một dòng vào file CSV của phiên làm việc (`logs/2026-12-18_ca1.csv`), mã UTF-8 có BOM để Excel hiển thị đúng tiếng Việt. Nút “Xuất Excel” tạo file .xlsx từ bảng đang hiển thị, có dòng tiêu đề cố định, bộ lọc và tô màu cột Kết quả.

| Cột | Ví dụ | Nguồn |
|---|---|---|
| Thời gian | 2026-12-18 14:02:11 | Máy tính |
| Trạm / Cổng | Trạm 3 / COM7 | Location USB, pyserial |
| Chip | ESP32-D0WD-V3 (revision v3.1) | `get_chip_description()` |
| Tính năng | Wi-Fi, BT, Dual Core, 240MHz | `get_chip_features()` |
| Thạch anh | 40 MHz | `get_crystal_freq()` |
| MAC | 24:0A:C4:12:34:56 | `read_mac()` |
| Flash | Nhà SX 0x20, mã 0x4016, 4 MB | `flash_id()` |
| Bảo mật | Flash encryption: tắt; Secure boot: tắt | `get_security_info()` |
| Chế độ | Flash giữ NVS | Công cụ |
| Firmware | app_v1.2.3_full.bin, MD5 | Công cụ |
| Kết quả | OK / LỖI | Công cụ |
| Thời gian xử lý | 18,4 s | Công cụ |
| Chi tiết lỗi | Failed to connect: No serial data received | Log esptool |

Một dòng CSV mẫu:

```csv
thoi_gian,tram,cong,chip,tinh_nang,thach_anh,mac,flash,che_do,firmware,md5,ket_qua,thoi_gian_s,loi
2026-12-18 14:02:11,3,COM7,ESP32-D0WD-V3 (v3.1),"Wi-Fi, BT, Dual Core, 240MHz",40MHz,24:0A:C4:12:34:56,0x20/0x4016/4MB,giu_nvs,app_v1.2.3_full.bin,9f2c...,OK,18.4,
```

Có thêm tùy chọn “Bỏ qua chip đã có trong file” theo MAC, để công nhân cắm nhầm board đã nạp thì công cụ báo thay vì nạp lại. Giá trị trong ví dụ là minh họa.

## Kế hoạch triển khai và rủi ro

Tổng cộng khoảng 24 ngày làm việc cho một người, chia 7 giai đoạn; mỗi giai đoạn kết thúc bằng một bản chạy được trên build ATC_HASS_FW thật. Số ngày là ước tính.

1. **Lõi phân tích build (2 ngày).** Module Python đọc thư mục Export Compiled Binary: header bootloader, chip_id, `flash_args`, `build.options.json`, bảng phân vùng kèm MD5; tìm `mklittlefs.exe` trong Arduino15. Tiêu chí xong: in đúng thông tin cho bản `esp32da` và `esp32s3`, và báo lỗi 8 MB/4 MB của bản S3.
2. **Tạo gói firmware (3 ngày).** LittleFS từ `data\`, gọi `merge_bin`, kiểm tra đầu ra, xuất full.bin + `parts\` + `manifest.json`; chức năng So với bản dump. Tiêu chí xong: full.bin của bản `esp32da` khớp byte với `merged.bin` của Arduino ở mọi vùng trừ LittleFS.
3. **Worker nạp (3 ngày).** Worker dòng lệnh dùng API esptool: kết nối, đọc thông tin, erase, flash, đọc full flash, reset; in sự kiện JSON. Tiêu chí xong: nạp đúng 1 board ESP32 và 1 board ESP32-S3 từ gói firmware.
4. **Giữ NVS (2 ngày).** Ghi từng phần theo `manifest.json`, so bảng phân vùng trên chip, ghi otadata. Tiêu chí xong: dữ liệu Preferences ghi trước khi nạp vẫn còn sau khi nạp.
5. **Giao diện 2 tab và quét cổng (5 ngày).** Tab Đóng gói (chọn sketch, danh sách bản build, kết quả kiểm tra, nút Tạo gói); tab Nạp (quét VID/PID, tự cập nhật khi cắm rút, gán trạm theo location USB, tự chọn gói theo chip).
6. **Chạy song song, CSV/Excel (5 ngày).** Hàng đợi, giới hạn số cổng, hết giờ và thử lại, tự chạy khi cắm board; ghi CSV từng dòng, xuất xlsx, khóa cấu hình bằng mật khẩu. Tiêu chí xong: 20 board nạp cùng lúc (2 hub 10 cổng có nguồn) 50 vòng liên tiếp không treo, đo thời gian mỗi vòng.
7. **Đóng gói và thử trên dây chuyền (4 ngày).** PyInstaller ra thư mục exe, hướng dẫn cài driver CP210x/CH34x, thử với hub thật và các loại board thật.

| Rủi ro | Ảnh hưởng | Cách xử lý |
|---|---|---|
| Hub USB thiếu nguồn khi nạp nhiều board | Mất kết nối giữa chừng | Hub có nguồn riêng; với 20 board nên chia nhiều hub, mỗi hub cấp đủ dòng cho số cổng của nó; có thể hạ số cổng song song trong cài đặt |
| CH340 không ổn định ở 921600 baud | Lỗi giữa lúc ghi | Baud chọn theo loại chip USB, thử lại ở 460800 |
| Board không tự vào chế độ nạp (thiếu mạch DTR/RTS) | Không kết nối được | Thông báo rõ “giữ BOOT rồi bấm RST” trên ô trạm đó |
| USB gốc (S3, C3) đổi số COM sau reset | Mất dấu cổng | Theo dõi theo location USB; hướng dẫn `IgnoreHWSerNum` |
| Bảng phân vùng mới khác bảng trên chip | Giữ NVS sai vị trí, hỏng dữ liệu | So bảng trước khi ghi, từ chối chế độ giữ NVS nếu khác |
| Chip đã bật Flash Encryption / Secure Boot | esptool chặn erase và ghi | Đọc `get_security_info` trước, đánh dấu và bỏ qua chip đó |
| esptool đổi API nội bộ khi nâng cấp | Worker lỗi | Khóa cứng 5.7.x; có bộ test trên board thật trước khi nâng |

Các câu hỏi thiết kế đã được trả lời (19/12/2026):

- [x] Dòng chip ưu tiên hỗ trợ: ESP32, ESP32-S3, ESP32-C3 (các dự án ATC). Còn mở: loại chip USB-UART trên mạch (kiểm tra Hardware ID trong Device Manager).
- [x] Số board nạp cùng lúc: 20 trước mắt, có thể mở rộng (đã đưa vào thiết kế).
- [x] Chế độ ghi không xóa giữ cả NVS và SPIFFS/LittleFS (đã đưa vào thiết kế).
- [x] Dùng nội bộ, chia sẻ miễn phí qua GitHub: công bố mã nguồn theo GPL (đã đưa vào thiết kế).
- [x] Đặt code vào repo GitHub để chia sẻ miễn phí: repo này.

Câu hỏi từ phần đóng gói, cũng đã trả lời:

- [x] Bản S3 theo sản phẩm ATC là N16R8 (flash 16 MB, PSRAM 8 MB); ứng dụng khác có thể khác nên lấy thông số theo bản build (đã đưa vào thiết kế).
- [x] NVS nạp sẵn là tùy chọn bật/tắt theo từng ứng dụng (đã đưa vào thiết kế): mặc định tắt, khi bật thì chọn file CSV lúc tạo gói, được ghi vào manifest và chỉ nạp ở chế độ Erase và Flash (chế độ giữ NVS không ghi đè).
- [x] otadata mặc định dùng `boot_app0.bin`, giống Arduino (đã đưa vào thiết kế).

## Nguồn

- [esptool trên PyPI](https://pypi.org/p/esptool): phiên bản 5.7.0, giấy phép, yêu cầu Python
- [esptool: Embedding into Custom Scripts](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/scripting.html)
- [esptool: Basic Commands](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/basic-commands.html)
- [esptool v5 (blog Espressif)](https://developer.espressif.com/blog/2025/04/esptool-v5/)
- [Flash Download Tool User Guide](https://docs.espressif.com/projects/esp-test-tools/en/latest/esp32/production_stage/tools/flash_download_tool.html)
- [Giữ số COM cố định trên Windows (ESP-IoT-Solution)](https://docs.espressif.com/projects/esp-iot-solution/en/latest/usb/usb_overview/usb_device_const_COM.html)
- [ESPHome USB UART: bảng VID/PID](https://new.esphome.io/components/usb_uart)
