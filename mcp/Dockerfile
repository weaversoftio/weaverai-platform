FROM python:3.11-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN pip install --no-cache-dir hatchling 2>/dev/null || true
RUN pip install --no-cache-dir -e .

COPY src/ src/

ENV PYTHONUNBUFFERED=1 \
    HOME=/home/agent \
    WORKSPACE_ROOT=/workspace

RUN useradd -u 1000 -m -d /home/agent agent \
    && mkdir -p /workspace \
    && chown -R agent:agent /home/agent /workspace /app

USER agent

EXPOSE 8080

CMD ["python", "-m", "waip_mcp"]
