#!/usr/bin/env bash
# Turns on auto-deploy: after this, a push to main on GitHub tests and deploys
# the new version. Run it in Cloud Shell from the repo root, after setup.sh:
#   bash deploy/auto-deploy.sh
#
# It makes a webhook trigger in Cloud Build that holds a copy of
# cloudbuild.yaml, a secret and an API key for the webhook address, and saves
# that address in a file in your home folder, for you to paste into the GitHub
# repo's webhook settings. The address is never shown on screen by this script.
# Safe to re-run: the secret and key are kept, and the trigger is made again
# from the current cloudbuild.yaml, so re-run it after changing that file.
#
# Why a webhook and not Cloud Build's GitHub connection: that connection's
# source fetch can't read a repository that uses Git's SHA-256 object format.
set -euo pipefail

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ask()  { local prompt="$1" default="${2:-}" reply; read -r -p "$prompt${default:+ [$default]}: " reply; echo "${reply:-$default}"; }

[ -f cloudbuild.yaml ] || { echo "Run this from the repo root (cloudbuild.yaml not found)."; exit 1; }

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
PROJECT_ID="$(ask 'GCP project ID' "$PROJECT_ID")"
[ -n "$PROJECT_ID" ] || { echo "A project ID is required."; exit 1; }
REGION="$(ask 'Region' "${REGION:-us-west1}")"
gcloud config set project "$PROJECT_ID" >/dev/null

# The repo this checkout came from, as a plain https address.
SOURCE="$(git remote get-url origin 2>/dev/null || true)"
SOURCE="${SOURCE%.git}"
case "$SOURCE" in
  git@github.com:*) SOURCE="https://github.com/${SOURCE#git@github.com:}" ;;
esac
SOURCE="$(ask 'GitHub repo to deploy from' "$SOURCE")"
case "$SOURCE" in
  https://github.com/*/*) ;;
  *) echo "That must look like https://github.com/OWNER/REPO."; exit 1 ;;
esac

TRIGGER="${TRIGGER:-hydros-mcp-deploy-hook}"
SECRET="${SECRET:-hydros-mcp-deploy-hook}"
KEY_ID="${KEY_ID:-hydros-mcp-deploy-hook}"
OLD_TRIGGER="${OLD_TRIGGER:-hydros-mcp-deploy}"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
BUILD_SA="hydros-mcp-build@${PROJECT_ID}.iam.gserviceaccount.com"

say "1/4 Turning on the Google Cloud services it uses"
gcloud services enable cloudbuild.googleapis.com secretmanager.googleapis.com apikeys.googleapis.com

say "2/4 A secret for the webhook address"
if gcloud secrets describe "$SECRET" >/dev/null 2>&1; then
  echo "Already exists."
else
  # Letters and digits only, so it is safe inside a web address.
  openssl rand -hex 24 | tr -d '\n' | gcloud secrets create "$SECRET" --replication-policy=automatic --data-file=-
fi
# Cloud Build's own service agent checks incoming webhook calls against it.
gcloud secrets add-iam-policy-binding "$SECRET" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-cloudbuild.iam.gserviceaccount.com" \
  --role=roles/secretmanager.secretAccessor --condition=None >/dev/null
SECRET_VERSION="$(gcloud secrets versions list "$SECRET" --filter='state=ENABLED' --sort-by='~createTime' --limit=1 --format='value(name.basename())')"
[ -n "$SECRET_VERSION" ] || { echo "The secret $SECRET has no enabled version."; exit 1; }

say "3/4 The build trigger (a copy of cloudbuild.yaml goes into it)"
if gcloud builds triggers describe "$TRIGGER" --region="$REGION" >/dev/null 2>&1; then
  echo "Replacing the existing trigger $TRIGGER with the current cloudbuild.yaml."
  gcloud builds triggers delete "$TRIGGER" --region="$REGION" --quiet
fi
# _REF is read from GitHub's push message; the filter lets only pushes to main
# start a build. The build itself always fetches main from _SOURCE.
gcloud builds triggers create webhook \
  --name="$TRIGGER" \
  --region="$REGION" \
  --description="Test and deploy hydros-mcp when main is pushed (started by a GitHub webhook)" \
  --secret="projects/${PROJECT_ID}/secrets/${SECRET}/versions/${SECRET_VERSION}" \
  --inline-config=cloudbuild.yaml \
  --service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILD_SA}" \
  --substitutions="_SOURCE=${SOURCE},_REF=\$(body.ref)" \
  --subscription-filter='_REF == "refs/heads/main"'

if gcloud builds triggers describe "$OLD_TRIGGER" --region="$REGION" >/dev/null 2>&1; then
  echo
  echo "This project also has the older trigger $OLD_TRIGGER, which uses the GitHub"
  echo "connection. If it fails on every push (it can't fetch this kind of repo), delete it."
  if [ "$(ask "Delete the trigger $OLD_TRIGGER now? (y/N)" n)" = "y" ]; then
    gcloud builds triggers delete "$OLD_TRIGGER" --region="$REGION" --quiet
  else
    echo "Kept. To delete it later: gcloud builds triggers delete $OLD_TRIGGER --region=$REGION"
  fi
fi

say "4/4 An API key that can only call Cloud Build"
if gcloud services api-keys describe "$KEY_ID" >/dev/null 2>&1; then
  echo "Already exists."
else
  # gcloud's own output for this command includes the new key, so it is kept
  # off the screen unless the command fails.
  if ! KEY_OUT="$(gcloud services api-keys create --key-id="$KEY_ID" \
      --display-name="hydros-mcp deploy webhook" \
      --api-target=service=cloudbuild.googleapis.com 2>&1)"; then
    printf '%s\n' "$KEY_OUT"
    exit 1
  fi
  echo "Created."
fi
API_KEY="$(gcloud services api-keys get-key-string "$KEY_ID" --format='value(keyString)')"
SECRET_VALUE="$(gcloud secrets versions access "$SECRET_VERSION" --secret="$SECRET")"

ADDRESS_FILE="${HOME}/hydros-mcp-webhook-address.txt"
( umask 077
  printf '%s\n' "https://cloudbuild.googleapis.com/v1/projects/${PROJECT_ID}/locations/${REGION}/triggers/${TRIGGER}:webhook?key=${API_KEY}&secret=${SECRET_VALUE}&trigger=${TRIGGER}&projectId=${PROJECT_ID}" > "$ADDRESS_FILE" )

say "Last step, on GitHub"
cat <<EOF
The webhook address is saved in ${ADDRESS_FILE} (only you can read it).
It isn't shown here. Treat it like a password and don't paste it anywhere but
GitHub: whoever has it can start a test-and-deploy of whatever is on main.

1. Show it:   cat ${ADDRESS_FILE}
2. Open ${SOURCE}/settings/hooks/new and fill in:

     Payload URL:   that address
     Content type:  application/json
     Secret:        leave empty
     Events:        Just the push event

3. Delete the file and clear the screen:   rm ${ADDRESS_FILE} && clear

To test: merge or push a small change to main, then watch Cloud Build > History.
EOF
