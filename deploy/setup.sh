#!/usr/bin/env bash
# One-time setup of hydros-mcp on Google Cloud. Run it in Cloud Shell from the
# repo root:   bash deploy/setup.sh
#
# It asks for the HYDROS provider key and the Google client secret itself (typed
# input is hidden) and stores them in Secret Manager. Nothing you type is
# written to the repo or to disk. It never asks for a device key: everyone,
# you included, saves their own on the server's setup page after the deploy.
# Safe to re-run: existing resources are kept; you can choose to replace a secret.
set -euo pipefail

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ask()  { local prompt="$1" default="${2:-}" reply; read -r -p "$prompt${default:+ [$default]}: " reply; echo "${reply:-$default}"; }

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
PROJECT_ID="$(ask 'GCP project ID' "$PROJECT_ID")"
[ -n "$PROJECT_ID" ] || { echo "A project ID is required."; exit 1; }
REGION="$(ask 'Region' "${REGION:-us-west1}")"
SERVICE="${SERVICE:-hydros-mcp}"
REPO="${REPO:-hydros-mcp}"
gcloud config set project "$PROJECT_ID" >/dev/null

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
BASE_URL="https://${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app"
RUN_SA="hydros-mcp-run@${PROJECT_ID}.iam.gserviceaccount.com"
BUILD_SA="hydros-mcp-build@${PROJECT_ID}.iam.gserviceaccount.com"

say "1/7 Turning on the Google Cloud services it uses"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com firestore.googleapis.com iam.googleapis.com

say "2/7 Firestore database (stores sign-in state, encrypted)"
if ! gcloud firestore databases describe --database='(default)' >/dev/null 2>&1; then
  gcloud firestore databases create --database='(default)' --location="$REGION" --type=firestore-native
else
  echo "Already exists."
fi

say "3/7 Container image repository"
if ! gcloud artifacts repositories describe "$REPO" --location="$REGION" >/dev/null 2>&1; then
  gcloud artifacts repositories create "$REPO" --repository-format=docker --location="$REGION" \
    --description="hydros-mcp images"
fi
# Keep only the 3 newest images so storage stays inside the free tier.
gcloud artifacts repositories set-cleanup-policies "$REPO" --location="$REGION" \
  --policy=deploy/cleanup-policy.json --no-dry-run >/dev/null

say "4/7 Service accounts (one runs the server, one deploys it)"
for sa in hydros-mcp-run hydros-mcp-build; do
  gcloud iam service-accounts describe "${sa}@${PROJECT_ID}.iam.gserviceaccount.com" >/dev/null 2>&1 \
    || gcloud iam service-accounts create "$sa" --display-name="$sa"
done
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$RUN_SA" \
  --role=roles/datastore.user --condition=None >/dev/null
for role in roles/run.developer roles/run.builder roles/artifactregistry.writer roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$BUILD_SA" \
    --role="$role" --condition=None >/dev/null
done
gcloud iam service-accounts add-iam-policy-binding "$RUN_SA" --member="serviceAccount:$BUILD_SA" \
  --role=roles/iam.serviceAccountUser >/dev/null

put_secret() { # name, value
  local name="$1" value="$2"
  if gcloud secrets describe "$name" >/dev/null 2>&1; then
    printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
  else
    printf '%s' "$value" | gcloud secrets create "$name" --replication-policy=automatic --data-file=- >/dev/null
  fi
  gcloud secrets add-iam-policy-binding "$name" --member="serviceAccount:$RUN_SA" \
    --role=roles/secretmanager.secretAccessor >/dev/null
  echo "Saved $name."
}
secret_prompt() { # name, label
  local name="$1" label="$2" value
  if gcloud secrets describe "$name" >/dev/null 2>&1; then
    [ "$(ask "$name already exists. Replace it? (y/N)" n)" = "y" ] || return 0
  fi
  read -r -s -p "$label (input hidden): " value; echo
  [ -n "$value" ] || { echo "Nothing entered for $name."; exit 1; }
  put_secret "$name" "$value"
}

say "5/7 Google sign-in client (so only you can use the connector)"
cat <<EOF
In another tab, open the Google Cloud console for project $PROJECT_ID:
  a) Google Auth Platform (APIs & Services > OAuth consent screen): User type External,
     app name "Hydros MCP", your email as support and developer contact. Scopes: none to add.
     Audience > Test users: add your own account. Leave the app in Testing for now:
     Google won't publish it without a home page and privacy policy, which this server
     serves itself once it's deployed. The script prints those two links at the end.
  b) APIs & Services > Credentials > Create credentials > OAuth client ID
     Application type: Web application, name: hydros-mcp
     Authorized redirect URIs (add both, copy exactly):
       ${BASE_URL}/auth/callback
       ${BASE_URL}/setup/callback
     (Already made the client? Open it and add the second one.)
  c) Copy the Client ID here, then the Client secret when asked.
EOF
GOOGLE_CLIENT_ID="$(ask 'OAuth Client ID (ends in .apps.googleusercontent.com)')"
secret_prompt hydros-mcp-google-client-secret "OAuth Client secret"
ALLOWED_EMAILS="$(ask 'Google account(s) allowed to use the connector (comma-separated, yours first; add more later on the admin page)' "$(gcloud config get-value account 2>/dev/null)")"
DISPLAY_TZ="$(ask 'Time zone for timestamps, e.g. America/New_York' "${DISPLAY_TZ:-UTC}")"
WRITE_TOOLS="$(ask 'Offer the tools that change a controller? They only work with a device key that has write access (on/off)' "${WRITE_TOOLS:-on}")"
case "$WRITE_TOOLS" in on|off) ;; *) echo "Answer on or off."; exit 1 ;; esac

say "6/7 HYDROS provider key and server secret"
secret_prompt hydros-provider-key "HYDROS provider key (starts with hydros_provider_)"
if ! gcloud secrets describe hydros-mcp-server-secret >/dev/null 2>&1; then
  put_secret hydros-mcp-server-secret "$(openssl rand -base64 48 | tr -d '\n')"
fi

say "7/7 First deploy (builds the container in Cloud Build, then starts Cloud Run)"
gcloud run deploy "$SERVICE" --source . --region="$REGION" \
  --service-account="$RUN_SA" \
  --build-service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILD_SA}" \
  --allow-unauthenticated \
  --min-instances=0 --max-instances=1 --memory=512Mi --cpu=1 --timeout=300 \
  --set-env-vars="^|^BASE_URL=${BASE_URL}|GOOGLE_CLIENT_ID=${GOOGLE_CLIENT_ID}|ALLOWED_EMAILS=${ALLOWED_EMAILS}|OAUTH_STORAGE=firestore|AUTH_MODE=google|DISPLAY_TZ=${DISPLAY_TZ}|WRITE_TOOLS=${WRITE_TOOLS}|GOOGLE_CLOUD_PROJECT=${PROJECT_ID}" \
  --set-secrets="HYDROS_PROVIDER_KEY=hydros-provider-key:latest,GOOGLE_CLIENT_SECRET=hydros-mcp-google-client-secret:latest,SERVER_SECRET=hydros-mcp-server-secret:latest"

ACTUAL_URL="$(gcloud run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
# Earlier versions kept the owner's device key in Secret Manager. The deploy
# above no longer gives it to the service, so the old secret is only clutter.
if gcloud secrets describe hydros-device-key >/dev/null 2>&1; then
  say "Old device key secret"
  echo "This project still has the secret hydros-device-key from an earlier setup."
  echo "The server no longer reads it: your account uses the key you save on the setup page."
  if [ "$(ask 'Delete hydros-device-key from Secret Manager now? (y/N)' n)" = "y" ]; then
    gcloud secrets delete hydros-device-key --quiet
  else
    echo "Kept. To delete it later: gcloud secrets delete hydros-device-key"
  fi
fi

say "Done."
# Cloud Run answers /healthz itself (it keeps some paths ending in "z"), so the
# server's own check is at /health. A first start can take a little while.
HEALTH="not answering yet. Give it a minute, then open ${BASE_URL}/health"
for _ in 1 2 3 4 5 6; do
  if BODY="$(curl -fsS --max-time 20 "${BASE_URL}/health" 2>/dev/null)"; then HEALTH="$BODY"; break; fi
  sleep 5
done
echo "Health check (${BASE_URL}/health): $HEALTH"
cat <<EOF

Connector URL to add in Claude (Settings > Connectors > Add custom connector):
  ${BASE_URL}/mcp

Cloud Run also lists the service as: $ACTUAL_URL
(Both addresses reach the same service. Use the one above, because the
sign-in redirect is registered for it.)

Admin page (only you): add or remove people, see who has saved a key and
when they last used it, and replace the HYDROS provider key:
  ${BASE_URL}/admin

Setup page, where everyone saves their own device key, you included:
  ${BASE_URL}/setup
Do this before you use the connector. Make a device key in the HYDROS app
(your controller > Device Properties > Manage API Keys, pick this provider,
choose Read only or write access), open the page, sign in with your Google
account and paste the key. Until then the tools answer that no key is saved.

Publish the Google sign-in app (once): in Google Auth Platform > Branding, set
  Application home page:          ${BASE_URL}/
  Application privacy policy link: ${BASE_URL}/privacy
leave the logo empty, save, then Audience > Publish app. Open both links
first to check they load. (README: "Publish the sign-in app".)

After this first run you shouldn't need Cloud Shell for day-to-day changes.

Next: connect the GitHub repo to Cloud Build for auto-deploy (README, step 4).
EOF
