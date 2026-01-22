#!/bin/bash
# Cortex (Second Brain) - Development Environment Setup
# Run this script to set up and start the development environment

set -e

echo "🧠 Cortex - Second Brain Development Setup"
echo "==========================================="

# Check Python version
if ! command -v python3 &> /dev/null; then
    echo "❌ Python 3 is required but not installed."
    exit 1
fi

PYTHON_VERSION=$(python3 --version 2>&1 | cut -d' ' -f2 | cut -d'.' -f1,2)
echo "✅ Python $PYTHON_VERSION detected"

# Create virtual environment if it doesn't exist
if [ ! -d "venv" ]; then
    echo "📦 Creating virtual environment..."
    python3 -m venv venv
fi

# Activate virtual environment
echo "🔄 Activating virtual environment..."
source venv/bin/activate

# Install dependencies
echo "📥 Installing dependencies..."
pip install -q --upgrade pip
pip install -q -r requirements.txt

# Check for required environment variables
echo ""
echo "🔐 Checking environment variables..."
MISSING_VARS=""

if [ -z "$PROJECT_ID" ]; then
    MISSING_VARS="$MISSING_VARS PROJECT_ID"
fi
if [ -z "$SHEET_ID" ]; then
    MISSING_VARS="$MISSING_VARS SHEET_ID"
fi
if [ -z "$GCS_BUCKET_NAME" ]; then
    MISSING_VARS="$MISSING_VARS GCS_BUCKET_NAME"
fi

if [ -n "$MISSING_VARS" ]; then
    echo "⚠️  Missing environment variables:$MISSING_VARS"
    echo ""
    echo "Set them by running:"
    echo "  export PROJECT_ID=your-gcp-project-id"
    echo "  export SHEET_ID=your-google-sheet-id"
    echo "  export GCS_BUCKET_NAME=your-bucket-name"
    echo ""
    echo "Or create a .env file with these values."
else
    echo "✅ All required environment variables set"
fi

# Check for Google Cloud credentials
if [ -z "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    echo "⚠️  GOOGLE_APPLICATION_CREDENTIALS not set"
    echo "   For local development, run: gcloud auth application-default login"
fi

# Start Firestore emulator (if available)
if command -v gcloud &> /dev/null; then
    echo ""
    echo "🔥 Google Cloud SDK detected"
    echo "   To run with Firestore emulator:"
    echo "   gcloud emulators firestore start --host-port=localhost:8080"
fi

# Run tests to verify setup
echo ""
echo "🧪 Running setup verification tests..."
python3 -m pytest tests/test_setup.py -v --tb=short 2>/dev/null || echo "⚠️  Setup tests not yet implemented"

echo ""
echo "==========================================="
echo "✅ Environment ready!"
echo ""
echo "📁 Project Structure:"
echo "   src/           - Source code"
echo "   tests/         - Test files"
echo "   features.json  - Feature definitions"
echo ""
echo "🚀 To start development server:"
echo "   python3 -m src.main"
echo ""
echo "🧪 To run tests:"
echo "   pytest tests/ -v"
echo ""
echo "☁️  To deploy to Cloud Run:"
echo "   gcloud run deploy cortex --source ."
echo "==========================================="
