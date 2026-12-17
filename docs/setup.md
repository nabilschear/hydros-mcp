# Setting up your own server

These are the one-time steps for running your own copy on Google Cloud Run
and adding it to Claude. If someone invited you to their server, you don't
need any of this: open their server's address in a browser and sign in; the
page walks you through the rest.

1. [Get your HYDROS API keys](#1-get-your-hydros-api-keys)
2. [Put the code on GitHub](#2-put-the-code-on-github)
3. [Deploy to Cloud Run](#3-deploy-to-cloud-run-one-time), then [save your device key](#save-your-device-key) and [publish the sign-in app](#publish-the-sign-in-app)
4. [Turn on auto-deploy from GitHub](#4-turn-on-auto-deploy-from-github)
5. [Add it to Claude](#5-add-it-to-claude)

Or skip Cloud Run and [run it on your own computer](#running-locally-optional).

## 1. Get your HYDROS API keys

The API needs two keys, sent together on every call.

| Key | What it is | Where to get it |
|---|---|---|
| **Provider key** (`hydros_provider_…`) | Identifies the app calling the API | Request one through the access form on CoralVue's developer site, <https://developers.api.coralvuehydros.com>. CoralVue reviews requests, so approval isn't guaranteed and may take a while. |
| **Device key** | Grants access to one controller | HYDROS app → the menu at the top right → **Device Properties** → **Manage Device Keys** at the bottom of that screen → the round **+** to add a key. On the **Issue Device Key** screen you pick the provider, type a **Key Name** and set **Permissions**. You pick its access there, read or write, and it can't be changed later. **Read only** is the safe choice. Pick write access only if you want Claude to be able to change things on this controller ([what that allows](changing-things.md)). |

Keep both keys somewhere safe (a password manager). The provider key goes
into Cloud Shell in step 3, straight into Google Secret Manager. The device
key never goes to Cloud Shell: once the server is deployed you paste it on the
server's own page ([Save your device key](#save-your-device-key)), the
same way anyone you invite later does. Never put either key in the repo, a
GitHub issue or a chat.

The HYDROS app asks which provider a device key is for, so you can only make
the device key after CoralVue has approved your provider key.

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
   - Asks whether to offer the tools that change a controller (`on` or
     `off`; see [Changing things on the controller](changing-things.md)).
   - Asks for your HYDROS provider key. What you type is hidden and goes
     straight into Secret Manager. It doesn't ask for a device key; you save
     that on the server's page afterwards.
   - Generates a random server secret, which signs sign-in tokens and encrypts
     the stored sign-in state.
   - Deploys the service and prints your **connector URL**.

3. **Making the Google sign-in client** (when the script pauses). In the
   Google Cloud console for the same project:

   1. **APIs & Services → OAuth consent screen** (also called Google Auth
      Platform → Branding/Audience). User type **External**, app name
      `Hydros MCP`, your email as support and developer contact. Add **no
      scopes**. The server only asks for your email address.
   2. Under **Audience → Test users**, add your own Google account. The app
      stays in *Testing* for now: Google won't publish it until it has a home
      page and a privacy policy, and the server serves those itself, so they
      only exist after the first deploy. You publish it at the end
      ([Publish the sign-in app](#publish-the-sign-in-app)).
   3. **APIs & Services → Credentials → Create credentials → OAuth client
      ID.** Type **Web application**, name `hydros-mcp`. Under *Authorized
      redirect URIs* paste the two addresses the script printed, which look
      like:

      ```
      https://hydros-mcp-123456789012.us-west1.run.app/auth/callback
      https://hydros-mcp-123456789012.us-west1.run.app/setup/callback
      ```

      The first is for Claude's sign-in, the second for the server's own page
      (where everyone asks for access and saves their own key). If you made the
      client before that page existed, open it and add the second one.

   4. Copy the Client ID and Client secret into the script when it asks.

When it finishes, open `https://…run.app/health` in a browser. It should show
`{"ok": true, "revision": "…"}`, where the revision is the version of the
service that answered, so after a deploy you can see the new one is live. (Not `/healthz`: Cloud Run keeps that address for itself and
answers it with Google's own "404" page even when the server is fine.)

### Save your device key

The server has no device key of its own. Every account, yours included, uses
only the key it saved on the server's page:

1. In the HYDROS app, make a device key for your provider (step 1).
2. Open `https://…run.app/` and sign in with your Google account. You're
   on the list, so the page opens at the **Device key** step.
3. Paste the key and press **Save key**. The server checks it with one read
   call, then stores it encrypted. It's never shown back.

Until you do this, the tools answer that no device key is saved and point to
that page. You can replace or delete your key there any time (**Change** next
to the saved key).

**Coming from an earlier version?** The server used to read the owner's
device key from a `hydros-device-key` secret. It doesn't any more: after you
deploy this version, save your key as above, then re-run
`bash deploy/setup.sh` (same answers, `n` when it asks to replace a secret).
That takes the old setting off the service and offers to delete the old
secret. Or do just those two things yourself:

```bash
gcloud run services update hydros-mcp --region us-west1 --remove-secrets HYDROS_DEVICE_KEY
gcloud secrets delete hydros-device-key
```

### Publish the sign-in app

Once the server is deployed, it serves two public pages that Google asks for:
a home page at `https://…run.app/` and a privacy policy at
`https://…run.app/privacy`. Open both to check they load, then in the Google
Cloud console:

1. **Google Auth Platform → Branding.** Under *App domain*, set
   **Application home page** to your service address with a trailing slash,
   and **Application privacy policy link** to the same address plus
   `/privacy`:

   ```
   https://hydros-mcp-123456789012.us-west1.run.app/
   https://hydros-mcp-123456789012.us-west1.run.app/privacy
   ```

   Leave the logo and the terms of service link empty: a logo makes Google
   want brand verification. Save.
2. **Google Auth Platform → Audience → Publish app**, so it's *In
   production*. Because the app asks only for `openid` and `email`, Google
   doesn't review it, and nobody gets in unless the server's own allow-list
   says so (you manage that on the [admin page](sharing.md#the-admin-page)).

This is what keeps you out of the console later: in *Testing*, Google makes
you add every person as a test user by hand (there's no API for it), and may
ask you to sign in to the connector again about once a week. Until you
publish, the connector still works for you as a test user.

The privacy page describes what this code stores. If you change what the
server keeps, update `src/hydros_mcp/public_pages.py` too. The pages link to
the source code and its issues page for contact; set `SOURCE_URL` if you run
your own fork.

**Changing settings later:** use the [admin page](sharing.md#the-admin-page) at
`https://…run.app/admin` to add or remove people and to replace the provider
key, and the **My setup** tab at `https://…run.app/` to replace your own
device key. Re-running `bash deploy/setup.sh` (answer `y` when it asks to
replace a secret) still works, and is the way to replace the Google client
secret. The server secret has its own steps:
[Replacing the server secret](security.md#replacing-the-server-secret).

## 4. Turn on auto-deploy from GitHub

After this, every push to `main` runs the tests and, if they pass, deploys the
new version. It uses Cloud Build, not GitHub Actions.

GitHub tells Cloud Build about each push through a webhook, and the build then
downloads `main` itself. (Cloud Build's own GitHub connection isn't used: its
source fetch can't read a repository that uses Git's SHA-256 object format,
which this one does, and fails with "couldn't find remote ref".)

1. In Cloud Shell, from the repo folder:

   ```bash
   git pull
   bash deploy/auto-deploy.sh
   ```

   It creates a secret and an API key for the webhook address and a Cloud
   Build trigger named `hydros-mcp-deploy-hook` that holds a copy of
   `cloudbuild.yaml`. If it finds the older trigger `hydros-mcp-deploy` from
   the GitHub connection, it offers to delete it.
2. The script saves a long address in `~/hydros-mcp-webhook-address.txt`
   and doesn't show it on screen. Show it with
   `cat ~/hydros-mcp-webhook-address.txt`, then in the GitHub repo go to
   **Settings → Webhooks → Add webhook** and fill in:
   - **Payload URL:** that address
   - **Content type:** `application/json`
   - **Secret:** leave empty
   - **Which events:** Just the push event

   Then delete the file: `rm ~/hydros-mcp-webhook-address.txt && clear`.
3. Test it: push or merge any small change to `main`, then watch **Cloud
   Build → History**. GitHub's webhook page also shows each delivery and
   Cloud Build's answer under **Recent Deliveries**.

Good to know:

- Treat the webhook address like a password. Whoever has it can start a build,
  but a build only ever tests and deploys what is already on `main` of the
  repo the trigger was created for, whatever the request says. Pushes to other
  branches, pull requests and forks start nothing.
- To replace the address, delete the secret (`gcloud secrets delete
  hydros-mcp-deploy-hook`), run the script again and put the new address in
  the GitHub webhook.
- The trigger holds its own copy of `cloudbuild.yaml`. After changing that
  file, run `bash deploy/auto-deploy.sh` again; the address stays the same.
- The build only swaps the container image. Keys, allowed emails and other
  settings stay on the Cloud Run service, so the build never sees them.
- If you connected the Cloud Build GitHub App for an earlier version of these
  steps, nothing here uses it and you can uninstall it on GitHub.

## 5. Add it to Claude

1. In Claude (web or desktop): **Settings → Connectors → Add custom
   connector**.
2. Name: `Hydros`. URL: your connector URL, ending in `/mcp`:

   ```
   https://hydros-mcp-123456789012.us-west1.run.app/mcp
   ```

3. Click **Connect**. A Google sign-in opens. Pick the account you allowed in
   step 3 and approve. Any other account is turned away.
   If you haven't [saved your device key](#save-your-device-key) yet, do
   that first, or the tools will only tell you no key is saved.
4. The connector then works on Claude web, the phone apps and desktop.

Try: *"Using Hydros, show me which inputs changed state the most in the last
two weeks."*

**Other assistants.** ChatGPT, Gemini, Grok, Perplexity, Mistral, Copilot
Studio, Cursor and VS Code connect the same way: give them the same address
and sign in with Google. Your server's page (the **Connect** step) says
where each one keeps its "add a connector" screen. Only Claude has been tried
from start to finish so far. An assistant that isn't on the built-in list
needs its return address in `EXTRA_REDIRECT_URIS`
([Settings](reference.md), [Security](security.md)).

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

A local run has no sign-in and no setup page, so this is the one place the
device key comes from a setting (`HYDROS_DEVICE_KEY`). The Cloud Run server
ignores that setting.

---

[Back to the README](../README.md)
