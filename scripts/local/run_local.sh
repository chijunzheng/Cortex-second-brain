#!/bin/bash
# Cortex Local Development Server
# Runs the Flask app locally for testing

set -e

# Set development environment
export ENVIRONMENT=development
export FLASK_DEBUG=true
export PORT=8080

echo "=== Cortex Local Server ==="
echo "Mode: Development (in-memory stores)"
echo "Port: ${PORT}"
echo ""

# Activate virtual environment if exists
if [ -d ".venv" ]; then
    source .venv/bin/activate
fi

# Run the Flask app
echo "Starting server..."
echo "Health check: http://localhost:${PORT}/"
echo "Chat webhook: http://localhost:${PORT}/chat"
echo ""
python -m src.main
