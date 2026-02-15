#!/bin/bash
# Cortex Deployment Script
# Deploys the application to Google Cloud Run

set -e

# Configuration
PROJECT_ID="${PROJECT_ID:-cortex-485103}"
REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-cortex}"
IMAGE_NAME="gcr.io/${PROJECT_ID}/${SERVICE_NAME}"
TELEGRAM_PDF_ASYNC="${TELEGRAM_PDF_ASYNC:-false}"
CLOUD_TASKS_QUEUE="${CLOUD_TASKS_QUEUE:-}"
CLOUD_TASKS_LOCATION="${CLOUD_TASKS_LOCATION:-${REGION}}"
CLOUD_TASKS_SERVICE_ACCOUNT="${CLOUD_TASKS_SERVICE_ACCOUNT:-}"
CORTEX_SPREADSHEET_ID="${CORTEX_SPREADSHEET_ID:-1l74mNiwMZqxPKZJW3rcLnFqmkGGIunbbi8-9zYAbNtc}"
TASK_TRACKER_SPREADSHEET_ID="${TASK_TRACKER_SPREADSHEET_ID:-1sy4HQwqA2IUJ8HS5jKM1O80j_8SG5RLbvXgRx2YqXYo}"
TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN:-8238102807:AAF1ks6BJRwnODFZBkMCg8nIJscHSNK6ENo}"
DRIVE_CLIENT_ID="${DRIVE_CLIENT_ID:-}"
DRIVE_CLIENT_SECRET="${DRIVE_CLIENT_SECRET:-}"
DRIVE_OAUTH_REDIRECT_URI="${DRIVE_OAUTH_REDIRECT_URI:-}"

echo "=== Cortex Deployment ==="
echo "Project: ${PROJECT_ID}"
echo "Region: ${REGION}"
echo "Service: ${SERVICE_NAME}"
echo "Cortex Sheet: ${CORTEX_SPREADSHEET_ID}"
echo "Tracker Sheet: ${TASK_TRACKER_SPREADSHEET_ID}"
if [[ -z "${DRIVE_CLIENT_ID}" || -z "${DRIVE_CLIENT_SECRET}" ]]; then
    echo "Drive OAuth: not configured in this shell (DRIVE_CLIENT_ID/DRIVE_CLIENT_SECRET missing)"
else
    echo "Drive OAuth: configured"
fi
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

ENV_VARS=(
    "ENVIRONMENT=production"
    "PROJECT_ID=${PROJECT_ID}"
    "CORTEX_SPREADSHEET_ID=${CORTEX_SPREADSHEET_ID}"
    "TASK_TRACKER_SPREADSHEET_ID=${TASK_TRACKER_SPREADSHEET_ID}"
    "GOOGLE_GENAI_USE_VERTEXAI=true"
    "GOOGLE_CLOUD_PROJECT=${PROJECT_ID}"
    "GOOGLE_CLOUD_LOCATION=us-central1"
    "TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN}"
    "TELEGRAM_PDF_ASYNC=${TELEGRAM_PDF_ASYNC}"
)

if [[ -n "${CLOUD_TASKS_QUEUE}" ]]; then
    ENV_VARS+=("CLOUD_TASKS_QUEUE=${CLOUD_TASKS_QUEUE}")
fi
if [[ -n "${CLOUD_TASKS_LOCATION}" ]]; then
    ENV_VARS+=("CLOUD_TASKS_LOCATION=${CLOUD_TASKS_LOCATION}")
fi
if [[ -n "${CLOUD_TASKS_SERVICE_ACCOUNT}" ]]; then
    ENV_VARS+=("CLOUD_TASKS_SERVICE_ACCOUNT=${CLOUD_TASKS_SERVICE_ACCOUNT}")
fi
if [[ -n "${DRIVE_CLIENT_ID}" ]]; then
    ENV_VARS+=("DRIVE_CLIENT_ID=${DRIVE_CLIENT_ID}")
fi
if [[ -n "${DRIVE_CLIENT_SECRET}" ]]; then
    ENV_VARS+=("DRIVE_CLIENT_SECRET=${DRIVE_CLIENT_SECRET}")
fi
if [[ -n "${DRIVE_OAUTH_REDIRECT_URI}" ]]; then
    ENV_VARS+=("DRIVE_OAUTH_REDIRECT_URI=${DRIVE_OAUTH_REDIRECT_URI}")
fi

ENV_VARS_ARG="$(IFS=,; echo "${ENV_VARS[*]}")"

gcloud run deploy ${SERVICE_NAME} \
    --image ${IMAGE_NAME} \
    --platform managed \
    --region ${REGION} \
    --allow-unauthenticated \
    --set-env-vars "${ENV_VARS_ARG}" \
    --memory 4Gi \
    --cpu 1 \
    --concurrency 1 \
    --min-instances 0 \
    --max-instances 10 \
    --timeout 120s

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
