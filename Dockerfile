FROM python:3.14.5-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app
COPY requirements.txt requirements-lock.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip check \
    && groupadd --gid 10001 nuvly \
    && useradd --uid 10001 --gid 10001 --no-create-home nuvly \
    && mkdir -p /app/static /var/data/nuvly-media \
    && chown -R nuvly:nuvly /app /var/data/nuvly-media
COPY --chown=nuvly:nuvly app ./app
USER 10001:10001
EXPOSE 8000
# Trust only explicitly configured proxies. Do not log auth/payment query strings.
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips=${FORWARDED_ALLOW_IPS:-127.0.0.1} --timeout-graceful-shutdown 8 --no-access-log"]
