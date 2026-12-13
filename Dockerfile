FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STATE_DB=/data/state.db \
    VAULT_PATH=/vault

WORKDIR /app
COPY pyproject.toml README.md ./
COPY nctasks ./nctasks
RUN pip install . && mkdir -p /data /vault

# Unraid default: nobody:users (99:100). Override with `user:` in compose or --user.
USER 99:100
VOLUME ["/data"]
ENTRYPOINT ["nctasks"]
