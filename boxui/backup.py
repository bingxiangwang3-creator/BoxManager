import os
import re
import sqlite3
from datetime import datetime

from django.conf import settings


def backup_database(label):
    base_dir = getattr(settings, 'BOX_BACKUP_DIR', r'D:\backup\boxmanager-auto')
    os.makedirs(base_dir, exist_ok=True)
    safe_label = re.sub(r'[^A-Za-z0-9_.-]+', '_', label or 'backup')
    filename = safe_label + '-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.sqlite3'
    target = os.path.join(base_dir, filename)
    source_path = str(settings.DATABASES['default']['NAME'])
    source = sqlite3.connect(source_path)
    target_conn = sqlite3.connect(target)
    try:
        source.backup(target_conn)
    finally:
        target_conn.close()
        source.close()
    return target
