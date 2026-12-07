# Pull the base from the in-cluster Zot registry. Docker Hub anonymous pulls
# fail on clusters without internet egress (UNAUTHORIZED for library/python and friends).
# library/debian:bookworm-slim is mirrored; Python comes from Debian apt.
ARG REGISTRY_HOST=weaverai-registry.local
FROM ${REGISTRY_HOST}/library/debian:bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 \
      python3-pip \
      python3-venv \
      ca-certificates \
 && ln -sf /usr/bin/python3 /usr/bin/python \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

COPY . .

RUN useradd -u 1000 -m -d /home/app app && chown -R 1000:1000 /app
USER 1000

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
