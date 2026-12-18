"""Linux USB printing for PUQU/GB20 label printers.

The PUQU/GB20 printer exposes a USB printer interface at VID 8888 PID 0026 and
also a kernel usblp node (/dev/usb/lp0) on the NAS.  The protocol is the same
3A/5A bitmap framing used by the puqu-label-printer-linux driver:

    header: 3A width_mm height_le16 payload_len_le24 0x15
    bitmap: 1bpp, MSB-first, each row byte-aligned, black = 1

This module deliberately uses the kernel usblp device instead of detaching the
interface with pyusb.  Repeated pyusb detach/claim cycles can make the printer
drop off the USB bus.
"""
import glob
import os
import select
import threading
import time

import qrcode
from PIL import Image, ImageDraw, ImageFont

PRINTER_NAME = 'GB20 USB'
DPI = 200
HEAD_MM = 24.0
_PRINT_LOCK = threading.Lock()
# Status frames are 63 bytes and are available passively on the same usblp fd.
# Only 0x01 is observed as busy; the other known states are ready.
_STATUS_FRAME_LEN = 63
_READY_STATES = {0x02, 0x03, 0x04, 0x31}


class _PrinterLink:
    """Long-lived usblp connection with a passive status reader.

    Opening/closing usblp around each click leaves the GB20 free to go to
    sleep; the first print after that wakes the mechanism but is silently
    dropped.  Keeping the device open and draining its status stream mirrors
    the Linux repo's ``puqud`` daemon and keeps the printer in a printable
    state.  Status frames are 63 bytes and are available without sending any
    command; we never send the 0x0A status request that can make the printer
    roll paper back.
    """

    def __init__(self):
        self._fd = None
        self._device = None
        self._state = None
        self._buffer = b''
        self._io_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._reader_loop, name='gb20-status', daemon=True)
        self._thread.start()

    def _open_locked(self, device):
        fd = os.open(device, os.O_RDWR)
        self._fd = fd
        self._device = device
        self._buffer = b''
        with self._state_lock:
            self._state = None

    def _close_locked(self):
        fd, self._fd = self._fd, None
        self._device = None
        self._buffer = b''
        with self._state_lock:
            self._state = None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _apply_bytes(self, chunk):
        self._buffer += chunk
        while len(self._buffer) >= _STATUS_FRAME_LEN:
            frame, self._buffer = self._buffer[:_STATUS_FRAME_LEN], self._buffer[_STATUS_FRAME_LEN:]
            if len(frame) > 2:
                with self._state_lock:
                    self._state = frame[2]

    def _reader_loop(self):
        while not self._stop.is_set():
            fd = self._fd
            if fd is None:
                try:
                    device = _device_path()
                    with self._io_lock:
                        if self._fd is None:
                            self._open_locked(device)
                except Exception:
                    time.sleep(0.5)
                    continue
                continue
            try:
                readable, _, _ = select.select([fd], [], [], 0.25)
            except (OSError, ValueError):
                with self._io_lock:
                    self._close_locked()
                continue
            if not readable:
                continue
            try:
                chunk = os.read(fd, 4096)
            except (OSError, ValueError):
                with self._io_lock:
                    self._close_locked()
                time.sleep(0.5)
                continue
            if chunk:
                self._apply_bytes(chunk)
            time.sleep(0.01)

    def current_state(self):
        with self._state_lock:
            return self._state

    def wait_ready(self, timeout=6.0, stable=1.0):
        """Wait for a stable ready state; return False if none was observed."""
        deadline = time.monotonic() + timeout
        ready_since = None
        while time.monotonic() < deadline:
            if self.current_state() in _READY_STATES:
                if ready_since is None:
                    ready_since = time.monotonic()
                elif time.monotonic() - ready_since >= stable:
                    return True
            else:
                ready_since = None
            time.sleep(0.05)
        return False

    def send(self, data):
        deadline = time.monotonic() + 6.0
        while self._fd is None:
            if time.monotonic() >= deadline:
                raise RuntimeError('USB 打印机尚未连接')
            time.sleep(0.1)
        try:
            with self._io_lock:
                fd = self._fd
                if fd is None:
                    raise RuntimeError('USB 打印机连接已断开')
                _write_all(fd, data[:8])
                time.sleep(0.02)
                offset = 8
                while offset < len(data):
                    _write_all(fd, data[offset:offset + 384])
                    offset += 384
                    time.sleep(0.008)
        except OSError:
            with self._io_lock:
                self._close_locked()
            raise


def _head_mm():
    try:
        value = float(os.environ.get('BOX_PRINTER_HEAD_MM', HEAD_MM))
    except (TypeError, ValueError):
        value = HEAD_MM
    return max(8.0, value)


def _font_path(kind):
    override = os.environ.get({
        'bold-cjk': 'BOX_LABEL_FONT_BOLD',
        'bold-latin': 'BOX_LABEL_FONT_BOLD',
        'regular-cjk': 'BOX_LABEL_FONT_REGULAR',
    }.get(kind, ''))
    if override and os.path.exists(override):
        return override

    if os.name == 'nt':
        windows = {
            'bold-cjk': r'C:\Windows\Fonts\msyhbd.ttc',
            'bold-latin': r'C:\Windows\Fonts\arialbd.ttf',
            'regular-cjk': r'C:\Windows\Fonts\msyh.ttc',
        }
        candidates = [windows.get(kind), r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\arial.ttf']
    else:
        candidates = {
            'bold-cjk': [
                '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc',
                '/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc',
                '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
            ],
            'bold-latin': [
                '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
                '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc',
                '/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc',
                '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
            ],
            'regular-cjk': [
                '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                '/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc',
                '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
            ],
        }.get(kind, [])
        candidates += glob.glob('/usr/share/fonts/**/*CJK*', recursive=True)
        candidates += glob.glob('/usr/share/fonts/**/*DejaVuSans*', recursive=True)

    for path in candidates:
        if path and os.path.exists(path):
            return path
    raise RuntimeError('找不到标签打印字体，请安装 fonts-wqy-zenhei/fonts-noto-cjk 或设置 BOX_LABEL_FONT_BOLD/BOX_LABEL_FONT_REGULAR')


def make_label(url, code, point=200, caption='扫码查看盒内元件'):
    """Create the normal 40x30mm landscape label image (then fitted by USB)."""
    base = 160 if point == 200 else 240
    width = int(round(base * 2))
    height = int(round(base * 1.5))
    img = Image.new('RGB', (width, height), 'white')
    draw = ImageDraw.Draw(img)

    margin = max(6, int(base * 0.04))
    side_margin = max(8, int(base * 0.05))
    label_text = caption or ''
    code_h = max(18, int(base * 0.17))
    text_size = max(9, int(base * 0.07))
    cjk_code = any(ord(ch) > 127 for ch in str(code))
    code_font = ImageFont.truetype(
        _font_path('bold-cjk' if cjk_code else 'bold-latin'),
        code_h,
    )
    text_font = ImageFont.truetype(_font_path('regular-cjk'), text_size)

    code_bbox = draw.textbbox((0, 0), code, font=code_font)
    code_w, code_th = code_bbox[2] - code_bbox[0], code_bbox[3] - code_bbox[1]
    if label_text:
        text_bbox = draw.textbbox((0, 0), label_text, font=text_font)
        text_w, text_h = text_bbox[2] - text_bbox[0], text_bbox[3] - text_bbox[1]
    else:
        text_bbox = (0, 0, 0, 0)
        text_w, text_h = 0, 0

    max_text_w = width - 2 * side_margin
    while code_w > max_text_w and code_h > 10:
        code_h -= 1
        code_font = ImageFont.truetype(
            _font_path('bold-cjk' if cjk_code else 'bold-latin'),
            code_h,
        )
        code_bbox = draw.textbbox((0, 0), str(code), font=code_font)
        code_w, code_th = code_bbox[2] - code_bbox[0], code_bbox[3] - code_bbox[1]
    if label_text:
        while text_w > max_text_w and text_size > 7:
            text_size -= 1
            text_font = ImageFont.truetype(_font_path('regular-cjk'), text_size)
            text_bbox = draw.textbbox((0, 0), label_text, font=text_font)
            text_w, text_h = text_bbox[2] - text_bbox[0], text_bbox[3] - text_bbox[1]

    code_gap = max(2, int(base * 0.0125))
    text_gap = max(2, int(base * 0.0125)) if label_text else 0
    qr_size = min(
        width - 2 * side_margin,
        height - code_h - code_gap - text_h - text_gap - 2 * margin,
        int(height * 0.70),
    )
    qr_size = max(72, int(qr_size))
    content_h = code_h + code_gap + qr_size + text_gap + text_h
    top_margin = max(margin, (height - content_h) // 2)

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        border=1,
        box_size=1,
    )
    qr.add_data(url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color='black', back_color='white').convert('RGB')
    qr_img = qr_img.resize((qr_size, qr_size), Image.Resampling.NEAREST)

    code_top = top_margin + max(0, (code_h - code_th) // 2)
    draw.text(
        ((width - code_w) // 2 - code_bbox[0], code_top - code_bbox[1]),
        code,
        fill='black',
        font=code_font,
    )

    qr_y = top_margin + code_h + code_gap
    img.paste(qr_img, ((width - qr_size) // 2, qr_y))

    if label_text:
        text_y = qr_y + qr_size + text_gap
        draw.text(
            ((width - text_w) // 2 - text_bbox[0], text_y - text_bbox[1]),
            label_text,
            fill='black',
            font=text_font,
        )
    return img


def make_rope_label(url, device_name, point=200):
    """Create the PT5 25x38+40 double rope label image."""
    scale = 8 if point == 200 else 12
    # 25mm paper width; 300dpi uses 288 dots (24mm, byte/12-dot aligned).
    width = 200 if point == 200 else 288
    main_h = 38 * scale
    tail_h = 40 * scale
    height = main_h + tail_h
    img = Image.new('RGB', (width, height), 'white')
    draw = ImageDraw.Draw(img)

    margin = 4 if point == 200 else 6
    gap = 4 if point == 200 else 6
    panel_w = (width - 2 * margin - gap) // 2
    name = str(device_name or '')
    name_size = 18 if point == 200 else 27
    name_font = ImageFont.truetype(_font_path('bold-cjk'), name_size)
    name_bbox = draw.textbbox((0, 0), name, font=name_font)
    name_w = name_bbox[2] - name_bbox[0]
    name_h = name_bbox[3] - name_bbox[1]
    while name_w > panel_w - 4 and name_size > 7:
        name_size -= 1
        name_font = ImageFont.truetype(_font_path('bold-cjk'), name_size)
        name_bbox = draw.textbbox((0, 0), name, font=name_font)
        name_w = name_bbox[2] - name_bbox[0]
        name_h = name_bbox[3] - name_bbox[1]

    # Draw the device name horizontally, then rotate it for the two panels.
    name_img = Image.new('RGB', (name_w, name_h), 'white')
    name_draw = ImageDraw.Draw(name_img)
    name_draw.text((-name_bbox[0], -name_bbox[1]), name, fill='black', font=name_font)
    name_left = name_img.rotate(-90, expand=True)
    name_right = name_img.rotate(90, expand=True)

    qr_size = min(panel_w - 4, main_h - 2 * margin - 4 - name_w)
    qr_size = max(64, int(qr_size))
    group_h = qr_size + 4 + name_w
    qr_y = margin + max(0, (main_h - 2 * margin - group_h) // 2)

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        border=1,
        box_size=1,
    )
    qr.add_data(url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color='black', back_color='white').convert('RGB')
    qr_img = qr_img.resize((qr_size, qr_size), Image.Resampling.NEAREST)

    for panel_x, rotated_name in ((margin, name_left), (margin + panel_w + gap, name_right)):
        panel = Image.new('RGB', (panel_w, main_h), 'white')
        panel.paste(qr_img, ((panel_w - qr_size) // 2, qr_y))
        panel.paste(rotated_name, ((panel_w - rotated_name.width) // 2, qr_y + qr_size + 4))
        img.paste(panel, (panel_x, 0))
    return img


def _fit_to_head(img, layout):
    """Fit rope labels into the printer's 24mm printable head.

    Normal component-box labels remain at their original 40x30mm size.
    Rope labels are 25mm wide, so their 0.5mm outer margins are cropped while
    the 78mm length (including the 40mm tail) stays intact.
    """
    if layout == 'normal':
        return img

    # The PUQU protocol's 200dpi convention is 8 pixels per millimetre, so
    # 24mm is the 192-pixel print head used by the Linux driver.
    head_px = int(round(_head_mm() * 8))
    head_px = max(8, head_px - (head_px % 8))

    if img.width > head_px:
        left = (img.width - head_px) // 2
        return img.crop((left, 0, left + head_px, img.height))
    if img.width < head_px:
        canvas = Image.new('RGB', (head_px, img.height), 'white')
        canvas.paste(img, ((head_px - img.width) // 2, 0))
        return canvas
    return img


def _to_rows(img):
    gray = img.convert('L')
    width, height = gray.size
    row_bytes = (width + 7) // 8
    pixels = gray.load()
    rows = []
    for y in range(height):
        row = bytearray(row_bytes)
        for x in range(width):
            if pixels[x, y] < 128:
                row[x // 8] |= 0x80 >> (x % 8)
        rows.append(bytes(row))
    return rows, width, row_bytes


def _build_frame(rows, width_px):
    if not rows:
        raise ValueError('empty label image')
    # Protocol convention: 200dpi is 8 dots/mm.
    width_mm = max(1, int(round(width_px / 8.0)))
    payload = b''.join(rows)
    height = len(rows)
    header = bytes([
        0x3A,
        width_mm & 0xFF,
        height & 0xFF,
        (height >> 8) & 0xFF,
        len(payload) & 0xFF,
        (len(payload) >> 8) & 0xFF,
        (len(payload) >> 16) & 0xFF,
        0x15,
    ])
    return header + payload


def _device_path():
    configured = os.environ.get('BOX_PRINTER_DEVICE')
    if configured:
        if os.path.exists(configured):
            return configured
        raise RuntimeError(f'找不到 USB 打印机设备 {configured}')

    candidates = ['/dev/usb/lp0']
    candidates += sorted(glob.glob('/dev/usb/lp*'))
    for path in candidates:
        if os.path.exists(path):
            return path
    raise RuntimeError('找不到 USB 打印机设备 /dev/usb/lp0，请确认 GB20 已连接并被 NAS 识别')


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError('USB 打印写入失败')
        view = view[written:]


def _send_frame(data):
    link = _LINK
    if link is None:
        raise RuntimeError('USB 打印机连接尚未初始化')
    # The GB20 silently discards a print frame while it is still busy
    # finishing the previous label or positioning paper.  The long-lived
    # link drains status continuously; wait for a stable ready state before
    # sending and let the machine settle again after the frame.
    link.wait_ready(timeout=6.0, stable=1.0)
    link.send(data)
    link.wait_ready(timeout=8.0, stable=1.2)


def print_label(url, code, caption='扫码查看盒内元件', layout='normal', device_name=''):
    if layout not in ('normal', 'rope'):
        raise ValueError('不支持的标签类型')
    with _PRINT_LOCK:
        if layout == 'rope':
            img = make_rope_label(url, device_name or code, 200)
        else:
            img = make_label(url, code, 200, caption)
        img = _fit_to_head(img, layout)
        rows, width_px, _ = _to_rows(img)
        data = _build_frame(rows, width_px)
        _send_frame(data)
        return len(data)


# Keep the usblp device open and its status stream drained while the web app
# is running.  This mirrors puqud and prevents the first print after an idle
# period from being dropped by the GB20 while it wakes/positions the paper.
if os.name != 'nt':
    _LINK = _PrinterLink()
else:
    _LINK = None
