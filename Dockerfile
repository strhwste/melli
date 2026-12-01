# The Melli agent for Linux, macOS and Windows, built here so Melli can install it over SSH (melli/agentinstall.py)
FROM golang:1.22-alpine AS agent
WORKDIR /src
COPY agent/go/ .
RUN for t in linux/amd64 linux/arm64 darwin/amd64 darwin/arm64 windows/amd64; do \
      os=${t%/*}; arch=${t#*/}; ext=""; fl="-s -w"; \
      if [ "$os" = windows ]; then ext=.exe; fl="-s -w -H=windowsgui"; fi; \
      CGO_ENABLED=0 GOOS=$os GOARCH=$arch go build -trimpath -ldflags "$fl" -o /out/melli-agent-$os-$arch$ext . || exit 1; \
    done

FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir fastapi==0.* "uvicorn[standard]" httpx "asyncssh[bcrypt]" pyyaml argon2-cffi apprise aiomqtt ansible-core
RUN ansible-galaxy collection install community.general -p /usr/share/ansible/collections 2>&1 | tail -1
COPY melli /app/melli
COPY scripts /app/scripts
COPY playbooks /app/playbooks
COPY --from=agent /out /app/agent/bin
ENV PYTHONUNBUFFERED=1 MELLI_DATA=/data
VOLUME /data
CMD ["python", "-m", "melli.main"]
