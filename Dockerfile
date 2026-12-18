FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_PROGRESS_BAR=off \
    BOX_DB_PATH=/data/db.sqlite3 \
    BOX_BACKUP_DIR=/app/backups

WORKDIR /app

COPY requirements-nas.txt /app/requirements-nas.txt
RUN pip install --no-cache-dir --progress-bar off -i https://pypi.tuna.tsinghua.edu.cn/simple -r /app/requirements-nas.txt
COPY fonts/wqy-zenhei.ttc /usr/share/fonts/truetype/wqy/wqy-zenhei.ttc

COPY . /app
RUN mkdir -p /data /app/media /app/backups

EXPOSE 8008
ENTRYPOINT ["sh", "/app/entrypoint.sh"]
