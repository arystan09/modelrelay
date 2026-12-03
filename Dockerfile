FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RELAY_HOST=0.0.0.0 RELAY_PORT=8000 RELAY_DB=/data/relay.sqlite3

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 relay \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin relay \
    && install -d -o relay -g relay -m 0750 /data \
    && install -o relay -g relay -m 0640 /dev/null /data/.volume-initialized

COPY relay ./relay
COPY evaluation ./evaluation
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["python", "-m", "relay"]
CMD ["api"]
