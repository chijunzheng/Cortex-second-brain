# Cortex (Second Brain) - Cloud Run Dockerfile
# Python 3.11 slim image for production

FROM python:3.11-slim

# Set environment variables
# GRPC_POLL_STRATEGY=poll prevents SIGSEGV crashes in gRPC library
# GRPC_ENABLE_FORK_SUPPORT=0 disables fork support (not needed in single-process mode)
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    GRPC_POLL_STRATEGY=poll \
    GRPC_ENABLE_FORK_SUPPORT=0

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY src/ ./src/

# Create non-root user for security
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

# Expose port
EXPOSE 8080

# Run with gunicorn for production
CMD exec gunicorn --bind :$PORT --workers 1 --threads 8 --timeout 0 src.main:app
