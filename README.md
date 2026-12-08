# AIOT — Hệ thống nhận diện và theo dõi khách

Hệ thống theo dõi khuôn mặt sử dụng camera ESP32-S3-CAM. Ứng dụng kết hợp nhận diện khuôn mặt chạy trên trình duyệt với face-api.js, lưu lịch sử bằng SQLite và hỗ trợ gửi cảnh báo qua Telegram.

## Tính năng

- Nhận diện khuôn mặt thời gian thực bằng `TinyFaceDetector` và `faceRecognitionNet`.
- Phân biệt người quen và người lạ; theo dõi nhiều đối tượng trong vùng giám sát.
- Hai chế độ theo dõi:
  - Theo dõi khuôn mặt cơ bản.
  - ByteTrack kết hợp Kalman filter và phân loại mức cảnh báo.
- Tùy chỉnh vùng giám sát và ngưỡng nhận diện.
- Gửi thông báo Telegram khi phát hiện người lạ.
- Chụp ảnh bằng chứng và lưu lịch sử giám sát vào SQLite.
- Ghi nhận độ trễ Telegram, sự cố hệ thống và thống kê phiên.
- Xuất nhật ký Telegram ra CSV.

## Cấu trúc dự án

```text
.
├── guest_cam_server.ino                 # Firmware ESP32-S3-CAM
├── guest_tracking_demo.html             # Giao diện theo dõi cơ bản
├── guest_tracking_bytetrack_demo.html   # Giao diện theo dõi bằng ByteTrack
├── server.py                            # Máy chủ HTTP trung gian và lưu dữ liệu
├── schema.sql                            # Lược đồ cơ sở dữ liệu SQLite
└── Debug/                                # Bản sao phục vụ debug
```

Khi chạy máy chủ, thư mục dữ liệu được tạo tự động:

```text
data/
├── guest_tracking.db                    # Cơ sở dữ liệu SQLite
└── snapshots/                            # Ảnh bằng chứng JPEG
```

## Thành phần chính

### ESP32-S3-CAM

Firmware dành cho board **ESP32-S3-CAM N16R8 + OV2640**. Thiết bị kết nối Wi-Fi và cung cấp các endpoint:

| Endpoint | Mô tả |
| --- | --- |
| `http://<IP_ESP32>/capture` | Chụp và trả về một ảnh JPEG; có CORS để trang web đọc ảnh. |
| `http://<IP_ESP32>:81/stream` | Phát luồng MJPEG để xem trực tiếp trên trình duyệt. |

Cấu hình camera mặc định sử dụng QVGA (`320 × 240`) và PSRAM để lưu frame buffer.

### Giao diện web

Các trang HTML chạy trên trình duyệt và tải mô hình face-api.js từ jsDelivr. Giao diện lấy ảnh từ endpoint `/capture`, phát hiện khuôn mặt, tạo face descriptor 128 chiều, quản lý danh sách người quen trong `localStorage` và gửi sự kiện giám sát đến máy chủ Python.

### Máy chủ Python

`server.py` cung cấp giao diện demo tại `http://127.0.0.1:8000` và các API nội bộ:

| API | Mục đích |
| --- | --- |
| `POST /api/events` | Ghi sự kiện giám sát vào SQLite. |
| `POST /api/sync` | Đồng bộ danh sách người quen với cơ sở dữ liệu. |

Máy chủ mặc định chỉ bind vào `127.0.0.1` và chỉ chấp nhận yêu cầu cục bộ từ `127.0.0.1` hoặc `localhost`.

## Yêu cầu

- Python 3.9 trở lên (không cần cài thêm thư viện Python bên ngoài).
- Arduino IDE hoặc Arduino CLI cùng board package ESP32.
- ESP32-S3-CAM N16R8 và camera OV2640.
- Trình duyệt Chrome hoặc Edge hiện đại.
- Kết nối mạng LAN giữa máy tính chạy máy chủ và ESP32.
- Telegram Bot Token và Chat ID nếu muốn bật cảnh báo Telegram.

## Cài đặt firmware ESP32

1. Mở `guest_cam_server.ino` bằng Arduino IDE.
2. Cài đặt board package **ESP32**.
3. Chọn board **ESP32S3 Dev Module**.
4. Cấu hình board phù hợp với phần cứng:
   - Flash Size: `16MB`
   - PSRAM: `OPI PSRAM`
   - Partition Scheme: chọn cấu hình phù hợp với ứng dụng.
5. Điền thông tin Wi-Fi trong firmware:

   ```cpp
   const char* WIFI_SSID = "TEN_WIFI";
   const char* WIFI_PASS = "MAT_KHAU";
   ```

6. Nạp firmware lên board.
7. Mở Serial Monitor ở tốc độ `115200` để xem địa chỉ IP được cấp cho ESP32.
8. Kiểm tra camera bằng cách mở một trong các địa chỉ sau trên trình duyệt:

   ```text
   http://<IP_ESP32>/capture
   http://<IP_ESP32>:81/stream
   ```

## Chạy máy chủ

Đảm bảo `server.py`, `schema.sql` và file HTML demo nằm cùng thư mục. Chạy:

```bash
python server.py
```

Sau đó mở trang web:

```text
http://127.0.0.1:8000
```

Có thể thay đổi cổng hoặc thư mục lưu dữ liệu:

```bash
python server.py --port 8000 --data ./data
```

| Tùy chọn | Mặc định | Mô tả |
| --- | --- | --- |
| `--port` | `8000` | Cổng máy chủ HTTP. |
| `--data` | `./data` | Thư mục lưu database và ảnh chụp. |

Dừng máy chủ bằng `Ctrl+C`.

## Sử dụng

1. Khởi động ESP32-S3-CAM và xác nhận thiết bị đã kết nối Wi-Fi.
2. Chạy `python server.py` rồi mở `http://127.0.0.1:8000`.
3. Nhập địa chỉ IP của ESP32.
4. Thêm người quen bằng cách nhập tên và tải ảnh khuôn mặt.
5. Điều chỉnh vùng giám sát và ngưỡng nhận diện nếu cần.
6. Chọn chế độ theo dõi, sau đó nhấn **Bắt đầu**.
7. Nhấn **Dừng** khi kết thúc phiên giám sát.

Các trang demo hỗ trợ hai chế độ:

- `guest_tracking_demo.html`: theo dõi khuôn mặt cơ bản.
- `guest_tracking_bytetrack_demo.html`: ByteTrack kết hợp Kalman filter.

## Thiết lập Telegram

Trong giao diện web, nhập **Bot Token** và **Chat ID**, sau đó bật tùy chọn gửi cảnh báo. Khi được bật, hệ thống có thể gửi thông báo định kỳ về các lượt xuất hiện của người lạ; khoảng thời gian mặc định giữa các lần gửi là 10 giây.

## Cơ sở dữ liệu và dữ liệu được lưu

`schema.sql` định nghĩa các bảng lưu camera, phiên giám sát, cấu hình, người quen, face descriptor, lượt xuất hiện, lần nhận diện, ảnh bằng chứng, thông báo Telegram và sự cố hệ thống. Schema cũng cung cấp các view phục vụ báo cáo lịch sử, tổng hợp ngày, độ trễ Telegram, độ chính xác nhận diện và uptime.

- Database: `data/guest_tracking.db`
- Ảnh bằng chứng: `data/snapshots/`
- Các cột có hậu tố `_ms` lưu Unix timestamp theo mili giây.

## Bảo mật và quyền riêng tư

- Không đưa mật khẩu Wi-Fi hoặc Telegram Bot Token thật vào mã nguồn công khai.
- Chỉ sử dụng máy chủ trên máy tin cậy; máy chủ hiện chỉ bind vào loopback và không được thiết kế để công khai trực tiếp ra Internet.
- Telegram Bot Token được lưu trong `localStorage` của trình duyệt. Tránh dùng chung hồ sơ trình duyệt và xóa dữ liệu lưu trữ khi không còn cần thiết.
- Ảnh bằng chứng và dữ liệu nhận diện được lưu cục bộ; hãy bảo vệ thư mục dữ liệu và chỉ lưu dữ liệu cần thiết.
