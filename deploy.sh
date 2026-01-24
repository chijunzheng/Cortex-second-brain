#!/bin/bash
# Cortex Deployment Script
# Deploys the application to Google Cloud Run

set -e

# Configuration
PROJECT_ID="${PROJECT_ID:-cortex-485103}"
REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-cortex}"
IMAGE_NAME="gcr.io/${PROJECT_ID}/${SERVICE_NAME}"

echo "=== Cortex Deployment ==="
echo "Project: ${PROJECT_ID}"
echo "Region: ${REGION}"
echo "Service: ${SERVICE_NAME}"
echo ""

# Check if gcloud is authenticated
echo "Checking gcloud authentication..."
gcloud auth list --filter=status:ACTIVE --format="value(account)" || {
    echo "Error: Not authenticated. Run 'gcloud auth login'"
    exit 1
}

# Set project
echo "Setting project..."
gcloud config set project ${PROJECT_ID}

# Enable required APIs
echo "Enabling required APIs..."
gcloud services enable run.googleapis.com --quiet 2>/dev/null || echo "Note: Cloud Run API may require billing"
gcloud services enable cloudbuild.googleapis.com --quiet 2>/dev/null || echo "Note: Cloud Build API may require billing"

# Build and push container
echo ""
echo "Building container image..."
gcloud builds submit --tag ${IMAGE_NAME} --quiet

# Deploy to Cloud Run
echo ""
echo "Deploying to Cloud Run..."
gcloud run deploy ${SERVICE_NAME} \
    --image ${IMAGE_NAME} \
    --platform managed \
    --region ${REGION} \
    --allow-unauthenticated \
    --set-env-vars "ENVIRONMENT=production,PROJECT_ID=${PROJECT_ID},CORTEX_SPREADSHEET_ID=1l74mNiwMZqxPKZJW3rcLnFqmkGGIunbbi8-9zYAbNtc,GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=us-central1,TELEGRAM_BOT_TOKEN=8238102807:AAF1ks6BJRwnODFZBkMCg8nIJscHSNK6ENo" \
    --memory 512Mi \
    --cpu 1 \
    --min-instances 0 \
    --max-instances 10 \
    --timeout 60s

# Get the service URL
echo ""
echo "=== Deployment Complete ==="
SERVICE_URL=$(gcloud run services describe ${SERVICE_NAME} --region ${REGION} --format="value(status.url)")
echo "Service URL: ${SERVICE_URL}"
echo ""
echo "Next steps:"
echo "1. Configure Google Chat App to use webhook URL: ${SERVICE_URL}/chat"
echo "2. Test with: curl ${SERVICE_URL}/"
echo ""
