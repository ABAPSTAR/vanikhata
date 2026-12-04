# Deploy to Cloud Run (do these after local testing works)
```bash
gcloud auth login && gcloud config set project YOUR_PROJECT_ID
gcloud services enable run.googleapis.com aiplatform.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com
gcloud run deploy vanikhata --source . --region us-central1 --allow-unauthenticated \
  --min-instances 1 --max-instances 1 --no-cpu-throttling --timeout 3600 --memory 512Mi \
  --set-env-vars GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID,GOOGLE_CLOUD_LOCATION=us-central1,GEMINI_MODEL=gemini-3.8-live,TELEGRAM_BOT_TOKEN=xxx,TELEGRAM_OWNER_CHAT_ID=xxx
```
Grant the Cloud Run service account the "Vertex AI User" role. Max 1 instance keeps the SQLite demo data and Telegram polling consistent.

`--no-cpu-throttling` keeps the Telegram poller alive between requests.
Fallback if Vertex rejects the model or region: skip the Vertex variables and use `--set-env-vars GOOGLE_API_KEY=your_key,GEMINI_MODEL=gemini-3.8-live,...` instead (AI Studio key).
Never commit your `.env`, keys or bot token to GitHub.
