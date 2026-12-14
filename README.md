<p align="center"><img src="src/hydros_mcp/static/logo.png" alt="Hydros MCP logo" width="128" height="128"></p>

# hydros-mcp

An [MCP](https://modelcontextprotocol.io) server for CoralVue HYDROS reef
controllers. It lets Claude read your controller's live state, sensor
history, and event log, so you can ask things like *"which level sensors have
been flapping this month?"* or *"how long did each water change drain run last
week?"*. With a device key that has write access it can also change a few
things when you ask: override an output, clear an override, send an output's
one-off command, or switch the operating mode
(see [Changing things on the controller](#changing-things-on-the-controller)).

**Unofficial.** This is an independent open source project. It is not
affiliated with, made by or endorsed by CoralVue
(see [Not affiliated](#not-affiliated)).

It runs on Google Cloud Run behind Google sign-in that only lets in the Google
accounts you list, and you add it to Claude as a custom connector (web, phone,
desktop). One server can also serve a few friends: each signs in with Google
and saves their own device key, so each reaches only their own tank
(see [Sharing with other reef keepers](#7-sharing-with-other-reef-keepers)).
After the first deploy, an [admin page](#8-the-admin-page) in the browser
(phone included) handles who's allowed in and key changes, so Cloud Shell is
only needed once.

- **Read-only unless you choose otherwise:** HYDROS fixes each device key as
  read or write when you create it. With a **Read only** key the API itself
  refuses every change, whatever the code or Claude does. Changes are possible
  only for a person who made their key with write access, and you can remove
  the write tools from the server altogether with `WRITE_TOOLS=off`.
- **Official API:** it uses CoralVue's public HYDROS API
  (`api.coralvuehydros.com`). It does not use your HYDROS app password.
- **Only Google Cloud:** hosting, sign-in, secrets, builds and the dev
  environment all run in Google Cloud. Expected cost is about $0 a month (see
  [Costs](#costs)). The one thing outside it is free: GitHub runs the tests
  and a dependency audit on each pull request (see
  [Checks on pull requests](#checks-on-pull-requests)).

> **Barely tested against a real controller.** The server was built from
> CoralVue's API reference and tested against a fake API; the reading tools
> have since run on one real system. See [What's untested](#whats-untested).

---

## Contents

1. [Get your HYDROS API keys](#1-get-your-hydros-api-keys)
2. [Put the code on GitHub](#2-put-the-code-on-github)
3. [Deploy to Cloud Run](#3-deploy-to-cloud-run-one-time), then [save your device key](#save-your-device-key) and [publish the sign-in app](#publish-the-sign-in-app)
4. [Turn on auto-deploy from GitHub](#4-turn-on-auto-deploy-from-github)
5. [Add it to Claude](#5-add-it-to-claude)
6. [Working on the code from anywhere](#6-working-on-the-code-from-anywhere)
7. [Sharing with other reef keepers](#7-sharing-with-other-reef-keepers)
8. [The admin page](#8-the-admin-page)

Also: [Tools](#tools) · [Costs](#costs) · [Security notes](#security-notes) ·
[Running locally](#running-locally-optional) · [What's untested](#whats-untested)

---

## 1. Get your HYDROS API keys

The API needs two keys, sent together on every call.

| Key | What it is | Where to get it |
|---|---|---|
| **Provider key** (`hydros_provider_…`) | Identifies the app calling the API | Request one through the access form on CoralVue's developer site, <https://developers.api.coralvuehydros.com>. CoralVue reviews requests, so approval isn't guaranteed and may take a while. |
| **Device key** | Grants access to one controller | HYDROS app → your controller → **Device Properties** → **Manage API Keys** → create a key. You pick its access there, read or write, and it can't be changed later. **Read only** is the safe choice. Pick write access only if you want Claude to be able to change things on this controller ([what that allows](#changing-things-on-the-controller)). |

Keep both keys somewhere safe (a password manager). The provider key goes
into Cloud Shell in step 3, straight into Google Secret Manager. The device
key never goes to Cloud Shell: once the server is deployed you paste it on the
server's own setup page ([Save your device key](#save-your-device-key)), the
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
     `off`; see [Changing things on the controller](#changing-things-on-the-controller)).
   - Asks for your HYDROS provider key. What you type is hidden and goes
     straight into Secret Manager. It doesn't ask for a device key; you save
     that on the setup page afterwards.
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

      The first is for Claude's sign-in, the second for the setup page where
      everyone saves their own key. If you made the client before the setup
      page existed, open it and add the second one.

   4. Copy the Client ID and Client secret into the script when it asks.

When it finishes, open `https://…run.app/health` in a browser. It should show
`{"ok": true, "revision": "…"}`, where the revision is the version of the
service that answered, so after a deploy you can see the new one is live. (Not `/healthz`: Cloud Run keeps that address for itself and
answers it with Google's own "404" page even when the server is fine.)

### Save your device key

The server has no device key of its own. Every account, yours included, uses
only the key it saved on the setup page:

1. In the HYDROS app, make a device key for your provider (step 1).
2. Open `https://…run.app/setup` and sign in with your Google account.
3. Paste the key and press **Save key**. The server checks it with one read
   call, then stores it encrypted. It's never shown back.

Until you do this, the tools answer that no device key is saved and point to
the setup page. You can replace or delete your key there any time.

**Coming from an earlier version?** The server used to read the owner's
device key from a `hydros-device-key` secret. It doesn't any more: after you
deploy this version, save your key on the setup page as above, then re-run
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
   says so (you manage that on the [admin page](#8-the-admin-page)).

This is what keeps you out of the console later: in *Testing*, Google makes
you add every person as a test user by hand (there's no API for it), and may
ask you to sign in to the connector again about once a week. Until you
publish, the connector still works for you as a test user.

The privacy page describes what this code stores. If you change what the
server keeps, update `src/hydros_mcp/public_pages.py` too. The pages link to
the source code and its issues page for contact; set `SOURCE_URL` if you run
your own fork.

**Changing settings later:** use the [admin page](#8-the-admin-page) at
`https://…run.app/admin` to add or remove people and to replace the provider
key, and the setup page at `https://…run.app/setup` to replace your own
device key. Re-running `bash deploy/setup.sh` (answer `y` when it asks to
replace a secret) still works, and is the way to replace the Google client
secret. The server secret has its own steps:
[Replacing the server secret](#replacing-the-server-secret).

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

### Checks on pull requests

Separately from the deploy, GitHub Actions (`.github/workflows/tests.yml`)
runs the tests and a dependency audit (`pip-audit` over the pinned versions
in `constraints.txt`) on every pull request and every push to `main`, and
once a week so a newly published advisory shows up even when nothing is
pushed. The result appears as a green tick or red cross on the pull request.
It is free for a public repository, only checks, never deploys, and holds no
secrets: a pull request from a fork runs with a read-only token and can't
reach your Google Cloud project.

Two optional switches in the repository's **Settings** make it stronger:
**Advanced Security → Dependabot alerts** emails you when a dependency gets
an advisory, and adding the `Tests` and `Dependency audit` checks as required
in the `main` ruleset stops a pull request merging while either is red.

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

## 7. Sharing with other reef keepers

One server can serve a few people. Each person signs in with their own Google
account and saves their own device key on the server's setup page. Every
tool call then uses the caller's own key, so nobody can read or change
anyone else's tank, and each controller keeps its own HYDROS rate limits.
Each person decides for their own tank whether the key is **Read only** or
has write access.

**How keys are chosen**

| Who | Which device key |
|---|---|
| Everyone on the allow-list, you included | Only the one they saved at `/setup`. Until then, tools answer with a message pointing them to the setup page. |

There is no default or shared device key, and being the owner or an admin
doesn't come with one.

**Before you invite anyone, check with CoralVue.** Your provider key is tied to
you, and CoralVue's pages leave some of this open (as of December 2026):

- The access page says *"API use is subject to the HYDROS API Terms of
  Service"* but doesn't link them, and says nothing about apps that serve
  people other than the provider. Your provider key request described what you
  planned to build and who it would serve; if that was just you, tell them
  you'd like to share it with a few friends.
- Individuals can get an *unlisted* provider key. It isn't documented whether
  other owners can pick an unlisted provider when they make a device key in
  the HYDROS app. If they can't, ask CoralVue to make yours selectable by them.
- API access is free for up to **20 billable device keys per provider key**
  (a key counts once it makes a call), and the free access is stated through
  **December 31, 2026**. What applies after that isn't published.
- Rate limits are per device, not per provider, so friends don't eat into your
  allowance.

**Letting a friend in** (about five minutes):

1. **Add their Google account** on the [admin page](#8-the-admin-page):
   type it under *Add a Google account*. It works at once.
2. **Only if your Google sign-in app is still in *Testing*:** also add them as
   a test user in the console (**Google Auth Platform → Audience → Test
   users**; the admin page links there). Google has no API for this list.
   Publishing the app once ends this step for good (see
   [Publish the sign-in app](#publish-the-sign-in-app)).
3. **Send them the setup guide,** `https://…run.app/guide`. The server serves
   it itself; it walks them through the steps below and shows the two
   addresses they need, the setup page (`/setup`) and the connector URL
   (`/mcp`). Set `PROVIDER_NAME` if you want it to name your provider.
4. **They make a device key** in the HYDROS app: their controller →
   **Device Properties → Manage API Keys** → add a key, pick **your provider**,
   choose **Read only** (or write access, if they want Claude to be able to
   change things on their controller).
5. **They open the setup page**, sign in with the Google account you added,
   and paste the key. The server checks it with one read call, then stores it
   encrypted. They can replace or delete it there any time, and can revoke it
   in the HYDROS app.
6. **They add the connector in Claude** (step 5 above) and sign in with the
   same Google account.

To remove someone, press **Remove** next to them on the admin page. Their
tool calls stop at once and their saved device key is deleted from the server.
Ask them to revoke the key in the HYDROS app too.

**What your friends should know:** you run the server and hold its secret, so
in principle you could decrypt the keys it stores. A **Read only** key limits
that to reading their tank's data; a key with write access would also let its
holder override outputs and switch modes on their controller. They can revoke
either kind whenever they like.

**About publishing the Google sign-in app.** *In production* lets anyone on
the server's allow-list sign in without being a listed test user; the
allow-list still decides who gets in, and everyone else is turned away. Per
Google's documentation, an app that asks only for `openid` and `email`
doesn't need Google's security review. Publishing needs a home page and a
privacy policy link, which the server serves itself at `/` and `/privacy`.
Showing a logo would need brand verification, which this setup skips, so
Google's consent screen may show the server's address instead of "Hydros
MCP". That's cosmetic.

## 8. The admin page

`https://…run.app/admin`, from any browser. Only admins can open it:
`ADMIN_EMAILS` on the Cloud Run service, or by default the owner (the first
address in `ALLOWED_EMAILS`). It uses the same Google sign-in as the setup
page, so it needs no extra redirect URI, and an admin session lasts an hour.

| You can | How |
|---|---|
| See everyone who can sign in | Each row shows whether they saved a device key (and for which controller), and when they last used a tool |
| Let someone in | *Add a Google account*. Works at once |
| Take someone out | **Remove**. Stops their tool calls at once and deletes their saved key |
| Delete someone's saved key without removing them | **Delete key** |
| Replace the HYDROS provider key | Paste it under *HYDROS provider key*. It's checked with one read of your controller first |
| Go back to the Secret Manager provider key | **Go back to the Secret Manager key** |
| Replace your own device key | The [setup page](#7-sharing-with-other-reef-keepers) link at the bottom |

What it can't do, and why:

- **Make someone an admin.** Admins come only from `ADMIN_EMAILS` (a Cloud
  Run setting), so a bug or a stolen admin session can't add admins.
- **Edit Google's test user list.** Google has no API for it (the old IAP
  OAuth Admin API never covered test users and was shut down in March 2026).
  Publish the sign-in app once instead ([see here](#publish-the-sign-in-app)), or add test users in the
  console; the page links there.
- **Replace the Google client secret or the server secret.** The client
  secret has to be made in the console anyway (re-run `setup.sh` for it), and
  the server secret is what protects everything this page saves, so it is
  changed from Cloud Shell:
  [Replacing the server secret](#replacing-the-server-secret).

**How the allow-list is stored.** `ALLOWED_EMAILS` seeds it the first time
the server starts. From then on it lives in Firestore, encrypted like the
device keys, and the admin page is where it changes. Changing
`ALLOWED_EMAILS` later has no effect, so removing someone on the page sticks
across restarts and deploys.

**Why the provider key isn't written back to Secret Manager.** That would mean
giving the running server permission to add secret versions, and a new version
only takes effect when Cloud Run starts a new instance. Instead a replacement
key is stored in Firestore, encrypted with a key derived from the server
secret, exactly like everyone's device keys, and it wins over the Secret
Manager value until you press *Go back*. The running server's permissions don't
change at all: it can still only read its own secrets and use Firestore. The
cost of this choice: a replaced provider key is protected by the server secret
rather than by Secret Manager's access controls, the same protection
everyone's device keys already have.


---

## Tools

These tools only read, and work with any device key.

| Tool | What it answers |
|---|---|
| `hydros_device_info` | Which controller the key reaches |
| `hydros_current_state` | Live inputs, outputs, alerts, Wi-Fi and SD card health (`section` = summary, inputs, outputs, health, alerts) |
| `hydros_list_series` | Every logged sensor and output name, with when each was first and last seen |
| `hydros_history` | Min, max, average, latest and gaps for up to 20 series over hours or days. Picks 10-minute, 2-hour or daily resolution by range. Names match whatever their capitals, and a renamed series comes back as one |
| `hydros_on_periods` | Each on/off run of an output or switch (e.g. a water change drain or fill), with shortest, longest, average, median, and runs under a minute |
| `hydros_sensor_flapping` | Ranks switches and level sensors by how often they really change state, and how quickly. Good for spotting a failing float or optical sensor. Inputs log their unchanged value about hourly; those repeats are not counted |
| `hydros_events` | The event log: what each schedule did (water change and top-off steps, doses with amounts), boots and resets, filterable by text. HYDROS does not log alerts; `hydros_current_state` shows the ones active now |
| `hydros_overrides` | Manual overrides currently in effect |
| `hydros_controls` | Everything that can be controlled: each output and channel with its type and range, the one-off commands it offers, the operating modes, and any override in place |

These tools change the controller. They need a device key created with write
access, and are left out entirely when `WRITE_TOOLS=off`.

| Tool | What it does |
|---|---|
| `hydros_set_override` | Forces one output on, off or to a level. It stays that way until the override is cleared |
| `hydros_clear_override` | Removes the override on one output, so it follows its schedule again |
| `hydros_send_command` | Sends one of the one-off commands an output offers (for example starting a test) |
| `hydros_set_mode` | Switches the operating mode (for example Feeding, Water Change, Normal) |

Example questions:

- "Are any of my level sensors flapping? Compare the last 3 days to the month."
- "How long did each auto water change drain and fill take over the past 2
  weeks? Which ones were slowest?"
- "Show the event log for the last water change."
- "What's alarming right now?"
- "Put the tank in Feeding mode." (write access)
- "Turn the skimmer off until I say, then tell me what you changed." (write access)

## Changing things on the controller

HYDROS's API has three write calls, and the write tools use exactly those:
set an override on an output, clear one override, and send an output a one-off
command (which is also how the operating mode is switched). Nothing here can
change schedules, settings, alert limits or how an output is configured, and
nothing can clear every override at once; the API reference lists no calls for
those.

**It only works with a write key.** A device key is read or write from the
moment it's created. A **Read only** key gets a refusal from HYDROS and
nothing changes; the tool says so and explains the fix. To move from reading
to writing, make a new device key with write access in the HYDROS app, save
it in place of the old one on the setup page, and revoke the old key.

**The key is the whole choice.** The server has no second switch: each
person picks read or write when they make their key in the HYDROS app, and
that is what Claude gets. HYDROS's API has no read call that says which kind
a key is, and the server never sends a change to find out. It learns it from
HYDROS's answer the first time that person asks for a change: accepted means
a write key, "this device key is read-only" means a read key. From then on
the setup page shows which it is, the admin page shows it beside each
person, and a key known to be read-only is refused by the server itself
without another call to HYDROS. Saving a replacement key starts over. To go
back to reading only, replace a write key with a Read only one and revoke the
old key in the app.

**Read this before you make a write key.** CoralVue's API reference says
overrides are applied *without the controller's own safety checks*, and that
an incorrect override may damage equipment or harm livestock. An override
also has no end time: the output ignores its schedule and automatic control
until the override is cleared, here or in the HYDROS app. A heater forced on,
or a return pump forced off and forgotten, is a real risk to a tank.

What the server does about that:

- Every write tool is marked as one that changes things, so Claude's apps
  can ask you before each call. If the app offers to always allow these
  tools, leaving it on "ask each time" is strongly recommended.
- Before anything is sent, the request is checked against what the controller
  itself reports can be controlled: the output must exist (by its exact name
  or key), an on/off output only takes true or false, a level must be inside
  the output's range, and a command must be one the output lists. Anything
  else is refused without calling HYDROS.
- A write is sent once and never retried. The tool waits about five seconds
  for the controller to confirm and reports whether it did. An override sent
  while the controller is offline is held by HYDROS and applied when it
  reconnects; a command or mode change sent while it's offline is dropped.
- One output per call, and a person's write key only ever reaches that
  person's own controller.
- Each person can send at most 6 changes a minute and 30 an hour (set with
  `WRITE_LIMIT_PER_MINUTE` and `WRITE_LIMIT_PER_HOUR`; 0 switches a limit
  off). Past that the server refuses without calling HYDROS, so an assistant
  stuck in a loop can't keep switching equipment. Clearing an override is
  never limited, because it hands the output back to its own schedule.
- Every attempt is written to the log (see "What the logs hold"), so you can
  see afterwards what was changed, by whom and whether the controller
  confirmed it.
- The server's instructions tell Claude to change something only when you ask
  for that change, never because of text it read in a log or an event.

**To run the server strictly read-only**, set `WRITE_TOOLS=off`. The four
write tools then aren't offered at all, even to people with a write key:

```bash
gcloud run services update hydros-mcp --region=us-west1 --update-env-vars=WRITE_TOOLS=off
```

(`deploy/setup.sh` also asks, so a later rerun keeps your choice.) Level
values use HYDROS's own scale, which the API reference doesn't name; where an
output's range is 0 to 10000 it appears to be hundredths of a percent.

**HYDROS API limits** (per device, shared by every key for that device, set
by CoralVue): history 20 calls a minute, live state 10 a minute, state
sessions 5 an hour. The server caches the
live state for 30 seconds and reuses one state session for up to 6 hours,
stored encrypted in Firestore so restarts don't burn sessions. HYDROS refuses
a history request that would return more than roughly 10,000 points; the
server then fetches the range in shorter pieces, at most 12 requests for one
question. The server also paces its own reads for each controller a little
under those limits (history 18 a minute, live state 8, outputs and overrides
8, new state sessions 4 an hour), so the HYDROS app and any other key for the
same controller keep some room. A read that has to wait for a free slot waits
up to 20 seconds; past that Claude is told how long to wait and nothing is
sent. The count is kept in memory, so it starts again after a restart, and it
never holds up a change. Logs are kept
33 days at 10-minute detail, 93 days at 2-hour detail and for events, and 365
days at daily detail.

## Costs

Everything here fits in Google Cloud's free tiers for one person's use, so
expect **$0 to under $1 a month**. The free tier figures below are Google's
published allowances; check the pricing pages if they matter to you.

| Service | Your use | Free each month |
|---|---|---|
| Cloud Run | A few hundred requests; scales to zero, 1 instance max | 2 million requests, 180,000 vCPU-seconds, 360,000 GiB-seconds |
| Firestore | A few reads and writes per sign-in and per state session, one read per tool call to find the caller's key, an allow-list read at most every 30 seconds, and a last-used write at most every 10 minutes per person | 1 GiB stored, 50,000 reads and 20,000 writes a day |
| Secret Manager | 3 secrets, read when the server starts | 6 active secret versions, 10,000 accesses |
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
  the allow-list (seeded from `ALLOWED_EMAILS`, edited on the admin page).
  Everyone else gets 401. The setup page uses its own
  Google sign-in (with PKCE) and the same allow-list. Cloud Run must allow
  unauthenticated *network* access so Claude's servers can reach it; the sign-in
  check happens inside the app.
- **Why Google sign-in, not something simpler:** a static bearer token is
  simpler, but Claude's custom connector expects OAuth, and a long-lived token
  would sit in config. Cloud Run's built-in IAM auth needs Google ID tokens,
  which Claude can't send. Putting Identity-Aware Proxy in front adds a load
  balancer, which isn't free. The built-in Google OAuth proxy costs nothing
  and uses accounts you already have.
- **Where secrets live:** the HYDROS provider key, the OAuth client secret and
  the server secret are in Secret Manager and reach the container as
  environment variables at start-up. Sign-in records in Firestore are
  encrypted with a key derived from the server secret.
- **Device keys (everyone's, the owner's too):** stored in Firestore (`hydros_device_keys`),
  encrypted with their own key derived from the server secret, under a keyed
  hash of the email address rather than the address. The setup page never
  shows a saved key back, keys are never logged, and a tool only ever uses the
  signed-in caller's own key. Each device key also gets its own cached state
  session.
- **How many keys:** the server holds at most `MAX_DEVICE_KEYS` device keys
  (20 unless you change it), one per person. When it is full, nobody new can
  save a key until one is deleted; replacing your own key always works. The
  admin page shows the count. CoralVue's API terms count device keys per
  provider key, so read them before raising the number.
- **Home, guide and privacy pages** (`/`, `/guide`, `/privacy`): static, public, no cookies,
  nothing read from the request, same security headers as the other pages.
  They show no addresses, keys or project details.
- **Logo** (`/logo.svg`, `/logo.png`, `/favicon.ico`): the two image files in
  `src/hydros_mcp/static/`, served by the server itself, so every page shows
  the logo and a browser tab icon without loading anything from another
  host. The pages' content security policy allows images from the server's
  own address only. The server also gives MCP clients these two addresses as
  its icon.
- **Setup and admin pages:** signed, HttpOnly, Secure cookies scoped to
  `/setup` or `/admin` (separate cookies, so a setup session never opens the
  admin page), a per-session CSRF token and an Origin check on every form,
  `no-store` caching and a strict Content Security Policy. A form post bigger
  than a few kilobytes is dropped while it is being read, before sign-in is
  even checked. Messages on the
  admin page come from fixed codes, so a crafted link can't put words on it.
- **Allow-list and admin data:** the allow-list, any replacement provider key
  and last-used times are in Firestore (`hydros_admin`, `hydros_usage`),
  encrypted with their own key derived from the server secret. Last-used times
  are stored under the same keyed hash as device keys, not the address. Logs
  record that an admin did something, never which address or key.
- **Read or write:** use a **Read only** device key unless you want Claude to
  change things. Then nothing, including a bug or a mistaken request, can
  change your tank, because HYDROS itself refuses. With a write key, see
  [Changing things on the controller](#changing-things-on-the-controller);
  `WRITE_TOOLS=off` removes the write tools for everyone on the server.
- The server only talks to `*.coralvuehydros.com` over https and never follows
  redirects, so a bad API response can't send your keys elsewhere.

### Clearing out expired sign-in records

Sign-in records and the HYDROS state session all expire, and the server stops
using one the moment it does. Firestore doesn't delete it, though, so without
this step expired records pile up for good (a few per sign-in; small, but they
are still there). Each record that expires also carries the moment in a
timestamp field, `expireAt`, set an hour after the expiry. Tell Firestore to
delete by that field, once, in Cloud Shell:

```bash
for c in mcp-upstream-tokens mcp-oauth-proxy-clients mcp-oauth-transactions mcp-consent-csrf-tokens mcp-authorization-codes mcp-jti-mappings mcp-refresh-tokens mcp-rotated-refresh-tokens mcp-ended-grants hydros_session; do
  gcloud firestore fields ttls update expireAt --collection-group="$c" --enable-ttl --async
done
```

Firestore then removes each record within about a day of that time. Device
keys, the allow-list and last-used times never expire, carry no `expireAt`
field and are not in the list, so this can't touch them. Google charges for
these deletes, about one cent per 100,000 when this was written, so a few per
sign-in comes to nothing you would notice. Records written before the server
added the field have none, so the policy leaves them where they are.

### Replacing the server secret

The server secret signs sign-in tokens and page cookies, encrypts everything
kept in Firestore, and keys the hash each person's records are filed under.
Replace it if it may have been seen by someone else. Done as below, nobody
loses a saved device key, and the allow-list, a replaced provider key and
last-used times all stay. **Everyone does have to sign in again**: each person
reconnects the connector in Claude with Google, and the setup and admin pages
ask for a new sign-in. That can't be avoided, because the tokens and cookies
were signed with the old secret.

1. In Cloud Shell, note which version is in use, add a new one, and start a
   revision that uses the new one while still knowing the old one:

   ```bash
   OLD="$(gcloud secrets versions list hydros-mcp-server-secret --filter='state=ENABLED' --sort-by='~createTime' --limit=1 --format='value(name.basename())')"
   openssl rand -base64 48 | tr -d '\n' | gcloud secrets versions add hydros-mcp-server-secret --data-file=-
   gcloud run services update hydros-mcp --region=us-west1 \
     --update-secrets="SERVER_SECRET=hydros-mcp-server-secret:latest,SERVER_SECRET_PREVIOUS=hydros-mcp-server-secret:${OLD}"
   echo "The old version is ${OLD}"
   ```

2. Sign in to the admin page and open it once. Listing everyone reads each
   saved device key, last-used time, the allow-list and the provider key, and
   every record read this way is saved again under the new secret.
3. A day or so later, take the old secret away (use the number step 1 printed):

   ```bash
   gcloud run services update hydros-mcp --region=us-west1 --remove-secrets=SERVER_SECRET_PREVIOUS
   gcloud secrets versions disable OLD_VERSION_NUMBER --secret=hydros-mcp-server-secret
   ```

While `SERVER_SECRET_PREVIOUS` is set, the server reads a record with the new
secret first and falls back to the old one, then saves it again under the new
one. Nothing new is ever signed or encrypted with the old secret. The server
logs a warning at start-up for as long as the setting is there.

Things to know:

- **Don't skip `SERVER_SECRET_PREVIOUS`.** With only a new secret, saved device
  keys are not found (everyone has to save theirs again) and the server stops
  with an error when it reads the allow-list, rather than quietly resetting it
  to `ALLOWED_EMAILS`. Putting the old version back fixes it; Secret Manager
  keeps old versions until you destroy them.
- Sign-in records that neither secret can read count as missing, so the worst
  case there is one more sign-in.
- In the record of changes, each person's ID is a hash keyed with the secret,
  so everyone's ID changes at the switch. The admin page shows the new ones.
- Re-running `deploy/setup.sh` sets the service's secrets afresh, which drops
  `SERVER_SECRET_PREVIOUS`. Don't re-run it between steps 1 and 3.
- If the secret leaked together with a copy of the Firestore data, the device
  keys in that copy can be read. Ask people to delete those keys in the HYDROS
  app and save new ones.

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

## Configuration

All settings come from environment variables. Nothing is read from files in
the repo except an optional, git-ignored `.env` for local runs.

| Variable | Default | Meaning |
|---|---|---|
| `HYDROS_PROVIDER_KEY` | | The provider key (Secret Manager on Cloud Run) |
| `HYDROS_DEVICE_KEY` | | Local runs only (`stdio`, or `AUTH_MODE=none`): the one controller's device key. Ignored when Google sign-in is on, where everyone saves their own key at `/setup` |
| `HYDROS_API_BASE` | `https://api.coralvuehydros.com` | Must be https on coralvuehydros.com |
| `MCP_TRANSPORT` | `http` | `http` or `stdio` |
| `HOST`, `PORT` | `0.0.0.0`, `8080` | Where to listen |
| `AUTH_MODE` | `google` | `google`, or `none` (only on 127.0.0.1) |
| `WRITE_TOOLS` | `on` | `on` offers the tools that change the controller (they still need a device key with write access); `off` leaves only the read tools |
| `WRITE_LIMIT_PER_MINUTE` | `6` | The most changes one person can send in a minute (clearing an override is never limited); `0` for no limit |
| `WRITE_LIMIT_PER_HOUR` | `30` | The same, per hour |
| `MAX_DEVICE_KEYS` | `20` | The most device keys the server holds, one per person; `0` for no cap |
| `BASE_URL` | | The public https URL, used for sign-in redirects and for every address the server shows (the setup guide's included). Moving to another domain means changing this and the redirect URIs on the Google OAuth client |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | | Google OAuth client |
| `ALLOWED_EMAILS` | | Comma-separated Google accounts allowed in. Seeds the allow-list on first start; after that it's edited on the admin page |
| `ADMIN_EMAILS` | `OWNER_EMAILS` | Accounts that may open `/admin`. Always allowed in, and can't be removed from the page |
| `GOOGLE_CLOUD_PROJECT` | | Project ID, only used to link the admin page to the right console page. `setup.sh` sets it |
| `OWNER_EMAILS` | first of `ALLOWED_EMAILS` | The owner's account(s). Only the default for `ADMIN_EMAILS`; it gives no device key |
| `SERVER_SECRET` | | 32+ random characters; signs tokens, encrypts stored state |
| `SERVER_SECRET_PREVIOUS` | | Only while [replacing the server secret](#replacing-the-server-secret): the old one, so records saved under it are still read and moved to the new one |
| `OAUTH_STORAGE` | `firestore` | `firestore` or `memory` |
| `FIRESTORE_DATABASE` | `(default)` | Firestore database ID |
| `DISPLAY_TZ` | `UTC` | Time zone for timestamps in answers |
| `SOURCE_URL` | this project's GitHub page | Source code linked from the home and privacy pages; its `/issues` page is the contact. Must be https |
| `PROVIDER_NAME` | | The provider name people see in the HYDROS app when they make a device key for this server. Only shown on the setup guide (`/guide`); without it the guide says "this server's provider" |

## What's untested

- **The reading tools have run on one real system, and little else has.** The
  tests use a fake HYDROS API built from CoralVue's reference. That first
  real run showed what the reference doesn't say: a week of on/off history
  is too much for one request, inputs log their unchanged value about hourly,
  a renamed input keeps its old spelling in the series list, and the event
  log holds schedule steps but no alerts. The handling of each was then
  written and tested against the fake API only, so expect another small fix
  or two on other controllers.
- **The write tools have never changed a real controller.** They were built
  from CoralVue's API reference and tested against a fake API that follows it.
  Unproven in practice: the exact wording HYDROS uses when it refuses a
  read-only key (the tool recognises the wording in the reference and
  otherwise passes HYDROS's own message through), how the controller's
  confirmation ("receipt") looks, what the control list contains on a real
  system, and what scale level values use. Try the first write on something
  harmless, such as a light, and check it in the HYDROS app.
- The Cloud Run deploy, Firestore storage, Secret Manager wiring and
  `setup.sh` were written to Google's documented commands but haven't been
  run in a real project.
- Replacing the server secret (`SERVER_SECRET_PREVIOUS`) is tested against
  in-memory and fake Firestore stores only. The Cloud Shell commands for it
  follow Google's documentation and haven't been run in a real project.
- Auto-deploy (`deploy/auto-deploy.sh`, the webhook trigger and the build in
  `cloudbuild.yaml`) was written to Google's documented commands but hasn't
  been run in a real project. Only the build's first step, downloading and
  unpacking `main`, was tried, outside Cloud Build.
- The full Google sign-in through Claude's custom connector hasn't been run
  end to end, and neither has the setup page's sign-in with real Google (it's
  tested against a fake token endpoint), and the same goes for the admin page.
  The OAuth endpoints, the 401 for anonymous requests, the admin page's
  sign-in, CSRF checks, allow-list edits and provider key swap are covered by
  tests.

If something fails, the Cloud Run logs (**Cloud Run → hydros-mcp → Logs**)
show why. HYDROS API errors are passed back to Claude with a plain hint
(bad key, rate limit, no recent state, and so on).

### What the logs hold

On Cloud Run each log line is JSON with a severity, so the Logs page can
filter on it and an alert can watch for errors:

- `tool_ok` (Info): a tool ran, with its name and how long it took.
- `tool_error` (Warning): HYDROS refused or failed a request, or couldn't be
  reached, with the tool, the status code and a fixed reason. A request the
  server turned down before sending (a wrong name or value) is logged as
  Info.
- `tool_crash` (Error): a bug. The person sees a plain message with a short
  reference; search the logs for that reference to find the stack trace.
- `write` (Notice): the record of one change sent to a controller, or
  refused. It holds the tool, the person's log ID, the output's ID on their
  controller, the value, command or mode, and how it ended: `confirmed`,
  `not_confirmed` (HYDROS took it, the controller didn't answer in time),
  `refused` (HYDROS said no, with its status code), `unknown` (sent, no
  answer came back), `not_sent` (it failed the server's own checks),
  `rate_limited`, `read_only_key` (the server already knew the key was
  read-only, so it called nobody) or `crash`. In the Logs page, the filter
  `jsonPayload.message="write"` lists them all.

A person appears in a `write` line as a log ID, the first 12 characters of a
keyed hash of their email address. The admin page shows each person's log ID
next to their address, so only an admin can tell whose line it is.

No line carries an email address, a key, a sensor or output name, or a
reading. Set `LOG_FORMAT=text` for plain lines, or `LOG_FORMAT=json` to get
JSON when running locally. Cloud Logging keeps these logs for 30 days unless
you change the bucket's retention.

## Not affiliated

This project isn't made or endorsed by CoralVue. HYDROS is CoralVue's
trademark. The unofficial `pyhydros` library uses the HYDROS app's private
cloud and your app password; this project deliberately doesn't.

## License

MIT
