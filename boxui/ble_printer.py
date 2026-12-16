import asyncio
import threading

import qrcode
from PIL import Image, ImageDraw, ImageFont
from bleak import BleakClient, BleakScanner

SERVICE_UUID = '0000ae30-0000-1000-8000-00805f9b34fb'
WRITE_UUID = '0000ae01-0000-1000-8000-00805f9b34fb'
NOTIFY_UUID = '0000ae02-0000-1000-8000-00805f9b34fb'

_PRINT_LOCK = threading.Lock()


def _make_label(url, code, point=200, caption='扫码查看盒内元件'):
    # 标签纸实际为 40mm 宽 × 30mm 高（横向），不是竖向 30×40。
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
    code_font_path = r'C:\Windows\Fonts\msyhbd.ttc' if any(ord(ch) > 127 for ch in str(code)) else r'C:\Windows\Fonts\arialbd.ttf'
    code_font = ImageFont.truetype(code_font_path, code_h)
    text_font = ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc', text_size)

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
        code_font = ImageFont.truetype(code_font_path, code_h)
        code_bbox = draw.textbbox((0, 0), str(code), font=code_font)
        code_w, code_th = code_bbox[2] - code_bbox[0], code_bbox[3] - code_bbox[1]
    if label_text:
        while text_w > max_text_w and text_size > 7:
            text_size -= 1
            text_font = ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc', text_size)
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


def _make_rope_label(url, device_name, point=200):
    """绳用双联标签 PT5-25X38+40：25×38mm 主标签左右两半，下方 40mm 留白尾巴。"""
    scale = 8 if point == 200 else 12
    # 25mm 纸宽；300dpi 下取 288 点（24mm），同时满足 8 点字节对齐和 12 点步进。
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
    name_path = r'C:\Windows\Fonts\msyhbd.ttc'
    name_size = 18 if point == 200 else 27
    name_font = ImageFont.truetype(name_path, name_size)
    name_bbox = draw.textbbox((0, 0), name, font=name_font)
    name_w = name_bbox[2] - name_bbox[0]
    name_h = name_bbox[3] - name_bbox[1]
    while name_w > panel_w - 4 and name_size > 7:
        name_size -= 1
        name_font = ImageFont.truetype(name_path, name_size)
        name_bbox = draw.textbbox((0, 0), name, font=name_font)
        name_w = name_bbox[2] - name_bbox[0]
        name_h = name_bbox[3] - name_bbox[1]

    # 设备名称先画成横向小图，再整体竖起来；左右两半旋转方向相反。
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


def _compress_ble(img):
    rgba = img.convert('RGBA')
    w, h = rgba.size
    if w % 8:
        raise ValueError('bitmap width must be a multiple of 8')
    pixels = rgba.load()
    rows = []
    for y in range(h):
        bits = []
        for x in range(w):
            r, g, b, a = pixels[x, y]
            bits.append(1 if a and (r + g + b) / 3 < 200 else 0)
        rows.append(bits)

    out = bytearray()
    i = 0
    while i < h:
        run = 1
        while i + run < h and rows[i + run] == rows[i]:
            run += 1

        raw = bytearray()
        acc = 0
        bit = 7
        for b in rows[i]:
            acc = (b << bit) | acc
            bit -= 1
            if bit < 0:
                raw.append(acc)
                acc = 0
                bit = 7
        if bit != 7:
            raw.append(acc)

        left = 0
        while left < len(raw) and raw[left] == 0:
            left += 1
        right = 0
        if left < len(raw):
            while right < len(raw) - left and raw[len(raw) - 1 - right] == 0:
                right += 1
        if left >= len(raw):
            left = 0
            right = len(raw)

        out.extend([60, run & 255, (run >> 8) & 255, left & 255, right & 255])
        out.extend(raw[left:len(raw) - right])
        i += run
    return bytes(out)


async def _print_async(url, code, caption='扫码查看盒内元件', layout='normal', device_name=''):
    device = await BleakScanner.find_device_by_filter(
        lambda d, adv: bool(d.name and 'GB20' in d.name.upper()),
        timeout=8,
    )
    if device is None:
        raise RuntimeError('未找到 GB20，请确认打印机开机且手机璞趣小程序没有占用蓝牙')

    async with BleakClient(device, timeout=20) as client:
        events = asyncio.Queue()
        await client.start_notify(NOTIFY_UUID, lambda _, data: events.put_nowait(bytes(data)))

        # 读取设备详情，确定设备点阵（200 还是 300）。
        point = 200
        await client.write_gatt_char(WRITE_UUID, bytes([58, 90, 0, 0, 0, 0, 0, 90]), response=False)
        try:
            for _ in range(5):
                data = await asyncio.wait_for(events.get(), timeout=1.5)
                if len(data) >= 16 and data[0] == 58 and data[15] == 90:
                    point = 300 if (data[7] & 15) == 2 else 200
                    break
                if len(data) >= 8 and data[0] == 58 and data[7] == 90:
                    point = 300 if (data[7] & 15) == 2 else 200
                    break
        except asyncio.TimeoutError:
            pass

        # 读取设备状态，给打印前的状态同步留一点时间。
        await client.write_gatt_char(WRITE_UUID, bytes([58, 90, 0, 0, 0, 0, 0, 10]), response=False)
        await asyncio.sleep(0.5)
        while not events.empty():
            events.get_nowait()

        if layout == 'rope':
            img = _make_rope_label(url, device_name or code, point)
        else:
            img = _make_label(url, code, point, caption)
        compressed = _compress_ble(img)
        w, h = img.size
        point_step = 12 if point == 300 else 8
        header = bytes([
            58,
            w // point_step,
            h & 255,
            (h >> 8) & 255,
            len(compressed) & 255,
            (len(compressed) >> 8) & 255,
            (len(compressed) >> 16) & 255,
            6 if point == 300 else 5,
        ])
        await client.write_gatt_char(WRITE_UUID, header, response=False)
        await asyncio.sleep(0.01)

        chunk_size = 180
        for start in range(0, len(compressed), chunk_size):
            await client.write_gatt_char(
                WRITE_UUID,
                compressed[start:start + chunk_size],
                response=False,
            )
            await asyncio.sleep(0.02)

        await asyncio.sleep(1.0)


def print_label(url, code, caption='扫码查看盒内元件', layout='normal', device_name=''):
    with _PRINT_LOCK:
        return asyncio.run(_print_async(url, code, caption, layout, device_name))
