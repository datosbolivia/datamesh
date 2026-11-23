# ==============================================================================
# DataMesh SDK Sovereign Runtime (Python, DuckDB Analytical Engine & MCP Server)
# ==============================================================================
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATAMESH_SERVER_SANDBOX=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python SDK (includes cryptography, duckdb, pyyaml, pandas)
COPY bindings/python /app/bindings/python
COPY specificacion_knowledge.md README.md LICENSE /app/

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir /app/bindings/python

# Create unprivileged application user
RUN useradd -m -u 1000 datamesh && \
    mkdir -p /home/datamesh/.datamesh/cache && \
    chown -R datamesh:datamesh /home/datamesh

USER datamesh
EXPOSE 8000

CMD ["datamesh", "serve", "--host", "0.0.0.0", "--port", "8000"]
