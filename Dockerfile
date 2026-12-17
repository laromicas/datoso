FROM python:3.12-slim

RUN apt-get update && apt-get install -y \
    wget \
    curl \
    && rm -rf /var/lib/apt/lists/*

# venv outside /datoso, which compose mounts over
ENV PATH="/opt/venv/bin:$PATH"
RUN python -m venv /opt/venv \
    && pip install --upgrade pip \
    && pip install "datoso[all]"

# a .datosorc in the mounted /datoso is read as the local config
WORKDIR /datoso

ENTRYPOINT ["datoso"]
