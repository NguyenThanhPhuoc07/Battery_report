"""
Battery Tray v3 - hiển thị % pin thiết bị không dây trên Windows theo kiểu "BatteryHub".

Thanh pin nổi (always-on-top) hiện "icon loại thiết bị + % pin":
  - Số màu ĐỎ            : pin dưới 15%
  - Tia sét XANH DƯƠNG   : đang sạc (tool ĐOÁN từ việc % pin tăng lên, Windows không báo trực tiếp)
  - Dấu tích XANH LÁ     : đã đầy 100%
  - Chữ MỜ               : thiết bị đang ngủ / không kết nối (hiện số đo cuối cùng)

Điều khiển:
  - Kéo MÉP / GÓC thanh  : đổi kích thước như cửa sổ Windows (nội dung co giãn theo)
  - Lăn chuột trên thanh : phóng to / thu nhỏ
  - Kéo ở giữa thanh     : đổi vị trí
  - Chuột phải (thanh pin hoặc icon khay): menu kiểu Windows 11 (kích thước, vị trí,
                           số trên icon khay, làm mới, khởi động cùng Windows, thoát)
  - Giữ chuột yên trên một thiết bị ~0,7 giây: hiện tên thiết bị đó

Chuột ATK A9 Plus (đầu thu 2.4GHz) được đọc trực tiếp bằng giao thức của ATK HUB,
không cần mở ATK HUB. Tay cầm Mojhon Storm (đầu thu 2.4GHz) cũng được đọc trực tiếp.

Cài thư viện:  pip install pystray pillow     (tkinter đã có sẵn khi cài Python)
Chạy:          python battery_tray.py   (hoặc pythonw battery_tray.py để không hiện cửa sổ đen)
"""

import ctypes
import ctypes.wintypes as wt
import gc
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid

from PIL import Image, ImageDraw, ImageFont
import pystray
from pystray import Menu, MenuItem as Item

try:
    import tkinter as tk
    import tkinter.font as tkfont
    from PIL import ImageTk
except Exception:  # không có tkinter -> chỉ chạy icon khay
    tk = None
    tkfont = None
    ImageTk = None

# ====== CẤU HÌNH (có thể sửa) ======
REFRESH_SECONDS = 60        # quét đầy đủ thiết bị Bluetooth định kỳ (ngoài ra còn quét ngay khi có thay đổi)
HID_REFRESH_SECONDS = 10    # hỏi pin chuột / tay cầm 2.4GHz bấy nhiêu giây một lần
FAST_CHECK_SECONDS = 2      # kiểm tra thiết bị cắm/rút/kết nối Bluetooth bấy nhiêu giây một lần
RESCAN_AFTER_CHANGE = (6, 15, 30)   # sau khi có thiết bị mới kết nối: quét lại thêm ở các mốc giây này
                                    # (Windows thường mất vài giây mới có số pin của thiết bị vừa kết nối)
LOW_BATTERY = 15            # dưới mức này: số đỏ + báo "pin yếu"
SHOW_DISCONNECTED = False   # False: ẩn thiết bị đã ngắt kết nối. True: vẫn hiện (chữ mờ, số đo cuối cùng)
CHARGING_HOLD_SECONDS = 10 * 60   # sau khi thấy pin tăng, giữ tia sét tối đa bấy nhiêu giây nếu số không đổi
ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.4, 4.0, 0.1   # giới hạn và mỗi nấc phóng to/thu nhỏ

# Chuột ATK đọc qua đầu thu 2.4GHz: (tên hiển thị, VID, PID của đầu thu)
ATK_DEVICES = [("ATK A9 Plus", 0x373B, 0x10C9)]
ATK_HOLD_SECONDS = 15 * 60   # chuột ngủ không trả lời: giữ số cũ tối đa bấy nhiêu giây

# Tay cầm qua đầu thu 2.4GHz: (tên hiển thị, VID, PID của đầu thu)
GAMEPAD_DEVICES = [("Mojhon Storm", 0xE2B7, 0x122C)]
GAMEPAD_HOLD_SECONDS = 15 * 60   # tay cầm ngủ không trả lời: giữ số cũ tối đa bấy nhiêu giây

# Từ khóa trong tên thiết bị -> loại thiết bị (quyết định icon). Viết thường hết.
DEVICE_KEYWORDS = {
    "gamepad":   ["controller", "gamepad", "xbox", "dualsense", "dualshock", "joy-con",
                  "storm", "mojhon", "tay cầm"],
    "mouse":     ["mouse", "chuột", "atk", "a9"],
    "keyboard":  ["keyboard", "bàn phím", "aula", "f75"],
    "headphone": ["hoco", "havit", "tw906", "wh-", "sony", "buds", "pods",
                  "headphone", "headset", "earphone", "tai nghe"],
}
TYPE_ORDER = ["headphone", "mouse", "keyboard", "gamepad", "generic"]
# ===================================

BG_COLOR = (27, 29, 38)
STATE_COLORS = {
    "normal":   (238, 240, 246),
    "low":      (239, 83, 80),
    "charging": (96, 155, 255),
    "full":     (52, 211, 153),
    "asleep":   (112, 117, 133),
}
MUTED_COLOR = (140, 145, 160)

CONFIG_PATH = os.path.join(os.environ.get("APPDATA", "."), "battery_tray_config.json")

# Lệnh PowerShell: lấy thiết bị Bluetooth/HID/USB có thuộc tính pin, kèm trạng thái kết nối
PS_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$batKey   = '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2'    # % pin
$connKey  = '{83DA6326-97A6-4088-9453-A1923F573B29} 15'   # đang kết nối?
$macRegex = '(?i)(?:&|_)([0-9A-F]{12})(?:_|\\)'           # lấy địa chỉ MAC trong InstanceId

$all = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
  Where-Object { $_.InstanceId -match '^(BTHENUM|BTHLE|HID|USB)' }

# Thiết bị Bluetooth "chính": lưu tên + trạng thái đang kết nối theo địa chỉ MAC
$parents = @{}
foreach ($d in $all) {
  if ($d.InstanceId -match '^(BTHENUM|BTHLE)\\DEV_([0-9A-F]{12})\\') {
    $mac = $Matches[2].ToUpper()
    $c = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName $connKey -ErrorAction SilentlyContinue
    $parents[$mac] = @{ Name = $d.FriendlyName; Connected = ($c.Data -eq $true) }
  }
}

$result = @()
foreach ($d in $all) {
  $p = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName $batKey -ErrorAction SilentlyContinue
  if ($p -and $null -ne $p.Data) {
    $iid = $d.InstanceId
    $name = $d.FriendlyName
    $connected = $true
    if ($iid -match $macRegex) {
      $mac = $Matches[1].ToUpper()
      if ($parents.ContainsKey($mac)) {
        $name = $parents[$mac].Name
        $connected = $parents[$mac].Connected
      }
    }
    $result += [pscustomobject]@{ Name = $name; Battery = [int]$p.Data; Connected = [bool]$connected }
  }
}
if ($result.Count -gt 0) { $result | ConvertTo-Json -Compress }
"""

lock = threading.Lock()
refresh_event = threading.Event()
stop_event = threading.Event()
reset_pos_event = threading.Event()

devices = {}          # {tên: {"level", "connected", "charging"}}
history = {}          # {tên: {"level", "charging", "since"}} dùng để đoán trạng thái đang sạc
pinned_name = None    # thiết bị hiện số trên icon khay (None = tự động, hiện thấp nhất)
show_overlay = True   # bật/tắt thanh nổi
bar_pos = None        # [x, y] vị trí thanh đã kéo; None = mặc định (góc dưới bên phải)
ui_zoom = 1.0         # hệ số phóng to/thu nhỏ của thanh
notified = set()      # các thiết bị đã báo pin yếu


# ---------- Cấu hình ----------
def load_config():
    global pinned_name, show_overlay, bar_pos, ui_zoom
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        pinned_name = cfg.get("pinned")
        show_overlay = bool(cfg.get("show_overlay", True))
        pos = cfg.get("pos")
        bar_pos = list(pos) if isinstance(pos, list) and len(pos) == 2 else None
        ui_zoom = max(ZOOM_MIN, min(ZOOM_MAX, float(cfg.get("zoom", 1.0))))
    except Exception:
        pass


def save_config():
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"pinned": pinned_name, "show_overlay": show_overlay,
                       "pos": bar_pos, "zoom": ui_zoom}, f, ensure_ascii=False)
    except Exception:
        pass


# ---------- Khởi động cùng Windows (registry HKCU\...\Run, không cần quyền admin) ----------
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "Pin Report"


def autostart_command():
    """Lệnh Windows sẽ chạy lúc đăng nhập: PinReport.exe, hoặc pythonw.exe + file .py."""
    if getattr(sys, "frozen", False):                 # đang chạy bản đóng gói PinReport.exe
        return f'"{sys.executable}"'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):                           # pythonw: không hiện cửa sổ đen
        exe = pyw
    return f'"{exe}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as key:
            winreg.QueryValueEx(key, AUTOSTART_NAME)
        return True
    except OSError:
        return False
    except Exception:
        return False


def set_autostart(on):
    """Bật/tắt. Trả về True nếu ghi registry thành công."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def set_zoom(value):
    global ui_zoom
    ui_zoom = round(max(ZOOM_MIN, min(ZOOM_MAX, value)), 2)
    save_config()


# ---------- Giảm RAM ----------
def trim_memory():
    """Dọn rác Python rồi trả lại cho Windows các trang RAM đang không dùng.
    (Con số 'Memory' trong Task Manager là working set nên sẽ tụt xuống rõ rệt.)"""
    try:
        gc.collect()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.K32EmptyWorkingSet.argtypes = [ctypes.c_void_p]
        kernel.K32EmptyWorkingSet(kernel.GetCurrentProcess())
    except Exception:
        pass


# ---------- Lấy dữ liệu pin ----------
def get_devices():
    """Trả về dict {tên: (%pin, đang_kết_nối)}, hoặc None nếu quét lỗi."""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PS_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = r.stdout.strip()
        if not out:
            return {}
        data = json.loads(out)
    except Exception:
        return None

    if isinstance(data, dict):
        data = [data]
    result = {}
    for d in data:
        name = (d.get("Name") or "").strip()
        battery = d.get("Battery")
        connected = bool(d.get("Connected", True))
        if name and isinstance(battery, int) and 0 <= battery <= 100:
            old = result.get(name)
            if old is None or (connected and not old[1]):
                result[name] = (battery, connected)
    return result


def merge_scan(scan):
    """Gộp kết quả quét mới, đoán trạng thái đang sạc từ việc % pin tăng lên."""
    new = {}
    now = time.time()
    for name, (level, connected) in scan.items():
        charging = False
        if connected:
            h = history.get(name)
            if h is None:
                h = {"level": level, "charging": False, "since": now}
            elif level > h["level"]:
                h = {"level": level, "charging": True, "since": now}
            elif level < h["level"]:
                h = {"level": level, "charging": False, "since": now}
            else:
                keep = h["charging"] and now - h["since"] < CHARGING_HOLD_SECONDS and level < 100
                h = {"level": level, "charging": keep, "since": h["since"]}
            history[name] = h
            charging = h["charging"]
        if connected or SHOW_DISCONNECTED:
            new[name] = {"level": level, "connected": connected, "charging": charging}
    return new


def device_state(info):
    if not info["connected"]:
        return "asleep"
    if info["level"] >= 100:
        return "full"
    if info["charging"]:
        return "charging"
    if info["level"] < LOW_BATTERY:
        return "low"
    return "normal"


STATE_NOTES = {
    "asleep":   " (ngủ / không kết nối - số đo cuối cùng)",
    "full":     " (đã đầy)",
    "charging": " (đang sạc - đoán từ % tăng)",
    "low":      " (pin yếu)",
    "normal":   "",
}


def detect_type(name):
    n = name.lower()
    for kind, words in DEVICE_KEYWORDS.items():
        if any(w in n for w in words):
            return kind
    return "generic"


# ---------- Vẽ hình ----------
def load_font(px):
    for font_name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(font_name, px)
        except OSError:
            continue
    return ImageFont.load_default()


def _canvas():
    k = 4                      # vẽ gấp 4 lần rồi thu nhỏ để khử răng cưa
    g = 64 * k
    img = Image.new("RGBA", (g, g), (0, 0, 0, 0))
    return k, img, ImageDraw.Draw(img)


def draw_device_icon(kind, color, size):
    """Vẽ icon loại thiết bị (nét viền) rồi thu nhỏ về size x size px."""
    k, img, d = _canvas()
    w = 5 * k

    def p(*v):
        return tuple(x * k for x in v)

    if kind == "headphone":
        d.arc(p(10, 8, 54, 52), 180, 360, fill=color, width=w)
        d.rounded_rectangle(p(7, 30, 21, 55), radius=5 * k, fill=color)
        d.rounded_rectangle(p(43, 30, 57, 55), radius=5 * k, fill=color)
    elif kind == "mouse":
        d.rounded_rectangle(p(18, 6, 46, 58), radius=14 * k, outline=color, width=w)
        d.line(p(32, 15, 32, 27), fill=color, width=w)
    elif kind == "keyboard":
        d.rounded_rectangle(p(4, 14, 60, 50), radius=6 * k, outline=color, width=4 * k)
        for x in (13, 24, 35, 46):
            d.rectangle(p(x, 22, x + 5, 27), fill=color)
            d.rectangle(p(x, 31, x + 5, 36), fill=color)
        d.line(p(19, 43, 45, 43), fill=color, width=4 * k)
    elif kind == "gamepad":
        d.rounded_rectangle(p(4, 18, 60, 50), radius=14 * k, outline=color, width=4 * k)
        d.line(p(17, 27, 17, 41), fill=color, width=4 * k)
        d.line(p(10, 34, 24, 34), fill=color, width=4 * k)
        d.ellipse(p(39, 27, 46, 34), fill=color)
        d.ellipse(p(47, 34, 54, 41), fill=color)
    else:  # generic: hình pin
        d.rounded_rectangle(p(6, 20, 52, 44), radius=6 * k, outline=color, width=4 * k)
        d.rectangle(p(52, 28, 58, 36), fill=color)
    return img.resize((size, size), Image.LANCZOS)


def draw_glyph(kind, color, size):
    """Ký hiệu trạng thái: 'bolt' (tia sét - đang sạc) hoặc 'check' (dấu tích - đã đầy)."""
    k, img, d = _canvas()

    def p(*v):
        return tuple(x * k for x in v)

    if kind == "bolt":
        d.polygon([p(38, 4), p(14, 36), p(29, 36), p(24, 60), p(50, 25), p(34, 25)], fill=color)
    else:
        d.line(p(10, 34, 26, 50, 54, 16), fill=color, width=8 * k, joint="curve")
    return img.resize((size, size), Image.LANCZOS)


def render_bar(items, scale=1.0):
    """items: list [(kind, level, state)]. Trả về ảnh RGB của cả thanh pin."""
    icon_px = max(8, int(round(22 * scale)))
    font = load_font(max(8, int(round(19 * scale))))
    pad_x = int(round(16 * scale))
    pad_y = int(round(9 * scale))
    gap_icon = int(round(8 * scale))
    gap_glyph = int(round(6 * scale))
    gap_item = int(round(24 * scale))
    glyph_px = max(6, int(round(icon_px * 0.8)))
    height = icon_px + 2 * pad_y

    measure = ImageDraw.Draw(Image.new("RGB", (4, 4)))

    if not items:
        text = "Chưa thấy thiết bị"
        small = load_font(max(8, int(round(15 * scale))))
        width = pad_x * 2 + int(measure.textlength(text, font=small))
        img = Image.new("RGB", (width, height), BG_COLOR)
        ImageDraw.Draw(img).text((pad_x, height / 2), text, font=small, fill=MUTED_COLOR, anchor="lm")
        return img, []

    glyph_of = {"charging": "bolt", "full": "check"}
    texts = [f"{lvl}%" for _, lvl, _ in items]
    widths = []
    for (kind, lvl, state), t in zip(items, texts):
        wi = icon_px + gap_icon + int(measure.textlength(t, font=font))
        if state in glyph_of:
            wi += gap_glyph + glyph_px
        widths.append(wi)
    width = pad_x * 2 + sum(widths) + gap_item * (len(items) - 1)

    img = Image.new("RGB", (width, height), BG_COLOR)
    d = ImageDraw.Draw(img)
    x = pad_x
    spans = []                                        # vùng ngang của từng thiết bị (để biết đang trỏ vào cái nào)
    for (kind, lvl, state), text, wi in zip(items, texts, widths):
        spans.append((x - gap_item // 2, x + wi + gap_item // 2))
        color = STATE_COLORS[state]
        icon = draw_device_icon(kind, color, icon_px)
        img.paste(icon, (x, (height - icon_px) // 2), icon)
        tx = x + icon_px + gap_icon
        l, t, r, b = d.textbbox((0, 0), text, font=font, anchor="ls")
        baseline = height / 2 - (t + b) / 2          # canh giữa chữ số theo chiều dọc
        d.text((tx, baseline), text, font=font, fill=color, anchor="ls")
        if state in glyph_of:
            gx = tx + int(measure.textlength(text, font=font)) + gap_glyph
            glyph = draw_glyph(glyph_of[state], color, glyph_px)
            img.paste(glyph, (gx, (height - glyph_px) // 2), glyph)
        x += wi + gap_item
    return img, spans


def make_tray_icon(level):
    """Icon khay hình viên pin: phần đầy theo %, số % ở giữa. Chưa có dữ liệu -> pin rỗng màu xám."""
    k = 4                       # vẽ gấp 4 lần rồi thu nhỏ để khử răng cưa
    size = 64
    img = Image.new("RGBA", (size * k, size * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def p(*v):
        return tuple(x * k for x in v)

    if level is None:
        outline, fill = (150, 155, 170), None
    else:
        outline = (235, 238, 245)
        if level > 50:
            fill = (52, 211, 153)
        elif level >= LOW_BATTERY:
            fill = (245, 166, 35)
        else:
            fill = (239, 83, 80)

    d.rounded_rectangle(p(2, 14, 54, 50), radius=7 * k, outline=outline, width=4 * k)   # thân pin
    d.rounded_rectangle(p(55, 25, 62, 39), radius=2 * k, fill=outline)                  # đầu cực
    if fill is not None:
        fw = max(3, int(round(40 * level / 100)))                                       # phần pin còn lại
        d.rounded_rectangle(p(8, 20, 8 + fw, 44), radius=min(3, fw / 2) * k, fill=fill)

    img = img.resize((size, size), Image.LANCZOS)
    if level is not None:
        text = str(level)
        font = load_font(26 if len(text) <= 2 else 21)
        ImageDraw.Draw(img).text((28, 32), text, font=font, fill="white", anchor="mm",
                                 stroke_width=2, stroke_fill=(0, 0, 0))
    return img


# ---------- Hàm hỗ trợ Windows ----------
class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def enable_dpi_awareness():
    """Để chữ và icon sắc nét trên màn hình có scale 125%, 150%..."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def work_area(root):
    """Vùng màn hình không tính taskbar: (left, top, right, bottom)."""
    try:
        r = RECT()
        if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0):
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def virtual_screen(root):
    try:
        gm = ctypes.windll.user32.GetSystemMetrics
        left, top = gm(76), gm(77)
        return left, top, left + gm(78), top + gm(79)
    except Exception:
        return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def round_window_corners(root):
    """Bo góc cửa sổ (Windows 11). Nếu không hỗ trợ thì bỏ qua."""
    try:
        user32 = ctypes.windll.user32
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        hwnd = user32.GetAncestor(root.winfo_id(), 2)
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                              ctypes.c_void_p, ctypes.c_uint]
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


# ---------- Đọc pin chuột ATK qua đầu thu 2.4GHz (giao thức lấy từ ATK HUB) ----------
# Gửi HID Output report ID 0x08 (17 byte), lệnh 0x04 = hỏi pin; chuột trả về
#   08 04 00 00 00 02 <PIN%> <cờ> <mV cao> <mV thấp> ... <checksum>
# checksum = (0x55 - tổng 16 byte đầu) & 0xFF
ATK_REPORT_ID = 0x08
ATK_FRAME_LEN = 17
ERROR_IO_PENDING = 997
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x2, 0x10
DIGCF_ALLCLASSES = 0x4


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", GUID),
                ("DevInst", wt.DWORD), ("Reserved", ctypes.c_size_t)]


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wt.ULONG)]


def _bt_connected_key():
    """DEVPKEY {83DA6326-97A6-4088-9453-A1923F573B29} 15 = thiết bị Bluetooth đang kết nối."""
    g = GUID(0x83DA6326, 0x97A6, 0x4088,
             (ctypes.c_ubyte * 8)(0x94, 0x53, 0xA1, 0x92, 0x3F, 0x57, 0x3B, 0x29))
    return DEVPROPKEY(g, 15)


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", GUID),
                ("Flags", wt.DWORD), ("Reserved", ctypes.c_size_t)]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wt.DWORD), ("OffsetHigh", wt.DWORD), ("hEvent", ctypes.c_void_p)]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [("Usage", wt.USHORT), ("UsagePage", wt.USHORT),
                ("InputReportByteLength", wt.USHORT), ("OutputReportByteLength", wt.USHORT),
                ("FeatureReportByteLength", wt.USHORT), ("Reserved", wt.USHORT * 17),
                ("NumberLinkCollectionNodes", wt.USHORT),
                ("NumberInputButtonCaps", wt.USHORT), ("NumberInputValueCaps", wt.USHORT),
                ("NumberInputDataIndices", wt.USHORT),
                ("NumberOutputButtonCaps", wt.USHORT), ("NumberOutputValueCaps", wt.USHORT),
                ("NumberOutputDataIndices", wt.USHORT),
                ("NumberFeatureButtonCaps", wt.USHORT), ("NumberFeatureValueCaps", wt.USHORT),
                ("NumberFeatureDataIndices", wt.USHORT)]


k32 = setupapi = hidlib = None
atk_last = {}   # {tên: (pin%, thời điểm đọc được)}


def atk_checksum(first16):
    return (0x55 - sum(first16)) & 0xFF


def atk_make_frame(cmd):
    body = bytearray(16)
    body[0] = ATK_REPORT_ID
    body[1] = cmd
    return bytes(body) + bytes([atk_checksum(body)])


def atk_parse(data, cmd):
    if len(data) != ATK_FRAME_LEN or data[0] != ATK_REPORT_ID or data[1] != cmd:
        return None
    if atk_checksum(data[:16]) != data[16]:
        return None
    return {"battery": data[6], "flag": data[7], "millivolt": (data[8] << 8) | data[9]}


_dll_lock = threading.Lock()


def hid_load_dlls():
    with _dll_lock:                  # 2 luồng (quét pin + theo dõi thay đổi) có thể gọi cùng lúc
        if hidlib is None:
            _hid_load_dlls()


def _hid_load_dlls():
    global k32, setupapi, hidlib
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    hidlib = ctypes.WinDLL("hid", use_last_error=True)

    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                                wt.DWORD, wt.DWORD, ctypes.c_void_p]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    k32.CreateEventW.restype = ctypes.c_void_p
    k32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                             ctypes.POINTER(wt.DWORD), ctypes.POINTER(OVERLAPPED)]
    k32.ReadFile.restype = wt.BOOL
    k32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                              ctypes.POINTER(wt.DWORD), ctypes.POINTER(OVERLAPPED)]
    k32.WriteFile.restype = wt.BOOL
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wt.DWORD]
    k32.WaitForSingleObject.restype = wt.DWORD
    k32.GetOverlappedResult.argtypes = [ctypes.c_void_p, ctypes.POINTER(OVERLAPPED),
                                        ctypes.POINTER(wt.DWORD), wt.BOOL]
    k32.GetOverlappedResult.restype = wt.BOOL
    k32.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]

    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR,
                                              ctypes.c_void_p, wt.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                     ctypes.POINTER(GUID), wt.DWORD,
                                                     ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wt.BOOL
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
        wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wt.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wt.DWORD,
                                               ctypes.POINTER(SP_DEVINFO_DATA)]
    setupapi.SetupDiEnumDeviceInfo.restype = wt.BOOL
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                                     ctypes.c_wchar_p, wt.DWORD,
                                                     ctypes.POINTER(wt.DWORD)]
    setupapi.SetupDiGetDeviceInstanceIdW.restype = wt.BOOL
    setupapi.SetupDiGetDevicePropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                                   ctypes.POINTER(DEVPROPKEY),
                                                   ctypes.POINTER(wt.ULONG), ctypes.c_void_p,
                                                   wt.DWORD, ctypes.POINTER(wt.DWORD), wt.DWORD]
    setupapi.SetupDiGetDevicePropertyW.restype = wt.BOOL

    hidlib.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
    hidlib.HidD_GetPreparsedData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    hidlib.HidD_GetPreparsedData.restype = wt.BOOL
    hidlib.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    hidlib.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
    hidlib.HidP_GetCaps.restype = ctypes.c_long
    hidlib.HidD_SetOutputReport.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]
    hidlib.HidD_SetOutputReport.restype = wt.BOOL


def hid_list_paths():
    guid = GUID()
    hidlib.HidD_GetHidGuid(ctypes.byref(guid))
    info = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None,
                                         DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    paths = []
    index = 0
    while True:
        data = SP_DEVICE_INTERFACE_DATA()
        data.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
        if not setupapi.SetupDiEnumDeviceInterfaces(info, None, ctypes.byref(guid), index,
                                                    ctypes.byref(data)):
            break
        index += 1
        need = wt.DWORD(0)
        setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(data), None, 0,
                                                  ctypes.byref(need), None)
        buf = ctypes.create_string_buffer(need.value)
        ctypes.c_uint32.from_buffer(buf).value = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        if setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(data), buf, need.value,
                                                     None, None):
            paths.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
    setupapi.SetupDiDestroyDeviceInfoList(info)
    return paths


# ---------- Đọc pin Bluetooth trực tiếp từ Windows (không cần PowerShell) ----------
def _devpkey(fmtid, pid):
    return DEVPROPKEY(GUID.from_buffer_copy(uuid.UUID(fmtid).bytes_le), pid)


BT_PREFIXES = ("BTHENUM\\", "BTHLE\\", "BTHLEDEVICE\\", "HID\\", "USB\\")
RE_BT_PARENT = re.compile(r"^(?:BTHENUM|BTHLE)\\DEV_([0-9A-F]{12})\\")
RE_MAC = re.compile(r"(?:&|_)([0-9A-F]{12})(?:_|\\)")


def _prop(info, dd, key):
    """Đọc 1 thuộc tính PnP. Trả về str / bool / int hoặc None."""
    ptype = wt.ULONG(0)
    need = wt.DWORD(0)
    buf = (ctypes.c_ubyte * 1024)()
    if not setupapi.SetupDiGetDevicePropertyW(info, ctypes.byref(dd), ctypes.byref(key),
                                              ctypes.byref(ptype), buf, 1024,
                                              ctypes.byref(need), 0):
        return None
    t = ptype.value
    raw = bytes(buf[:max(need.value, 0)])
    if t == 0x12:                                   # chuỗi
        return ctypes.wstring_at(ctypes.addressof(buf))
    if t == 0x11:                                   # true/false
        return bool(raw and raw[0])
    sizes = {2: (1, True), 3: (1, False), 4: (2, True), 5: (2, False), 6: (4, True), 7: (4, False)}
    if t in sizes:
        n, signed = sizes[t]
        return int.from_bytes(raw[:n], "little", signed=signed)
    return None


def get_devices_native():
    """Giống PS_SCRIPT nhưng đọc thẳng qua SetupAPI: {tên: (%pin, đang_kết_nối)}."""
    hid_load_dlls()
    k_bat = _devpkey("{104EA319-6EE2-4701-BD47-8DDBF425BBE5}", 2)
    k_conn = _devpkey("{83DA6326-97A6-4088-9453-A1923F573B29}", 15)
    k_friendly = _devpkey("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 14)
    k_desc = _devpkey("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 2)

    info = setupapi.SetupDiGetClassDevsW(None, None, None, DIGCF_ALLCLASSES | DIGCF_PRESENT)
    if info in (None, ctypes.c_void_p(-1).value):
        raise OSError("SetupDiGetClassDevs lỗi")
    idbuf = ctypes.create_unicode_buffer(512)
    parents = {}        # MAC -> (tên, đang_kết_nối)
    batteries = []      # (instance id, tên, %pin)
    try:
        index = 0
        while True:
            dd = SP_DEVINFO_DATA()
            dd.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not setupapi.SetupDiEnumDeviceInfo(info, index, ctypes.byref(dd)):
                break
            index += 1
            if not setupapi.SetupDiGetDeviceInstanceIdW(info, ctypes.byref(dd), idbuf, 512, None):
                continue
            iid = idbuf.value.upper()
            if not iid.startswith(BT_PREFIXES):
                continue
            name = _prop(info, dd, k_friendly) or _prop(info, dd, k_desc) or iid
            m = RE_BT_PARENT.match(iid)
            if m:
                parents[m.group(1)] = (name, _prop(info, dd, k_conn) is True)
            level = _prop(info, dd, k_bat)
            if isinstance(level, int) and not isinstance(level, bool):
                batteries.append((iid, name, level))
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(info)

    result = {}
    for iid, name, level in batteries:
        connected = True
        m = RE_MAC.search(iid)
        if m and m.group(1) in parents:
            name, connected = parents[m.group(1)]
        name = (name or "").strip()
        if name and 0 <= level <= 100:
            old = result.get(name)
            if old is None or (connected and not old[1]):
                result[name] = (level, connected)
    return result


def device_signature():
    """'Dấu vân tay' rẻ tiền của các thiết bị đang có: danh sách thiết bị Bluetooth/HID/USB
    + trạng thái kết nối Bluetooth. Đổi -> có thiết bị vừa cắm/rút/kết nối/ngắt."""
    hid_load_dlls()
    info = setupapi.SetupDiGetClassDevsW(None, None, None, DIGCF_ALLCLASSES | DIGCF_PRESENT)
    if info in (None, ctypes.c_void_p(-1).value):
        return None
    key = _bt_connected_key()
    buf = ctypes.create_unicode_buffer(512)
    items = []
    try:
        index = 0
        while True:
            dd = SP_DEVINFO_DATA()
            dd.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not setupapi.SetupDiEnumDeviceInfo(info, index, ctypes.byref(dd)):
                break
            index += 1
            if not setupapi.SetupDiGetDeviceInstanceIdW(info, ctypes.byref(dd), buf, 512, None):
                continue
            iid = buf.value.upper()
            if not iid.startswith(("BTHENUM\\", "BTHLE\\", "BTHLEDEVICE\\", "HID\\", "USB\\")):
                continue
            state = ""
            if iid.startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_")):
                ptype = wt.ULONG(0)
                val = ctypes.c_ubyte(0)
                if setupapi.SetupDiGetDevicePropertyW(info, ctypes.byref(dd), ctypes.byref(key),
                                                      ctypes.byref(ptype), ctypes.byref(val), 1,
                                                      None, 0):
                    state = "|on" if val.value else "|off"
            items.append(iid + state)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(info)
    return hash(tuple(sorted(items)))


def hid_open(path, access, overlapped=False):
    flags = FILE_FLAG_OVERLAPPED if overlapped else 0
    handle = k32.CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                             OPEN_EXISTING, flags, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    return handle


def hid_caps(handle):
    pre = ctypes.c_void_p()
    if not hidlib.HidD_GetPreparsedData(handle, ctypes.byref(pre)):
        return None
    caps = HIDP_CAPS()
    status = hidlib.HidP_GetCaps(pre, ctypes.byref(caps))
    hidlib.HidD_FreePreparsedData(pre)
    return caps if status == 0x110000 else None


def atk_find(vid, pid):
    """Trả về (đầu_thu_có_cắm, đường_dẫn phần HID vendor 17 byte hoặc None)."""
    tag = f"vid_{vid:04x}&pid_{pid:04x}"
    present = False
    for path in hid_list_paths():
        if tag not in path.lower():
            continue
        present = True
        h = hid_open(path, 0)             # mở không cần quyền, chỉ để xem thông tin
        caps = hid_caps(h) if h else None
        if h:
            k32.CloseHandle(h)
        if (caps and caps.UsagePage >= 0xFF00 and caps.InputReportByteLength == ATK_FRAME_LEN
                and caps.OutputReportByteLength == ATK_FRAME_LEN):
            return True, path
    return present, None


def hid_read(handle, length, timeout_ms):
    ov = OVERLAPPED()
    ov.hEvent = k32.CreateEventW(None, True, False, None)
    buf = (ctypes.c_ubyte * length)()
    got = wt.DWORD(0)
    result = None
    ok = k32.ReadFile(handle, buf, length, None, ctypes.byref(ov))
    if ok or ctypes.get_last_error() == ERROR_IO_PENDING:
        if k32.WaitForSingleObject(ov.hEvent, timeout_ms) == 0:
            if k32.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(got), False):
                result = bytes(buf[:got.value])
        else:
            k32.CancelIoEx(handle, ctypes.byref(ov))
            k32.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(got), True)
    k32.CloseHandle(ov.hEvent)
    return result


def atk_query_battery(handle, wait_ms=1200):
    frame = atk_make_frame(0x04)
    buf = ctypes.create_string_buffer(frame, len(frame))
    if not hidlib.HidD_SetOutputReport(handle, buf, len(frame)):
        return None
    deadline = time.time() + wait_ms / 1000
    while time.time() < deadline:
        data = hid_read(handle, ATK_FRAME_LEN, int(max(50, (deadline - time.time()) * 1000)))
        parsed = atk_parse(data, 0x04) if data else None
        if parsed:
            return parsed["battery"]
    return None


def read_atk_battery(vid, pid):
    """Trả về (đầu_thu_có_cắm, pin% hoặc None)."""
    try:
        hid_load_dlls()
        present, path = atk_find(vid, pid)
        if not path:
            return present, None
        handle = hid_open(path, GENERIC_READ | GENERIC_WRITE, overlapped=True)
        if handle is None:
            return True, None
        try:
            for _ in range(2):
                battery = atk_query_battery(handle)
                if battery is not None and 0 <= battery <= 100:
                    return True, battery
        finally:
            k32.CloseHandle(handle)
        return True, None
    except Exception:
        return False, None


def scan_atk_mice(now):
    """Đọc pin các chuột ATK. Đầu thu rút ra -> ẩn; chuột đang ngủ -> giữ số cũ một lúc."""
    found = {}
    for name, vid, pid in ATK_DEVICES:
        present, battery = read_atk_battery(vid, pid)
        if battery is not None:
            atk_last[name] = (battery, now)
            found[name] = (battery, True)
        elif present and name in atk_last and now - atk_last[name][1] <= ATK_HOLD_SECONDS:
            found[name] = (atk_last[name][0], True)
        elif not present:
            atk_last.pop(name, None)
    return found


# ---------- Tay cầm Mojhon Storm (đầu thu 2.4GHz, khung 64 byte) ----------
GP_FRAME_LEN = 64
GP_HEADER = 0xA5
GP_CMD_BATTERY = 0x04
gamepad_last = {}   # {tên: (pin%, thời điểm đọc được)}


def gp_make_frame(cmd, data=b""):
    body = bytes([GP_HEADER, 4 + len(data), cmd]) + bytes(data)
    frame = body + bytes([sum(body) & 0xFF])
    return frame.ljust(GP_FRAME_LEN, b"\x00")


def gp_parse_frame(data):
    """Trả về (mã lệnh, dữ liệu) nếu là khung hợp lệ, ngược lại None."""
    if len(data) < 4 or data[0] != GP_HEADER:
        return None
    n = data[1]
    if n < 4 or n > len(data):
        return None
    if (sum(data[:n - 1]) & 0xFF) != data[n - 1]:
        return None
    return data[2], bytes(data[3:n - 1])


def gp_find(vid, pid):
    """Trả về (đầu_thu_có_cắm, (đường_dẫn, caps) của phần HID vendor 64 byte hoặc None)."""
    tag = f"vid_{vid:04x}&pid_{pid:04x}"
    present = False
    usable = []
    for path in hid_list_paths():
        if tag not in path.lower():
            continue
        present = True
        h = hid_open(path, 0)
        caps = hid_caps(h) if h else None
        if h:
            k32.CloseHandle(h)
        if (caps and caps.InputReportByteLength in (64, 65)
                and caps.OutputReportByteLength in (64, 65)):
            usable.append((path, caps))
    for path, caps in usable:                 # ưu tiên usage page của nhà sản xuất
        if caps.UsagePage >= 0xFF00:
            return present, (path, caps)
    return present, (usable[0] if usable else None)


def gp_write(handle, frame, out_len, timeout_ms=1500):
    """Ghi 1 báo cáo qua endpoint OUT (giống trang cấu hình của hãng)."""
    buf = (b"\x00" + frame) if out_len == GP_FRAME_LEN + 1 else frame   # byte 0 = report ID
    buf = buf.ljust(out_len, b"\x00")[:out_len]
    raw = ctypes.create_string_buffer(buf, len(buf))
    ov = OVERLAPPED()
    ov.hEvent = k32.CreateEventW(None, True, False, None)
    done = wt.DWORD(0)
    ok = False
    started = k32.WriteFile(handle, raw, len(buf), None, ctypes.byref(ov))
    if started or ctypes.get_last_error() == ERROR_IO_PENDING:
        if k32.WaitForSingleObject(ov.hEvent, timeout_ms) == 0:
            ok = bool(k32.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(done), False))
        else:
            k32.CancelIoEx(handle, ctypes.byref(ov))
            k32.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(done), True)
    k32.CloseHandle(ov.hEvent)
    return ok


def gp_query_battery(handle, caps, wait_ms=1500):
    if not gp_write(handle, gp_make_frame(GP_CMD_BATTERY), caps.OutputReportByteLength):
        return None
    deadline = time.time() + wait_ms / 1000
    while time.time() < deadline:
        raw = hid_read(handle, caps.InputReportByteLength,
                       int(max(50, (deadline - time.time()) * 1000)))
        if raw and caps.InputReportByteLength == GP_FRAME_LEN + 1:
            raw = raw[1:]                      # bỏ byte report ID đứng đầu
        parsed = gp_parse_frame(raw) if raw else None
        if parsed and parsed[0] == GP_CMD_BATTERY and parsed[1]:
            return parsed[1][0]
    return None


def read_gamepad_battery(vid, pid):
    """Trả về (đầu_thu_có_cắm, pin% hoặc None)."""
    try:
        hid_load_dlls()
        present, found = gp_find(vid, pid)
        if not found:
            return present, None
        path, caps = found
        handle = hid_open(path, GENERIC_READ | GENERIC_WRITE, overlapped=True)
        if handle is None:
            return True, None
        try:
            for _ in range(2):
                battery = gp_query_battery(handle, caps)
                if battery is not None and 0 <= battery <= 100:
                    return True, battery
        finally:
            k32.CloseHandle(handle)
        return True, None
    except Exception:
        return False, None


def scan_gamepads(now):
    """Đọc pin tay cầm. Rút đầu thu -> ẩn; tay cầm đang ngủ -> giữ số cũ một lúc."""
    found = {}
    for name, vid, pid in GAMEPAD_DEVICES:
        present, battery = read_gamepad_battery(vid, pid)
        if battery is not None:
            gamepad_last[name] = (battery, now)
            found[name] = (battery, True)
        elif present and name in gamepad_last and now - gamepad_last[name][1] <= GAMEPAD_HOLD_SECONDS:
            found[name] = (gamepad_last[name][0], True)
        elif not present:
            gamepad_last.pop(name, None)
    return found


# ---------- Menu chuột phải kiểu Windows 11 ----------
MENU_BG = "#2b2b2b"
MENU_HOVER = "#3d3d3d"
MENU_FG = "#ffffff"
MENU_DIM = "#8b8b8b"
MENU_SEP = "#474747"
MENU_BORDER = "#3c3c3c"
ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")   # font icon có sẵn của Windows 11 / 10
GLYPHS = {
    "check": "", "chevron": "", "zoom": "", "zoom_in": "",
    "zoom_out": "", "corner": "", "battery": "", "refresh": "",
    "power": "", "eye": "", "startup": "",
}
GLYPH_FALLBACK = {"check": "✓", "chevron": "›"}

tray_menu_event = threading.Event()   # icon khay bị chuột phải -> thanh pin mở menu mới
custom_tray_menu = False              # True khi đã có menu mới (tkinter chạy được)
tray_icon = None


class FluentMenu:
    """Menu tự vẽ: nền tối, bo góc, cột icon bên trái, mũi tên '>' cho menu con.
    items: list các dict {text, icon, action, checked, submenu, enabled} hoặc chuỗi "sep"."""

    def __init__(self, root, scale):
        self.root = root
        self.s = scale
        self.levels = []        # [{"win", "rows", "hover", "sub_of"}] - menu chính rồi tới các menu con
        self.sub_job = None
        self.poll_job = None
        self.armed = False
        try:
            fams = set(tkfont.families(root))
        except Exception:
            fams = set()
        self.icon_family = next((f for f in ICON_FONTS if f in fams), None)
        self.text_family = next((f for f in ("Segoe UI Variable Text", "Segoe UI") if f in fams),
                                "TkDefaultFont")
        self.user32 = ctypes.windll.user32
        self.user32.GetAsyncKeyState.restype = ctypes.c_short

    def px(self, v):
        return max(1, int(round(v * self.s)))

    def glyph(self, name):
        if not name:
            return "", (self.text_family, -self.px(14))
        if self.icon_family:
            size = 10 if name == "chevron" else 16
            return GLYPHS.get(name, ""), (self.icon_family, -self.px(size))
        return GLYPH_FALLBACK.get(name, ""), (self.text_family, -self.px(14))

    # -- mở / đóng --
    def open(self, x, y, items):
        self.close()
        L, T, R, B = virtual_screen(self.root)
        wl, wt_, wr, wb = work_area(self.root)
        bottom = wb if wl <= x < wr else B

        def place(w, h):
            nx = x if x + w <= R else x - w           # sát mép phải -> mở sang trái
            ny = y if y + h <= bottom else y - h      # sát taskbar -> mở lên trên
            return max(L, nx), max(T, ny)

        self._open_level(items, place)
        self.armed = False
        self._poll()

    def close(self):
        for job in (self.sub_job, self.poll_job):
            if job:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self.sub_job = self.poll_job = None
        self._close_from(0)

    def _close_from(self, depth):
        for level in self.levels[depth:]:
            try:
                level["win"].destroy()
            except Exception:
                pass
        del self.levels[depth:]
        if depth > 0 and depth - 1 < len(self.levels):
            self.levels[depth - 1]["sub_of"] = None

    # -- dựng một tầng menu --
    def _open_level(self, items, place):
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=MENU_BORDER)
        body = tk.Frame(win, bg=MENU_BG, padx=self.px(4), pady=self.px(4))
        body.pack(padx=1, pady=1)
        level = {"win": win, "rows": [], "hover": None, "sub_of": None}
        depth = len(self.levels)
        self.levels.append(level)
        for it in items:
            if it == "sep":
                tk.Frame(body, bg=MENU_SEP, height=1).pack(fill="x", padx=self.px(4), pady=self.px(4))
            else:
                self._add_row(body, level, depth, it)
        win.update_idletasks()
        x, y = place(win.winfo_reqwidth(), win.winfo_reqheight())
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        win.lift()
        round_window_corners(win)
        return level

    def _add_row(self, body, level, depth, it):
        idx = len(level["rows"])
        enabled = it.get("enabled", True)
        fg = MENU_FG if enabled else MENU_DIM
        row = tk.Frame(body, bg=MENU_BG)
        row.pack(fill="x")
        row.grid_columnconfigure(0, minsize=self.px(40))
        row.grid_columnconfigure(1, minsize=self.px(180), weight=1)
        row.grid_columnconfigure(2, minsize=self.px(34))
        g, gf = self.glyph("check" if it.get("checked") else it.get("icon"))
        icon = tk.Label(row, text=g, font=gf, bg=MENU_BG, fg=fg)
        icon.grid(row=0, column=0)
        text = tk.Label(row, text=it["text"], font=(self.text_family, -self.px(14)),
                        bg=MENU_BG, fg=fg, anchor="w", pady=self.px(8))
        text.grid(row=0, column=1, sticky="w", padx=(0, self.px(8)))
        widgets = [row, icon, text]
        if it.get("submenu") is not None:
            cg, cf = self.glyph("chevron")
            chev = tk.Label(row, text=cg, font=cf, bg=MENU_BG, fg=fg)
            chev.grid(row=0, column=2)
            widgets.append(chev)
        level["rows"].append({"item": it, "row": row, "widgets": widgets, "enabled": enabled})
        for w in widgets:
            w.bind("<Enter>", lambda e, d=depth, i=idx: self._hover(d, i))
            w.bind("<ButtonRelease-1>", lambda e, d=depth, i=idx: self._click(d, i))

    # -- rê chuột / bấm --
    def _highlight(self, level, idx):
        old = level["hover"]
        if old == idx:
            return
        if old is not None and old < len(level["rows"]):
            for w in level["rows"][old]["widgets"]:
                w.configure(bg=MENU_BG)
        level["hover"] = None
        if idx is not None and level["rows"][idx]["enabled"]:
            for w in level["rows"][idx]["widgets"]:
                w.configure(bg=MENU_HOVER)
            level["hover"] = idx

    def _hover(self, depth, idx):
        if depth >= len(self.levels):
            return
        level = self.levels[depth]
        self._highlight(level, idx)
        if self.sub_job:
            self.root.after_cancel(self.sub_job)
            self.sub_job = None
        if level["sub_of"] == idx:
            return
        self._close_from(depth + 1)
        entry = level["rows"][idx]
        if entry["enabled"] and entry["item"].get("submenu") is not None:
            self.sub_job = self.root.after(250, lambda: self._open_sub(depth, idx))

    def _open_sub(self, depth, idx):
        self.sub_job = None
        if depth >= len(self.levels):
            return
        level = self.levels[depth]
        entry = level["rows"][idx]
        self._close_from(depth + 1)
        items = entry["item"]["submenu"]
        if callable(items):
            items = items()
        if not items:
            return
        parent, row = level["win"], entry["row"]
        L, T, R, B = virtual_screen(self.root)
        wl, wt_, wr, wb = work_area(self.root)
        p0 = parent.winfo_rootx()
        p1 = p0 + parent.winfo_width()
        bottom = wb if wl <= p0 < wr else B

        def place(w, h):
            nx = p1 - self.px(2) if p1 + w <= R else p0 - w + self.px(2)
            ny = min(row.winfo_rooty() - self.px(5), bottom - h)
            return max(L, nx), max(T, ny)

        self._open_level(items, place)
        level["sub_of"] = idx

    def _click(self, depth, idx):
        if depth >= len(self.levels):
            return
        entry = self.levels[depth]["rows"][idx]
        if not entry["enabled"]:
            return
        it = entry["item"]
        if it.get("submenu") is not None:
            if self.sub_job:
                self.root.after_cancel(self.sub_job)
                self.sub_job = None
            if self.levels[depth]["sub_of"] != idx:
                self._open_sub(depth, idx)
            return
        action = it.get("action")
        self.close()
        if action:
            self.root.after(1, action)

    # -- đóng khi bấm ra ngoài hoặc nhấn Esc (không cần menu có focus) --
    def _contains(self, win, x, y):
        try:
            rx, ry = win.winfo_rootx(), win.winfo_rooty()
            return rx <= x < rx + win.winfo_width() and ry <= y < ry + win.winfo_height()
        except Exception:
            return False

    def _poll(self):
        self.poll_job = None
        if not self.levels:
            return
        try:
            key = self.user32.GetAsyncKeyState
            if key(0x1B) & 0x8000:                     # Esc
                self.close()
                return
            down = any(key(vk) & 0x8000 for vk in (0x01, 0x02, 0x04))
            if not self.armed:
                self.armed = not down                  # chờ nhả nút chuột đã dùng để mở menu
            elif down:
                pt = wt.POINT()
                self.user32.GetCursorPos(ctypes.byref(pt))
                if not any(self._contains(l["win"], pt.x, pt.y) for l in self.levels):
                    self.close()
                    return
        except Exception:
            pass
        self.poll_job = self.root.after(40, self._poll)


class TrayIcon(pystray.Icon):
    """Icon khay: chuột phải mở menu kiểu Windows 11 thay cho menu mặc định.
    Nếu pystray đổi cách làm bên trong, menu mặc định vẫn dùng được."""

    def _on_notify(self, wparam, lparam):
        if lparam == 0x0205 and custom_tray_menu:     # WM_RBUTTONUP
            tray_menu_event.set()
            return None
        return super()._on_notify(wparam, lparam)


# ---------- Thanh pin nổi ----------
class OverlayBar:
    MARGIN = 12

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Pin Report")
        self.root.overrideredirect(True)           # bỏ khung cửa sổ
        self.root.attributes("-topmost", True)     # luôn nằm trên cùng
        bg = "#%02x%02x%02x" % BG_COLOR
        self.root.configure(bg=bg)
        self.dpi_scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)

        self.label = tk.Label(self.root, bd=0, highlightthickness=0, bg=bg)
        self.label.pack()
        self.photo = None
        self.signature = None
        self.visible = False
        self.default_pos = bar_pos is None
        self.x, self.y = (bar_pos if bar_pos else (0, 0))
        self.w = self.h = 0
        self.drag = None
        self.details = []          # [(tên, "68% (ghi chú)")] cùng thứ tự với self.spans
        self.spans = []
        self.hover_idx = None      # thiết bị đang bị trỏ chuột vào
        self.tip = None
        self.tip_job = None
        self.resize = None
        self.cursor_name = ""

        global custom_tray_menu
        self.fmenu = FluentMenu(self.root, self.dpi_scale)
        custom_tray_menu = True
        self.root.after(150, self.poll_tray)

        for widget in (self.root, self.label):
            widget.bind("<ButtonPress-1>", self.on_press)
            widget.bind("<B1-Motion>", self.on_motion)
            widget.bind("<ButtonRelease-1>", self.on_release)
            widget.bind("<Button-3>", self.on_menu)
            widget.bind("<MouseWheel>", self.on_wheel)
            widget.bind("<Motion>", self.on_hover)
            widget.bind("<Enter>", self.schedule_tip)
            widget.bind("<Leave>", self.on_leave)

        self.root.withdraw()

    # -- phóng to / thu nhỏ --
    def zoom(self, delta):
        set_zoom(ui_zoom + delta)
        self.refresh_image()

    def zoom_to(self, value):
        set_zoom(value)
        self.refresh_image()

    def on_wheel(self, event):
        self.cancel_tip()
        self.zoom(ZOOM_STEP if event.delta > 0 else -ZOOM_STEP)

    # -- vùng mép để đổi kích thước (như cửa sổ Windows) --
    CURSORS = {"l": "size_we", "r": "size_we", "t": "size_ns", "b": "size_ns",
               "tl": "size_nw_se", "br": "size_nw_se", "tr": "size_ne_sw", "bl": "size_ne_sw"}

    def zone_at(self, event):
        ex = event.x_root - self.x
        ey = event.y_root - self.y
        b = max(6, int(round(6 * self.dpi_scale)))
        zone = ""
        if ey < b:
            zone += "t"
        elif ey >= self.h - b:
            zone += "b"
        if ex < b:
            zone += "l"
        elif ex >= self.w - b:
            zone += "r"
        return zone

    def set_cursor(self, name):
        if name == self.cursor_name:
            return
        self.cursor_name = name
        for widget in (self.root, self.label):
            try:
                widget.configure(cursor=name)
            except Exception:
                pass

    def on_hover(self, event):
        if self.drag or self.resize:
            return
        self.set_cursor(self.CURSORS.get(self.zone_at(event), ""))
        idx = self.device_at(event)
        if idx != self.hover_idx:          # chuyển sang thiết bị khác: hẹn giờ lại để hiện tên
            self.schedule_tip(event)

    def device_at(self, event):
        """Số thứ tự thiết bị dưới con trỏ (hoặc None)."""
        ex = event.x_root - self.x
        for i, (x0, x1) in enumerate(self.spans):
            if x0 <= ex < x1 and i < len(self.details):
                return i
        return None

    def on_leave(self, event=None):
        self.hover_idx = None
        self.cancel_tip()
        if not self.resize:
            self.set_cursor("")

    def do_resize(self, event):
        global ui_zoom
        r = self.resize
        zone = r["zone"]
        dx = event.x_root - r["x0"]
        dy = event.y_root - r["y0"]
        ratios = []
        if "r" in zone:
            ratios.append((r["w0"] + dx) / r["w0"])
        if "l" in zone:
            ratios.append((r["w0"] - dx) / r["w0"])
        if "b" in zone:
            ratios.append((r["h0"] + dy) / r["h0"])
        if "t" in zone:
            ratios.append((r["h0"] - dy) / r["h0"])
        if not ratios:
            return
        ratio = max(ratios, key=lambda v: abs(v - 1.0))      # lấy chiều bị kéo nhiều nhất
        ui_zoom = round(max(ZOOM_MIN, min(ZOOM_MAX, r["zoom0"] * max(ratio, 0.05))), 3)
        self.refresh_image(reposition=False)
        # giữ cố định cạnh đối diện với cạnh đang kéo, giống cửa sổ Windows
        self.x = r["left"] + r["w0"] - self.w if "l" in zone else r["left"]
        self.y = r["top"] + r["h0"] - self.h if "t" in zone else r["top"]
        self.place()

    # -- thao tác chuột --
    def on_press(self, event):
        self.cancel_tip()
        zone = self.zone_at(event)
        if zone:
            self.resize = {"zone": zone, "x0": event.x_root, "y0": event.y_root,
                           "left": self.x, "top": self.y, "w0": self.w, "h0": self.h,
                           "zoom0": ui_zoom}
            self.default_pos = False
        else:
            self.drag = (event.x_root - self.x, event.y_root - self.y)

    def on_motion(self, event):
        if self.resize:
            self.do_resize(event)
            return
        if not self.drag:
            return
        self.default_pos = False
        self.x = event.x_root - self.drag[0]
        self.y = event.y_root - self.drag[1]
        self.root.geometry(f"+{self.x}+{self.y}")

    def on_release(self, event):
        global bar_pos
        if self.resize:
            self.resize = None
            bar_pos = [self.x, self.y]
            save_config()
        elif self.drag and not self.default_pos:
            bar_pos = [self.x, self.y]
            save_config()
        self.drag = None

    def on_menu(self, event):
        self.cancel_tip()
        self.fmenu.open(event.x_root, event.y_root, self.menu_items())

    def poll_tray(self):
        """Icon khay vừa bị chuột phải (báo từ luồng pystray) -> mở menu tại con trỏ."""
        if tray_menu_event.is_set():
            tray_menu_event.clear()
            pt = wt.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            self.cancel_tip()
            self.fmenu.open(pt.x, pt.y, self.menu_items())
        if not stop_event.is_set():
            self.root.after(120, self.poll_tray)

    # -- nội dung menu chuột phải --
    def menu_items(self):
        with lock:
            snapshot = {n: dict(i) for n, i in devices.items()}
            pin = pinned_name
        pct = int(round(ui_zoom * 100))
        size_items = [
            {"text": "Phóng to", "icon": "zoom_in", "action": lambda: self.zoom(ZOOM_STEP)},
            {"text": "Thu nhỏ", "icon": "zoom_out", "action": lambda: self.zoom(-ZOOM_STEP)},
            "sep",
        ] + [{"text": f"{p}%" + ("  (mặc định)" if p == 100 else ""), "checked": pct == p,
              "action": (lambda v=p: self.zoom_to(v / 100))} for p in (50, 75, 100, 125, 150, 200)]
        tray_items = [{"text": "Tự động (pin thấp nhất)", "checked": pin is None,
                       "action": lambda: self.pin_tray(None)}]
        for name, info in sorted(snapshot.items()):
            note = "" if info["connected"] else " (ngủ)"
            tray_items.append({"text": f"{name}: {info['level']}%{note}", "checked": pin == name,
                               "action": (lambda n=name: self.pin_tray(n))})
        return [
            {"text": "Hiện thanh pin trên màn hình", "checked": show_overlay,
             "action": self.toggle_overlay},
            {"text": f"Kích thước thanh pin ({pct}%)", "icon": "zoom", "submenu": size_items},
            {"text": "Đưa thanh pin về góc dưới bên phải", "icon": "corner",
             "action": self.reset_position},
            {"text": "Thiết bị hiện số trên icon khay", "icon": "battery", "submenu": tray_items,
             "enabled": bool(snapshot)},
            "sep",
            {"text": "Làm mới ngay", "icon": "refresh", "action": refresh_event.set},
            {"text": "Khởi động cùng Windows", "checked": autostart_enabled(),
             "action": self.toggle_autostart},
            "sep",
            {"text": "Thoát", "icon": "power", "action": self.quit},
        ]

    def toggle_overlay(self):
        global show_overlay
        show_overlay = not show_overlay
        save_config()
        self.sync_visibility()

    def reset_position(self):
        global bar_pos
        bar_pos = None
        save_config()
        self.default_pos = True
        self.place()

    def pin_tray(self, name):
        global pinned_name
        with lock:
            pinned_name = name
        save_config()
        if tray_icon is not None:
            update_icon(tray_icon)

    def toggle_autostart(self):
        on = not autostart_enabled()
        if not set_autostart(on) and tray_icon is not None:
            try:
                tray_icon.notify("Không ghi được cài đặt khởi động cùng Windows.", "Pin Report")
            except Exception:
                pass

    def quit(self):
        stop_event.set()
        refresh_event.set()

    # -- chú thích khi rê chuột --
    TIP_DELAY_MS = 700     # giữ chuột yên trên một thiết bị bấy nhiêu mili giây thì hiện tên

    def schedule_tip(self, event=None):
        self.cancel_tip()
        self.hover_idx = self.device_at(event) if event is not None else None
        if self.hover_idx is not None:
            self.tip_job = self.root.after(self.TIP_DELAY_MS, self.open_tip)

    def cancel_tip(self, event=None):
        if self.tip_job:
            try:
                self.root.after_cancel(self.tip_job)
            except Exception:
                pass
            self.tip_job = None
        if self.tip:
            try:
                self.tip.destroy()
            except Exception:
                pass
            self.tip = None

    def open_tip(self):
        self.tip_job = None
        idx = self.hover_idx
        if (self.tip or self.drag or self.resize or self.fmenu.levels
                or idx is None or idx >= len(self.details)):
            return
        name, note = self.details[idx]
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        box = tk.Frame(tip, bg="#2a2d3a", padx=10, pady=6)
        box.pack()
        tk.Label(box, text=name, bg="#2a2d3a", fg="#eef0f6", anchor="w",
                 font=("Segoe UI", 11, "bold")).pack(fill="x")
        tk.Label(box, text=note, bg="#2a2d3a", fg="#aab0c4", anchor="w",
                 font=("Segoe UI", 10)).pack(fill="x")
        tip.update_idletasks()
        tw, th = tip.winfo_width(), tip.winfo_height()
        x0, x1 = self.spans[idx]
        x = self.x + (x0 + x1) // 2 - tw // 2          # căn giữa phía trên thiết bị đang trỏ
        vl, vt, vr, vb = virtual_screen(self.root)
        x = max(vl, min(x, vr - tw))
        y = self.y - th - 8
        if y < vt:
            y = self.y + self.h + 8
        tip.geometry(f"+{x}+{y}")
        self.tip = tip

    # -- vị trí --
    def place(self):
        left, top, right, bottom = work_area(self.root)
        if self.default_pos:
            self.x = right - self.w - self.MARGIN
            self.y = bottom - self.h - self.MARGIN
        else:
            vl, vt, vr, vb = virtual_screen(self.root)
            self.x = max(vl, min(self.x, vr - self.w))
            self.y = max(vt, min(self.y, vb - self.h))
        self.root.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")

    # -- cập nhật hình --
    def refresh_image(self, reposition=True):
        with lock:
            snapshot = {n: dict(i) for n, i in devices.items()}
        rows = []
        for name, info in snapshot.items():
            rows.append((detect_type(name), info["level"], device_state(info), name))
        rows.sort(key=lambda t: (TYPE_ORDER.index(t[0]), t[3]))

        items = [(k, lvl, st) for k, lvl, st, _ in rows]
        scale = self.dpi_scale * ui_zoom
        sig = (tuple(items), round(scale, 3))
        self.details = [(n, f"{lvl}%{STATE_NOTES[st]}") for _, lvl, st, n in rows]
        if sig == self.signature:
            return
        self.signature = sig
        img, self.spans = render_bar(items, scale)
        self.photo = ImageTk.PhotoImage(img)
        self.label.configure(image=self.photo)
        self.w, self.h = img.size
        del img                      # ảnh PIL không cần nữa, Tk đã giữ bản riêng
        if reposition:
            self.place()
        if not getattr(self, "trim_job", None):      # gộp nhiều lần vẽ liên tiếp (khi kéo giãn) thành 1 lần dọn
            self.trim_job = self.root.after(1500, self._trim)

    def _trim(self):
        self.trim_job = None
        trim_memory()

    def tick(self):
        if stop_event.is_set():
            self.root.destroy()
            return
        if reset_pos_event.is_set():
            reset_pos_event.clear()
            self.default_pos = True
            self.place()
        self.sync_visibility()
        if self.visible:
            self.refresh_image()
        self.ticks = getattr(self, "ticks", 0) + 1
        if self.ticks % 15 == 0:     # định kỳ trả RAM lại cho Windows
            trim_memory()
        self.root.after(1000, self.tick)

    def sync_visibility(self):
        """Hiện / ẩn thanh pin theo cài đặt show_overlay."""
        if show_overlay and not self.visible:
            self.visible = True
            self.signature = None
            self.root.deiconify()
            self.refresh_image()
            self.root.update_idletasks()
            round_window_corners(self.root)
            self.root.attributes("-topmost", True)
        elif not show_overlay and self.visible:
            self.visible = False
            self.cancel_tip()
            self.root.withdraw()


# ---------- Menu icon khay ----------
def make_pin_action(name):
    def action(icon, item):
        global pinned_name
        with lock:
            pinned_name = name
        save_config()
        update_icon(icon)
    return action


def make_is_pinned(name):
    def checked(item):
        return pinned_name == name
    return checked


def refresh_action(icon, item):
    refresh_event.set()


def toggle_overlay_action(icon, item):
    global show_overlay
    show_overlay = not show_overlay
    save_config()


def overlay_checked(item):
    return show_overlay


def reset_pos_action(icon, item):
    global bar_pos
    bar_pos = None
    save_config()
    reset_pos_event.set()


def zoom_in_action(icon, item):
    set_zoom(ui_zoom + ZOOM_STEP)


def zoom_out_action(icon, item):
    set_zoom(ui_zoom - ZOOM_STEP)


def zoom_reset_action(icon, item):
    set_zoom(1.0)


def zoom_title(item):
    return f"Kích thước thanh pin ({int(round(ui_zoom * 100))}%)"


def toggle_autostart_action(icon, item):
    set_autostart(not autostart_enabled())


def quit_action(icon, item):
    stop_event.set()
    refresh_event.set()
    icon.stop()


def build_items():
    with lock:
        snapshot = {n: dict(i) for n, i in devices.items()}
    items = []
    if tk is not None:
        items.append(Item("Hiện thanh pin trên màn hình", toggle_overlay_action, checked=overlay_checked))
        items.append(Item(zoom_title, Menu(
            Item("Phóng to", zoom_in_action),
            Item("Thu nhỏ", zoom_out_action),
            Item("Mặc định (100%)", zoom_reset_action),
        )))
        items.append(Item("Đưa thanh pin về góc dưới bên phải", reset_pos_action))
        items.append(Menu.SEPARATOR)
    if not snapshot:
        items.append(Item("Chưa thấy thiết bị nào có thông tin pin", None, enabled=False))
    else:
        items.append(Item("Chọn thiết bị hiện số trên icon khay:", None, enabled=False))
        items.append(Item("Tự động (hiện pin thấp nhất)", make_pin_action(None),
                          checked=make_is_pinned(None), radio=True))
        for name, info in sorted(snapshot.items()):
            note = "" if info["connected"] else " (không kết nối)"
            items.append(Item(f"{name}: {info['level']}%{note}", make_pin_action(name),
                              checked=make_is_pinned(name), radio=True))
    items.append(Menu.SEPARATOR)
    items.append(Item("Làm mới ngay", refresh_action))
    items.append(Item("Khởi động cùng Windows", toggle_autostart_action,
                      checked=lambda item: autostart_enabled()))
    items.append(Item("Thoát", quit_action))
    return items


# ---------- Cập nhật icon khay ----------
def update_icon(icon):
    with lock:
        snapshot = {n: dict(i) for n, i in devices.items()}
        pin = pinned_name

    live = {n: i["level"] for n, i in snapshot.items() if i["connected"]}
    if not live:
        icon.icon = make_tray_icon(None)
        icon.title = "Không có thiết bị nào đang kết nối và báo pin"
    else:
        shown = live[pin] if pin in live else min(live.values())
        icon.icon = make_tray_icon(shown)
        title = " | ".join(
            f"{n}: {i['level']}%" + ("" if i["connected"] else " (ngủ)")
            for n, i in sorted(snapshot.items())
        )
        icon.title = title[:120]  # Windows giới hạn độ dài tooltip
    icon.update_menu()


def check_low_battery(icon):
    with lock:
        snapshot = {n: dict(i) for n, i in devices.items()}
    for name, info in snapshot.items():
        low = info["connected"] and not info["charging"] and info["level"] < LOW_BATTERY
        if low and name not in notified:
            notified.add(name)
            try:
                icon.notify(f"{name} còn {info['level']}% pin", "Pin yếu")
            except Exception:
                pass
        elif info["level"] >= LOW_BATTERY + 10:
            notified.discard(name)


def worker(icon):
    """Quét Bluetooth (PowerShell, chậm) khi có yêu cầu hoặc mỗi REFRESH_SECONDS;
    hỏi chuột / tay cầm 2.4GHz (nhanh) mỗi HID_REFRESH_SECONDS."""
    bt_cache = {}
    last_ps = 0.0
    loops = 0
    while not stop_event.is_set():
        full = refresh_event.is_set()
        refresh_event.clear()              # xóa TRƯỚC khi quét: thay đổi xảy ra lúc đang quét vẫn được quét lại
        try:
            bt = get_devices_native()      # nhanh (vài mili giây) nên quét mỗi vòng
        except Exception:
            bt = None
        if bt is None and (full or time.time() - last_ps >= REFRESH_SECONDS):
            bt = get_devices()             # dự phòng: cách cũ bằng PowerShell
            last_ps = time.time()
        if bt is not None:
            bt_cache = bt
        loops += 1
        full = full or loops % 6 == 1      # thỉnh thoảng làm mới icon + dọn RAM
        now = time.time()
        scan = dict(bt_cache)
        scan.update(scan_atk_mice(now))       # chuột ATK (2.4GHz)
        scan.update(scan_gamepads(now))       # tay cầm (2.4GHz)
        new = merge_scan(scan)
        with lock:
            changed = new != devices
            if changed:
                devices.clear()
                devices.update(new)
        if changed or full:
            update_icon(icon)
            check_low_battery(icon)
        del scan, new
        if full:
            trim_memory()
        refresh_event.wait(HID_REFRESH_SECONDS)


def request_rescan():
    """Quét ngay, rồi quét lại vài lần nữa vì số pin thường đến chậm vài giây."""
    refresh_event.set()
    for delay in RESCAN_AFTER_CHANGE:
        t = threading.Timer(delay, refresh_event.set)
        t.daemon = True
        t.start()


def watcher():
    """Mỗi FAST_CHECK_SECONDS kiểm tra nhanh xem có thiết bị nào cắm/rút/kết nối/ngắt không."""
    last = None
    while not stop_event.wait(FAST_CHECK_SECONDS):
        try:
            sig = device_signature()
        except Exception:
            sig = None
        if sig is None:
            continue
        if last is not None and sig != last:
            request_rescan()
        last = sig


def setup(icon):
    icon.visible = True
    threading.Thread(target=worker, args=(icon,), daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()


def print_device_list():
    t0 = time.time()
    try:
        native = get_devices_native()
        print(f"Đọc trực tiếp ({(time.time() - t0) * 1000:.0f} ms):")
        for name, (level, conn) in sorted(native.items()):
            print(f"   {name}: {level}%  {'đang kết nối' if conn else 'KHÔNG kết nối'}")
        if not native:
            print("   (không có)")
    except Exception as exc:
        print("Đọc trực tiếp lỗi:", exc)
    t0 = time.time()
    ps = get_devices()
    print(f"\nPowerShell ({time.time() - t0:.1f} s):")
    for name, (level, conn) in sorted((ps or {}).items()):
        print(f"   {name}: {level}%  {'đang kết nối' if conn else 'KHÔNG kết nối'}")
    if not ps:
        print("   (không có)" if ps == {} else "   (lỗi)")
    print("\n2.4GHz:", {**scan_atk_mice(time.time()), **scan_gamepads(time.time())} or "(không có)")


def main():
    if sys.platform != "win32":
        print("Tool này chỉ chạy trên Windows.")
        return
    if "--list" in sys.argv:         # chẩn đoán: in ra mọi thiết bị đọc được pin rồi thoát
        print_device_list()
        return
    enable_dpi_awareness()
    load_config()
    if autostart_enabled():          # cập nhật đường dẫn nếu bạn đã chuyển file / đổi sang bản .exe
        set_autostart(True)
    global tray_icon
    icon = TrayIcon("Pin Report", make_tray_icon(None), "Đang quét pin...", Menu(build_items))
    tray_icon = icon
    icon.run_detached(setup)   # icon khay chạy ở luồng riêng

    if tk is None or ImageTk is None:
        print("Không có tkinter nên chỉ hiện icon ở khay hệ thống.")
        stop_event.wait()
        return

    bar = OverlayBar()
    bar.root.after(500, bar.tick)
    bar.root.mainloop()
    stop_event.set()
    try:
        icon.stop()
    except Exception:
        pass


if __name__ == "__main__":
    main()
