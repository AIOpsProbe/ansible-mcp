FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client sshpass \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ansible-core .

RUN useradd --create-home --shell /bin/bash ansible \
    && mkdir -p /app/playbooks /home/ansible/.ssh \
    && chown -R ansible:ansible /app /home/ansible/.ssh \
    && chmod 700 /home/ansible/.ssh

USER ansible

EXPOSE 8080
VOLUME ["/app/playbooks"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).status == 200 else 1)"

CMD ["python", "-m", "ansible_mcp"]
