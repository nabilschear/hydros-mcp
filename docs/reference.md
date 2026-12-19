# Reference

[Tools](#tools) · [Configuration](#configuration) · [HYDROS API limits](#hydros-api-limits) · [Costs](#costs)

## Tools

Every tool also carries a short title that assistants show, and a mark saying
whether it only reads or makes a change, so an AI assistant can ask before a change.
A tool that fails says so (the answer is marked as an error) in plain words,
with what to do next.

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

## Configuration

All settings come from environment variables. Nothing is read from files in
the repo except an optional, git-ignored `.env` for local runs.

| Variable | Default | Meaning |
|---|---|---|
| `HYDROS_PROVIDER_KEY` | | The provider key (Secret Manager on Cloud Run) |
| `HYDROS_DEVICE_KEY` | | Local runs only (`stdio`, or `AUTH_MODE=none`): the one controller's device key. Ignored when Google sign-in is on, where everyone saves their own key on the server's page |
| `HYDROS_API_BASE` | `https://api.coralvuehydros.com` | Must be https on coralvuehydros.com |
| `MCP_TRANSPORT` | `http` | `http` or `stdio` |
| `HOST`, `PORT` | `0.0.0.0`, `8080` | Where to listen |
| `AUTH_MODE` | `google` | `google`, or `none` (only on 127.0.0.1) |
| `WRITE_TOOLS` | `on` | `on` offers the tools that change the controller (they still need a device key with write access); `off` leaves only the read tools |
| `WRITE_LIMIT_PER_MINUTE` | `6` | The most changes one person can send in a minute (clearing an override is never limited); `0` for no limit |
| `WRITE_LIMIT_PER_HOUR` | `30` | The same, per hour |
| `MAX_DEVICE_KEYS` | `20` | The most device keys the server holds, one per person; `0` for no cap |
| `KEY_IDLE_DAYS` | `0` | `0` keeps saved device keys until someone deletes them. Set a number of days (for example `30`) and a saved key that goes that long without use is deleted, with a warning email 5 days before when mail is on ([Sharing](sharing.md#keys-that-go-unused)) |
| `BASE_URL` | | The public https URL, used for sign-in redirects and for every address the server shows (the app page's included). Moving to another domain means changing this and the redirect URIs on the Google OAuth client |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | | Google OAuth client |
| `ALLOWED_EMAILS` | | Comma-separated Google accounts allowed in. Seeds the allow-list on first start; after that it's edited on the admin page |
| `APPROVALS` | `on` | `off` lets anyone Google verifies in at sign-in, with no wait for an admin ([Sharing](sharing.md#turning-approvals-off)). The admins still get an email for each, the Admin tab still lists everyone, and `MAX_DEVICE_KEYS`, stopping requests and **Remove** still hold |
| `AUTO_APPROVE_DOMAINS` | `coralvue.com` | Domains whose Google-verified addresses are approved at sign-in, with no wait ([Sharing](sharing.md#approving-a-domain-automatically)). Plain domain names separated by commas, matched exactly (no subdomains, no wildcards); a public mail domain such as `gmail.com` stops the server. Set it to nothing to approve nobody automatically |
| `ADMIN_EMAILS` | `OWNER_EMAILS` | Accounts that may open `/admin`. Always allowed in, and can't be removed from the page |
| `GOOGLE_CLOUD_PROJECT` | | Project ID, only used to link the admin page to the right console page. `setup.sh` sets it |
| `OWNER_EMAILS` | first of `ALLOWED_EMAILS` | The owner's account(s). Only the default for `ADMIN_EMAILS`; it gives no device key |
| `SERVER_SECRET` | | 32+ random characters; signs tokens, encrypts stored state |
| `SERVER_SECRET_PREVIOUS` | | Only while [replacing the server secret](security.md#replacing-the-server-secret): the old one, so records saved under it are still read and moved to the new one |
| `OAUTH_STORAGE` | `firestore` | `firestore` or `memory` |
| `FIRESTORE_DATABASE` | `(default)` | Firestore database ID |
| `DISPLAY_TZ` | `UTC` | The server's own time zone: the one the tools give times in, and read a time with no offset in. Every time carries its offset, and assistants are asked to tell people times in their own zone. The pages show times in each viewer's browser zone and emails use the zone the person's browser last gave; this setting is what they fall back to |
| `SOURCE_URL` | this project's GitHub page | Source code linked from the home and privacy pages; its `/issues` page is the contact. Must be https |
| `CONTACT_EMAIL` | | An address people can write to about your copy of the server. Shown on the app page and the privacy page when it is one plain address. Set it on the service, never in the repo |
| `OPERATOR_NAME` | | Who runs this copy of the server, as one short plain name. The privacy and security pages then say "run by" that name; without it they say "run by an individual". The project's author is named either way |
| `MAIL_FROM` | | The Gmail address that emails people who ask for access (request received, approved, declined) and people whose key is about to be switched off for going unused, or was. Mail is off unless this and `MAIL_APP_PASSWORD` are both set ([Sharing](sharing.md#emails-to-the-person-who-asked)) |
| `MAIL_APP_PASSWORD` | | A Google app password for `MAIL_FROM` (secret: Secret Manager). Sent only to smtp.gmail.com over TLS |
| `MAIL_FROM_NAME` | `Hydros MCP` | The name shown beside `MAIL_FROM` |
| `EXTRA_REDIRECT_URIS` | | More assistants that may finish a sign-in, on top of the built-in list (`src/hydros_mcp/clients.py`: Claude, ChatGPT, Gemini, Mistral, Perplexity, Grok, Copilot Studio, Cursor, VS Code, and tools on your own computer). Each entry is an AI assistant's return address (its OAuth redirect URI) as a full https address, separated by commas; a `*` may stand only in the path, after some fixed text. Whoever controls an address here can receive a person's sign-in, so add only an address the AI assistant's maker documents. Anything looser stops the server ([Security](security.md)) |
| `PROVIDER_NAME` | `HYDROS MCP` | The provider name people see in the HYDROS app when they make a device key for this server. Only shown in the app page's **Device key** step. The default is this project's own listing, so with your own provider key set it to your provider's name; set to nothing, the page says "this server's provider" |

## HYDROS API limits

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
| Firestore | A few reads and writes per sign-in and per state session, one read per tool call to find the caller's key, an allow-list read at most every 30 seconds, and a last-used read and write at most every 10 minutes per person | 1 GiB stored, 50,000 reads and 20,000 writes a day |
| Secret Manager | 3 secrets (4 with email to people who ask), read when the server starts | 6 active secret versions, 10,000 accesses |
| Cloud Build | About 2 to 4 minutes per push | 2,500 build-minutes on the default machine |
| Artifact Registry | 3 images kept, about 0.2 GB | 0.5 GB |
| Cloud Logging | Small | 50 GiB |
| Cloud Monitoring | Only if you set it up: an alert that emails you when someone asks for access | Alerting is free until at least September 2027 ([more](sharing.md#an-email-to-you-when-someone-asks)) |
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

---

[Back to the README](../README.md)
