FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m munchy && mkdir /data && chown munchy /data
COPY assets/ assets/
COPY scripts/ scripts/
COPY munchy.py editor.py server.py ./
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data
USER munchy
CMD ["python", "server.py"]
