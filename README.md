# hydros-mcp

A **read-only** [MCP](https://modelcontextprotocol.io) server for CoralVue HYDROS
reef controllers. It lets Claude read your controller's live state, sensor
history, and event log, so you can ask things like *"which level sensors have
been flapping this month?"* or *"how long did each water change drain run last
week?"*.

It runs on Google Cloud Run behind Google sign-in that only lets in the Google
accounts you list, and you add it to Claude as a custom connector (web, phone,
desktop).

- **Read-only, three ways:** the code has no write calls (only `GET`s plus the
  one `POST` that opens a state session), every tool is marked read-only, and
  you create the HYDROS device key as **Read only**, so the API itself refuses
  writes.
- **Official API:** it uses CoralVue's public HYDROS API
  (`api.coralvuehydros.com`). It does not use your HYDROS app password.
- **Only Google Cloud:** hosting, sign-in, secrets, builds and the dev
  environment all run in Google Cloud. Expected cost is about $0 a month (see
  [Costs](#costs)).

> **Untested against a real controller.** The server was built from CoralVue's
> API reference and tested against a fake API. See [What's untested](#whats-untested).

---

## Contents

1. [Get your HYDROS API keys](#1-get-your-hydros-api-keys)
2. [Put the code on GitHub](#2-put-the-code-on-github)
3. [Deploy to Cloud Run](#3-deploy-to-cloud-run-one-time)
4. [Turn on auto-deploy from GitHub](#4-turn-on-auto-deploy-from-github)
5. [Add it to Claude](#5-add-it-to-claude)
6. [Working on the code from anywhere](#6-working-on-the-code-from-anywhere)

Also: [Tools](#tools) · [Costs](#costs) · [Security notes](#security-notes) ·
[Running locally](#running-locally-optional) · [What's untested](#whats-untested)

---

## 1. Get your HYDROS API keys

The API needs two keys, sent together on every call.

| Key | What it is | Where to get it |
|---|---|---|
| **Provider key** (`hydros_provider_…`) | Identifies the app calling the API | Request one through the access form on CoralVue's developer site, <https://developers.api.coralvuehydros.com>. CoralVue reviews requests, so approval isn't guaranteed and may take a while. |
| **Device key** | Grants access to one controller | HYDROS app → your controller → **Device Properties** → **Manage API Keys** → create a key with **Read only** access. |

Keep both keys somewhere safe (a password manager). You'll paste them into
Cloud Shell in step 3, where they go straight into Google Secret Manager.
Never put them in the repo, a GitHub issue or a chat.

## 2. Put the code on GitHub

The repo can be public: it holds no keys, project IDs, emails or tank data.
Everything private lives in Secret Manager or Cloud Run settings.

You can do all of this in **Cloud Shell** (<https://shell.cloud.google.com>),
a free terminal in the browser, so nothing runs on your own computer.

1. On GitHub, create an empty repository named `hydros-mcp`. Leave out the
   README, license and .gitignore; this code has them.
2. In Cloud Shell, use the **⋮ → Upload** menu to upload `hydros-mcp.zip`,
   then:

   ```bash
   unzip hydros-mcp.zip && cd hydros-mcp
   gh auth login            # sign in to GitHub; choose HTTPS
   git init -b main
   git add .
   git commit -m "Initial commit"
   git remote add origin https://github.com/YOUR-USER/hydros-mcp.git
   git push -u origin main
   ```

   If `gh` isn't there, `git push` asks for your GitHub user name and a
   [personal access token](https://github.com/settings/personal-access-tokens/new)
   (fine-grained, only this repo, *Contents: Read and write*) in place of a
   password. If `git commit` asks who you are, set
   `git config --global user.name "Your Name"` and `user.email` to your
   GitHub *noreply* address (GitHub → Settings → Emails), which keeps your real
   email out of the public history.

Before every push, `git status` should never list `.env` or any key file.
`.gitignore` blocks the usual names.

## 3. Deploy to Cloud Run (one time)

You need a Google Cloud project with billing turned on. Billing is required
even when usage stays in the free tier.

1. In Cloud Shell, from the `hydros-mcp` folder (or after
   `git clone https://github.com/YOUR-USER/hydros-mcp.git && cd hydros-mcp`):

   ```bash
   gcloud config set project YOUR-PROJECT-ID
   ```

2. Run the setup script:

   ```bash
   bash deploy/setup.sh
   ```

   It walks you through everything, in this order:

   - Turns on Cloud Run, Cloud Build, Artifact Registry, Secret Manager and
     Firestore.
   - Creates a Firestore database. It holds sign-in state, encrypted, so you
     stay signed in when the server sleeps.
   - Creates an image repository that keeps only the 3 newest images.
   - Creates two service accounts: `hydros-mcp-run` runs the server and can
     read only its own secrets; `hydros-mcp-build` deploys it.
   - **Pauses so you can make a Google sign-in client** (see the next step), then
     asks for its Client ID and Client secret.
   - Asks for your HYDROS provider key and device key. What you type is
     hidden and goes straight into Secret Manager.
   - Generates a random server secret, which signs sign-in tokens and encrypts
     the stored sign-in state.
   - Deploys the service and prints your **connector URL**.

3. **Making the Google sign-in client** (when the script pauses). In the
   Google Cloud console for the same project:

   1. **APIs & Services → OAuth consent screen** (also called Google Auth
      Platform → Branding/Audience). User type **External**, app name
      `Hydros MCP`, your email as support and developer contact. Add **no
      scopes**. The server only asks for your email address.
   2. Under **Audience → Test users**, add your own Google account. You can
      leave the app in *Testing*: with only the email scopes, Google doesn't
      expire your sign-in after 7 days.
   3. **APIs & Services → Credentials → Create credentials → OAuth client
      ID.** Type **Web application**, name `hydros-mcp`. Under *Authorized
      redirect URIs* paste the address the script printed, which looks like:

      ```
      https://hydros-mcp-123456789012.us-west1.run.app/auth/callback
      ```

   4. Copy the Client ID and Client secret into the script when it asks.

When it finishes, open `https://…run.app/healthz` in a browser. It should show
`{"ok": true}`.

**Changing settings later:**

- To replace a key, re-run `bash deploy/setup.sh` and answer `y` when it asks
  to replace that secret. It keeps everything else.
- To allow another Google account:

  ```bash
  gcloud run services update hydros-mcp --region=us-west1 \
    --update-env-vars="^|^ALLOWED_EMAILS=you@gmail.com,other@gmail.com"
  ```

## 4. Turn on auto-deploy from GitHub

After this, every push to `main` runs the tests and, if they pass, deploys the
new version. It uses Cloud Build, not GitHub Actions. Pull requests and forks
never trigger a build, so nobody else can run code in your project through the
public repo.

1. In the Cloud console go to **Cloud Build → Repositories → 2nd gen → Create
   host connection**. Choose **GitHub**, region `us-west1`, name `github`.
   Follow the prompts to install the Cloud Build GitHub App, **only on the
   `hydros-mcp` repo**.
2. **Link repository** → pick `hydros-mcp`.
3. In Cloud Shell, create the trigger:

   ```bash
   PROJECT_ID=$(gcloud config get-value project)
   REGION=us-west1
   gcloud builds triggers create github \
     --name=hydros-mcp-deploy \
     --region=$REGION \
     --repository="projects/$PROJECT_ID/locations/$REGION/connections/github/repositories/hydros-mcp" \
     --branch-pattern='^main$' \
     --build-config=cloudbuild.yaml \
     --service-account="projects/$PROJECT_ID/serviceAccounts/hydros-mcp-build@$PROJECT_ID.iam.gserviceaccount.com"
   ```

   If the console linked the repo under a different name, list it with
   `gcloud builds repositories list --connection=github --region=$REGION` and
   use that name.

4. Test it: push any small change to `main`, then watch **Cloud Build →
   History**.

The build (`cloudbuild.yaml`) only swaps the container image. Keys, allowed
emails and other settings stay on the Cloud Run service, so the build never
sees them.

## 5. Add it to Claude

1. In Claude (web or desktop): **Settings → Connectors → Add custom
   connector**.
2. Name: `Hydros`. URL: your connector URL, ending in `/mcp`:

   ```
   https://hydros-mcp-123456789012.us-west1.run.app/mcp
   ```

3. Click **Connect**. A Google sign-in opens. Pick the account you allowed in
   step 3 and approve. Any other account is turned away.
4. The connector then works on Claude web, the phone apps and desktop.

Try: *"Using Hydros, show me which inputs changed state the most in the last
two weeks."*

## 6. Working on the code from anywhere

Two free options, neither on your Mac:

- **Cloud Shell Editor**: a VS Code-style editor in the browser with a terminal,
  `gcloud`, git and Python already installed. Free, with a weekly usage limit.
  Open your repo straight in it with this link (put your GitHub user name in):

  ```
  https://shell.cloud.google.com/cloudshell/editor?cloudshell_git_repo=https://github.com/YOUR-USER/hydros-mcp
  ```

  Then run the tests:

  ```bash
  python3 -m venv .venv && . .venv/bin/activate
  pip install -c constraints.txt -e ".[dev]"
  pytest -q
  ```

- **Claude Code on the web** (claude.ai/code): connect GitHub to Claude, pick
  this repo, and ask for changes. It works on a branch. Merge to `main` and
  Cloud Build deploys it. `CLAUDE.md` tells it the project's rules.

`.devcontainer/` is optional. It's there for any editor that supports dev
containers, and nothing needs it.

---

## Tools

All tools are read-only.

| Tool | What it answers |
|---|---|
| `hydros_device_info` | Which controller the key reaches |
| `hydros_current_state` | Live inputs, outputs, alerts, Wi-Fi and SD card health (`section` = summary, inputs, outputs, health, alerts) |
| `hydros_list_series` | Every logged sensor and output name, with when each was first and last seen |
| `hydros_history` | Min, max, average, latest and gaps for up to 20 series over hours or days. Picks 10-minute, 2-hour or daily resolution by range |
| `hydros_on_periods` | Each on/off run of an output or switch (e.g. a water change drain or fill), with shortest, longest, average, median, and runs under a minute |
| `hydros_sensor_flapping` | Ranks switches and level sensors by how often they change state quickly. Good for spotting a failing float or optical sensor |
| `hydros_events` | The event log (alarms, mode changes, water change steps), filterable by text |
| `hydros_overrides` | Manual overrides currently in effect |

Example questions:

- "Are any of my level sensors flapping? Compare the last 3 days to the month."
- "How long did each auto water change drain and fill take over the past 2
  weeks? Which ones were slowest?"
- "Show the event log for the last water change."
- "What's alarming right now?"

**HYDROS API limits** (per device, set by CoralVue): history 20 calls a
minute, live state 10 a minute, state sessions 5 an hour. The server caches the
live state for 30 seconds and reuses one state session for up to 6 hours,
stored encrypted in Firestore so restarts don't burn sessions. Logs are kept
33 days at 10-minute detail, 93 days at 2-hour detail and for events, and 365
days at daily detail.

## Costs

Everything here fits in Google Cloud's free tiers for one person's use, so
expect **$0 to under $1 a month**. The free tier figures below are Google's
published allowances; check the pricing pages if they matter to you.

| Service | Your use | Free each month |
|---|---|---|
| Cloud Run | A few hundred requests; scales to zero, 1 instance max | 2 million requests, 180,000 vCPU-seconds, 360,000 GiB-seconds |
| Firestore | A few reads and writes per sign-in and per state session | 1 GiB stored, 50,000 reads and 20,000 writes a day |
| Secret Manager | 4 secrets, read when the server starts | 6 active secret versions, 10,000 accesses |
| Cloud Build | About 2 to 4 minutes per push | 2,500 build-minutes on the default machine |
| Artifact Registry | 3 images kept, about 0.2 GB | 0.5 GB |
| Cloud Logging | Small | 50 GiB |
| Cloud Shell | Editing and setup | Free, with a weekly hours limit |

What could cost money:

- Replacing a secret adds a version. Past 6 active versions across all
  secrets, each costs a few cents a month. Disable old versions in Secret
  Manager.
- The first deploy uploads the source to a small Cloud Storage bucket
  (`run-sources-…`). It's a few MB, far under the free tier.
- `--max-instances=1` caps Cloud Run, so a burst of traffic can't scale up a
  bill.
- To be safe, set a budget alert: **Billing → Budgets & alerts → Create
  budget**, for example $5 with email alerts.

No paid services outside Google Cloud are used.

## Security notes

- **Who can use it:** Claude registers with the server and sends you through
  Google sign-in. The server accepts only verified Google accounts listed in
  `ALLOWED_EMAILS`. Everyone else gets 401. Cloud Run must allow
  unauthenticated *network* access so Claude's servers can reach it; the sign-in
  check happens inside the app.
- **Why Google sign-in, not something simpler:** a static bearer token is
  simpler, but Claude's custom connector expects OAuth, and a long-lived token
  would sit in config. Cloud Run's built-in IAM auth needs Google ID tokens,
  which Claude can't send. Putting Identity-Aware Proxy in front adds a load
  balancer, which isn't free. The built-in Google OAuth proxy costs nothing
  and uses accounts you already have.
- **Where secrets live:** HYDROS keys, the OAuth client secret and the server
  secret are in Secret Manager and reach the container as environment
  variables at start-up. Sign-in records in Firestore are encrypted with a key
  derived from the server secret.
- **Read-only:** use a **Read only** device key even though the code never
  writes. Then a bug can't change your tank.
- The server only talks to `*.coralvuehydros.com` over https and never follows
  redirects, so a bad API response can't send your keys elsewhere.

## Running locally (optional)

For Claude Desktop or Claude Code on a computer, without Cloud Run or sign-in.
Requires Python 3.11 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -c constraints.txt .
```

Then add it to Claude Desktop's `claude_desktop_config.json` (or Claude Code's
`.mcp.json`), using the full path to the venv. You type the keys into that file
yourself, on your own computer:

```json
{
  "mcpServers": {
    "hydros": {
      "command": "/full/path/to/hydros-mcp/.venv/bin/hydros-mcp",
      "env": {
        "MCP_TRANSPORT": "stdio",
        "HYDROS_PROVIDER_KEY": "…",
        "HYDROS_DEVICE_KEY": "…"
      }
    }
  }
}
```

To try the HTTP server on your own machine instead, copy `.env.example` to
`.env`, fill in the keys, and run `.venv/bin/hydros-mcp`. Without sign-in it
only listens on `127.0.0.1`.

## Configuration

All settings come from environment variables. Nothing is read from files in
the repo except an optional, git-ignored `.env` for local runs.

| Variable | Default | Meaning |
|---|---|---|
| `HYDROS_PROVIDER_KEY`, `HYDROS_DEVICE_KEY` | | API keys (Secret Manager on Cloud Run) |
| `HYDROS_API_BASE` | `https://api.coralvuehydros.com` | Must be https on coralvuehydros.com |
| `MCP_TRANSPORT` | `http` | `http` or `stdio` |
| `HOST`, `PORT` | `0.0.0.0`, `8080` | Where to listen |
| `AUTH_MODE` | `google` | `google`, or `none` (only on 127.0.0.1) |
| `BASE_URL` | | The public https URL, used for sign-in redirects |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | | Google OAuth client |
| `ALLOWED_EMAILS` | | Comma-separated Google accounts allowed in |
| `SERVER_SECRET` | | 32+ random characters; signs tokens, encrypts stored state |
| `OAUTH_STORAGE` | `firestore` | `firestore` or `memory` |
| `FIRESTORE_DATABASE` | `(default)` | Firestore database ID |
| `DISPLAY_TZ` | `UTC` | Time zone for timestamps in answers |

## What's untested

- **Nothing has run against a real controller or real keys.** The tests use a
  fake HYDROS API built from CoralVue's reference. Field names may differ
  slightly in practice, above all the exact layout of log points and how
  water change steps show up in the event log. The parser accepts several
  shapes, but expect a small fix after the first real run.
- The Cloud Run deploy, Firestore storage, Secret Manager wiring, Cloud Build
  trigger and `setup.sh` were written to Google's documented commands but
  haven't been run in a real project.
- The full Google sign-in through Claude's custom connector hasn't been run
  end to end. The OAuth endpoints and the 401 for anonymous requests are
  covered by tests.

If something fails, the Cloud Run logs (**Cloud Run → hydros-mcp → Logs**)
show why. HYDROS API errors are passed back to Claude with a plain hint
(bad key, rate limit, no recent state, and so on).

## Not affiliated

This project isn't made or endorsed by CoralVue. HYDROS is CoralVue's
trademark. The unofficial `pyhydros` library uses the HYDROS app's private
cloud and your app password; this project deliberately doesn't.

## License

MIT
