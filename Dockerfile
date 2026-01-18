FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY monitor.py /app/monitor.py

ENV STATE_DB_PATH=/data/apartments_seen.sqlite3

CMD ["python", "/app/monitor.py"]
