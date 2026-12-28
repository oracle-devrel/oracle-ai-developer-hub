FROM node:22-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM ollama/ollama:latest AS ollama
FROM python:3.12-slim AS dependencies

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DEBIAN_FRONTEND=noninteractive \
    OLLAMA_HOST=http://localhost:11434 \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility

# Install system dependencies and tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    gnupg \
    build-essential \
    libxml2-dev \
    libxslt-dev \
    zstd \
    && rm -rf /var/lib/apt/lists/*

# The host supplies the NVIDIA runtime. Fetch model weights at startup, not
# while building the image (the build should not need a running model server).
COPY --from=ollama /usr/bin/ollama /usr/bin/ollama
COPY --from=ollama /usr/lib/ollama /usr/lib/ollama

WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

FROM dependencies AS runtime
# Copy application code and the built web UI
COPY . .
COPY --from=frontend-builder /frontend/dist ./frontend/dist

# Expose ports
EXPOSE 8000
EXPOSE 11434

# Model of the web UI and the A2A agents, pulled at startup; override with `docker run -e`
ENV DEFAULT_MODEL=gemma3:270m

# Create a startup script
RUN echo '#!/bin/bash\n\
# Start Ollama in background\n\
ollama serve & \n\
\n\
echo "Waiting for Ollama to be ready..."\n\
until curl -s http://localhost:11434/api/tags >/dev/null; do\n\
    sleep 2\n\
done\n\
echo "Ollama is ready."\n\
\n\
echo "Pulling models..."\n\
ollama pull gemma3:270m\n\
ollama pull "$DEFAULT_MODEL"\n\
\n\
echo "Starting Agentic RAG application..."\n\
python -m src.main\n\
' > /app/start.sh && chmod +x /app/start.sh

# Set entrypoint
ENTRYPOINT ["/app/start.sh"]
