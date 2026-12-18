"""
WSGI config for boxmanager project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/4.1/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'boxmanager.settings')

application = get_wsgi_application()

# On the NAS, keep the usblp device open from process start so the GB20 does
# not fall asleep and drop the first print request. Windows continues to use
# the BLE transport and does not touch /dev/usb/lp0.
if os.name != 'nt':
    try:
        from boxui import usb_printer  # noqa: F401
    except Exception:
        pass
