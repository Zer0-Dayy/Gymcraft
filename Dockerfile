FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/Zer0-Dayy/Gymcraft"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 GYMCRAFT_DB=/data/gymcraft.sqlite3 \
    GYMCRAFT_REQUIRE_LOGIN=1 GYMCRAFT_SECURE_COOKIE=1

WORKDIR /app
COPY requirements.txt .
RUN --mount=type=secret,id=pypi_ca,target=/run/secrets/pypi_ca \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt; if [ -r /run/secrets/pypi_ca ]; then PIP_CERT=/run/secrets/pypi_ca; fi; \
    PIP_CERT="$PIP_CERT" pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 gymcraft \
    && useradd --uid 10001 --gid gymcraft --no-create-home gymcraft \
    && install -d -m 0750 -o gymcraft -g gymcraft /data

COPY --chown=gymcraft:gymcraft gymcraft ./gymcraft
COPY docker-entrypoint.sh /usr/local/bin/gymcraft-entrypoint
RUN chmod 755 /usr/local/bin/gymcraft-entrypoint && chmod -R u+rX /app/gymcraft

EXPOSE 3004
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=4s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:3004/health', timeout=3).close()"]
ENTRYPOINT ["gymcraft-entrypoint"]
CMD ["gunicorn", "--bind", "0.0.0.0:3004", "--threads", "4", "gymcraft:create_app()"]
