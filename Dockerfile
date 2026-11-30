FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir fastapi==0.* "uvicorn[standard]" httpx "asyncssh[bcrypt]" pyyaml argon2-cffi apprise aiomqtt ansible-core
RUN ansible-galaxy collection install community.general -p /usr/share/ansible/collections 2>&1 | tail -1
COPY melli /app/melli
COPY scripts /app/scripts
COPY playbooks /app/playbooks
ENV PYTHONUNBUFFERED=1 MELLI_DATA=/data
VOLUME /data
CMD ["python", "-m", "melli.main"]
