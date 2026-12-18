"""Select the label printer transport for this deployment.

- Windows (the original desktop app): GB20 BLE via bleak.
- Linux (NAS/Docker): GB20 USB through the kernel usblp device.

Set BOX_PRINT_TRANSPORT=usb or ble to override the auto-detection.
"""
import os

_transport = os.environ.get('BOX_PRINT_TRANSPORT')
if not _transport:
    _transport = 'ble' if os.name == 'nt' else 'usb'
_transport = _transport.strip().lower()

if _transport == 'usb':
    from .usb_printer import print_label, PRINTER_NAME
else:
    from .ble_printer import print_label
    PRINTER_NAME = 'GB20 BLE'
