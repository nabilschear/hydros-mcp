FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTMCP_SHOW_SERVER_BANNER=false

WORKDIR /app
COPY pyproject.toml constraints.txt README.md ./
COPY src ./src
RUN pip install -c constraints.txt . \
    && useradd --create-home --uid 10001 app

USER app
# Cloud Run sends traffic to $PORT (8080 by default).
ENV MCP_TRANSPORT=http HOST=0.0.0.0 PORT=8080
EXPOSE 8080
CMD ["hydros-mcp"]
