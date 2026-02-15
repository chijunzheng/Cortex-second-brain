
import os
import json
from google.cloud import tasks_v2

PROJECT_ID = "cortex-485103"
LOCATION = "us-central1"
QUEUE = "cortex-queue"
SERVICE_ACCOUNT = "190809563581-compute@developer.gserviceaccount.com" # Using the one that actually exists

def test_enqueue():
    print(f"Testing Cloud Tasks enqueue...")
    print(f"Project: {PROJECT_ID}")
    print(f"Location: {LOCATION}")
    print(f"Queue: {QUEUE}")
    print(f"Service Account: {SERVICE_ACCOUNT}")

    client = tasks_v2.CloudTasksClient()
    parent = client.queue_path(PROJECT_ID, LOCATION, QUEUE)
    
    task = {
        "http_request": {
            "http_method": tasks_v2.HttpMethod.POST,
            "url": "https://google.com", # Dummy URL
            "oidc_token": {"service_account_email": SERVICE_ACCOUNT}
        }
    }

    try:
        response = client.create_task(request={"parent": parent, "task": task})
        print(f"Success! Task created: {response.name}")
    except Exception as e:
        print(f"Error creating task: {e}")

if __name__ == "__main__":
    test_enqueue()
