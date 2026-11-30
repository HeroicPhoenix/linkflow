FROM crpi-v2fmzydhnzmlpzjc.cn-shanghai.personal.cr.aliyuncs.com/machenkai/node:24.14-alpine AS frontend-build
WORKDIR /build/frontend
COPY frontend/package*.json ./
ARG NPM_REGISTRY=https://registry.npmjs.org
RUN --mount=type=cache,target=/root/.npm npm ci --registry=${NPM_REGISTRY} --fetch-timeout=30000 --fetch-retries=2
COPY frontend/ ./
RUN npm run build

FROM crpi-v2fmzydhnzmlpzjc.cn-shanghai.personal.cr.aliyuncs.com/machenkai/python:3.13.17-slim-trixie-amd64 AS runtime
ARG DEBIAN_MIRROR=https://mirrors.aliyun.com
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 NGINX_INTERNAL=true DATA_DIR=/app/data
RUN find /etc/apt -type f \( -name '*.list' -o -name '*.sources' \) \
      -exec sed -i \
        -e "s|https\?://security.debian.org|${DEBIAN_MIRROR}|g" \
        -e "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" {} + \
    && apt-get -o APT::Update::Error-Mode=any -o Acquire::Retries=3 \
       -o Acquire::https::Timeout=30 update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends nginx supervisor \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/default \
    && mkdir -p /app/data /tmp/nginx /tmp/supervisor
WORKDIR /app
COPY requirements.txt ./
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY backend/ ./backend/
COPY alembic.ini LICENSE NOTICE ./
COPY --from=frontend-build /build/frontend/dist/ /app/static/
COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY deploy/supervisord.conf /etc/supervisord.conf
COPY deploy/start.py deploy/supervisor-exit.py deploy/healthcheck.py /app/deploy/
ENV LOG_DIR=/app/logs
RUN mkdir -p /app/logs
USER root
EXPOSE 8080
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=20s --start-period=40s --retries=3 \
  CMD ["python", "/app/deploy/healthcheck.py"]
CMD ["python", "-m", "deploy.start"]
