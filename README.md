# Pin Report

Ứng dụng nhỏ cho **Windows** hiển thị **% pin của các thiết bị không dây** (tai nghe, chuột, bàn phím, tay cầm…) trên một thanh nổi luôn nằm trên cùng màn hình, kèm icon ở khay hệ thống.

## Tính năng

- Đọc % pin thiết bị **Bluetooth** trực tiếp từ Windows.
- Đọc pin trực tiếp qua đầu thu **2.4GHz** (không cần phần mềm hãng):
  - Chuột **ATK A9 Plus**
  - Tay cầm **Mojhon Storm**
- Thanh pin nổi hiện icon loại thiết bị + % pin:
  - Số **đỏ**: pin dưới 15%
  - Tia sét **xanh dương**: đang sạc (đoán từ việc % pin tăng)
  - Dấu tích **xanh lá**: đã đầy 100%
  - Chữ **mờ**: thiết bị đang ngủ / mất kết nối
- Kéo mép để đổi kích thước, lăn chuột để phóng to/thu nhỏ, kéo giữa để di chuyển.
- Menu chuột phải kiểu Windows 11: kích thước, vị trí, số trên icon khay, làm mới, **khởi động cùng Windows**, thoát.
- Giữ chuột trên một thiết bị ~0,7 giây để xem tên thiết bị.

## Yêu cầu

- Windows 10 / 11
- Python 3.10 trở lên (đã có sẵn `tkinter`)

## Cài đặt

```bash
git clone https://github.com/NguyenThanhPhuoc07/Battery_report.git
cd Battery_report
pip install -r requirements.txt
```

## Cách chạy

```bash
python battery_tray.py
```

Hoặc chạy không hiện cửa sổ console:

```bash
pythonw battery_tray.py
```

## Đóng gói thành file .exe

Chạy file `build_pin_report.bat` (nhấp đúp hoặc chạy trong cmd). Script sẽ:

1. Tắt `PinReport.exe` đang chạy (nếu có).
2. Cài/cập nhật **PyInstaller**.
3. Đóng gói ra `dist\PinReport\PinReport.exe` và mở luôn.

> Script dùng lệnh `python` trong PATH. Nếu máy bạn dùng Python ở chỗ khác, sửa dòng `set PY=...` trong file `.bat`.

## Tùy chỉnh

Các thông số nằm ở đầu file `battery_tray.py`, mục `CẤU HÌNH`:

| Biến | Ý nghĩa |
|---|---|
| `REFRESH_SECONDS` | Chu kỳ quét đầy đủ thiết bị Bluetooth |
| `HID_REFRESH_SECONDS` | Chu kỳ hỏi pin chuột / tay cầm 2.4GHz |
| `LOW_BATTERY` | Ngưỡng báo pin yếu (%) |
| `SHOW_DISCONNECTED` | Có hiện thiết bị đã ngắt kết nối hay không |
| `ATK_DEVICES`, `GAMEPAD_DEVICES` | Danh sách đầu thu 2.4GHz (tên, VID, PID) |
| `DEVICE_KEYWORDS` | Từ khóa trong tên thiết bị → loại icon |

Cài đặt người dùng (vị trí, kích thước thanh…) được lưu tại `%APPDATA%\battery_tray_config.json`.

## Cấu trúc thư mục

```
battery_report/
├── battery_tray.py         # Mã nguồn chính của ứng dụng
├── build_pin_report.bat    # Script đóng gói ra PinReport.exe bằng PyInstaller
├── PinReport.spec          # Cấu hình PyInstaller
├── version_info.txt        # Thông tin phiên bản nhúng vào file .exe
├── requirements.txt        # Thư viện Python cần cài
├── LICENSE                 # Giấy phép MIT
└── README.md
```

Thư mục `build/` và `dist/` được tạo ra khi đóng gói và không được đưa lên Git.

## Giấy phép

Phát hành theo giấy phép [MIT](LICENSE) © 2026 NguyenThanhPhuoc.
