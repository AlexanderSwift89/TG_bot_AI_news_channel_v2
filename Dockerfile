FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md requirements.lock ./
COPY app ./app

# Roots the system store lacks -- Минцифры's НУЦ for platform-api2.max.ru and
# Sber -- go into the OS trust store, which is what Python's default SSL
# context reads. `app/certs/*.crt` may be empty on a checkout that has not
# fetched the root yet; the image still builds, and the service then keeps its
# (reported) unverified fallback until TLS_INSECURE_RETRY=false.
RUN if ls app/certs/*.crt >/dev/null 2>&1; then \
      cp app/certs/*.crt /usr/local/share/ca-certificates/ \
      && update-ca-certificates; \
    fi

# The lock pins every runtime dependency with hashes (uv.lock is the source,
# requirements.lock its export); the package itself is then installed without
# resolving, so two builds of one commit are the same image.
RUN pip install --no-cache-dir --require-hashes -r requirements.lock \
    && pip install --no-cache-dir --no-deps . \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).read()"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
