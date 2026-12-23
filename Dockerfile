FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    QT_QPA_PLATFORM=offscreen \
    CADPILOT_TRANSPORT=http \
    CADPILOT_MAX_WORKERS=2 \
    CADPILOT_TIMEOUT_SECONDS=30 \
    PORT=3000

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        freecad-python3 \
        python3 \
        python3-pip \
        python3-venv \
    && rm -rf /var/lib/apt/lists/*

# Create a non-root user for multi-tenant container hygiene.
RUN useradd --create-home --shell /bin/bash cadpilot

WORKDIR /app

# Create venv with --system-site-packages so FreeCAD system Python bindings remain accessible.
RUN python3 -m venv --system-site-packages /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt pyproject.toml README.md ./
COPY freecad_mcp ./freecad_mcp

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --no-deps .

RUN chown -R cadpilot:cadpilot /app
USER cadpilot

EXPOSE 3000

CMD ["python3", "-m", "freecad_mcp.main"]
