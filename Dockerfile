FROM python:3.12-slim

# smartmontools for h2i smart; the h2i script is installed with the package
RUN apt-get update \
    && apt-get install -y --no-install-recommends smartmontools \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY homelab2influx ./homelab2influx
RUN pip install --no-cache-dir .

ENV CONFIG_PATH=/config/config.yml \
    DATA_DIR=/data \
    PYTHONUNBUFFERED=1

VOLUME ["/data"]
CMD ["python", "-m", "homelab2influx", "run"]
