# X-TG Bot 单容器镜像
# 构建：docker build -t x-tg-bot:latest .
# 运行：见 install.sh 或 README.md

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    INTERNAL_PORT=8080 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8

WORKDIR /app

# curl 用于容器健康检查，tzdata 用于正确显示本地时间
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# 数据目录：SQLite、上传文件、日志、自动生成的签名密钥
RUN mkdir -p /data/uploads /data/logs
VOLUME ["/data"]

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${INTERNAL_PORT}/api/health" || exit 1

# 容器内固定监听 8080；宿主机映射端口由 install.sh 或 docker run -p 决定
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${INTERNAL_PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
