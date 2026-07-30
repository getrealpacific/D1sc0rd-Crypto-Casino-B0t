# ── Base image ─────────────────────────────────────────────────────────────────
FROM python:3.12-slim

# System deps for asyncpg (C extension)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Working directory
WORKDIR /app

# Install Python deps first (layer cache)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source
COPY bot/ ./bot/

# Create logs directory
RUN mkdir -p /app/logs

# Non-root user for security
RUN adduser --disabled-password --gecos "" casino && \
    chown -R casino:casino /app
USER casino

# Entrypoint
CMD ["python", "-m", "bot.main"]
