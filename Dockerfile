# WorkBuddy Multi-Account Reverse Proxy Gateway
FROM python:3.11-alpine

# 版本注入：CI 传 WB_VERSION（VERSION 文件内容）与 WB_BUILD_SHA（提交
# 哈希），以 WB_IMAGE_VERSION 记镜像自带版本（更新包最低镜像版本比对
# 用）；当前运行版本读镜像内 VERSION 文件，容器内原地更新覆盖它即可。
# 本地 docker build 不传时 WB_IMAGE_VERSION 为空，SHA 为空。
ARG WB_VERSION=""
ARG WB_BUILD_SHA=""
LABEL org.opencontainers.image.title="workbuddy2api-plus" \
      org.opencontainers.image.version="${WB_VERSION}" \
      org.opencontainers.image.revision="${WB_BUILD_SHA}" \
      org.opencontainers.image.source="https://github.com/workroom2008/workbuddy2api-plus"

# Set environment
ENV PYTHONUNBUFFERED=1     HOST=0.0.0.0     PORT=8788     API_KEY=     TZ=Asia/Shanghai     WB_IMAGE_VERSION=${WB_VERSION}     WB_BUILD_SHA=${WB_BUILD_SHA}

WORKDIR /app

# Alpine timezone & certs
RUN apk add --no-cache tzdata ca-certificates &&     cp /usr/share/zoneinfo/${TZ} /etc/localtime &&     echo "${TZ}" > /etc/timezone

# Copy application files (Zero external pip dependencies needed)
COPY wb_*.py dashboard.html VERSION ./

# Create data directories
RUN mkdir -p /app/accounts /app/usage

# Volume persistence for credentials and usage logs
VOLUME ["/app/accounts", "/app/usage"]

EXPOSE 8788

# Health probe for docker / orchestrators: /health always answers 200 and
# only exposes account identity to an authorised caller. The URL follows
# PORT so a remapped container still reports healthy.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8788'), timeout=3)" || exit 1

# Launch the proxy in the project's LAN mode: --lan listens on every interface
# and forces an api key (generated once, persisted in ./accounts/settings.json
# and printed in the startup log). Without it the container published port 8788
# to the network while key checking stayed off.
# No --port on purpose: the gateway already reads PORT from the environment
# (default 8788), and the exec form cannot expand a variable. Keeping the exec
# form leaves python as PID 1, so `docker stop` still delivers SIGTERM.
CMD ["python", "-m", "wb_proxy", "--host", "0.0.0.0", "--lan"]
