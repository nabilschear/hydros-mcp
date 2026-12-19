# hydros-mcp: notes for Claude Code

MCP server for CoralVue HYDROS reef controllers, deployed to Google Cloud Run.
It reads, and for a device key created with write access it can also set and
clear output overrides, send an output's commands and switch the operating
mode. README.md is the short front page; setup and everything else is in `docs/`.

## Layout
- `src/hydros_mcp/server.py`: FastMCP server and the tools (read tools, then the write tools in `_add_write_tools`)
- `src/hydros_mcp/hydros.py`: HYDROS public API client (api.coralvuehydros.com), including the three write calls and their checks
- `src/hydros_mcp/analysis.py`: summaries (stats, on/off runs, flapping)
- `src/hydros_mcp/auth.py`: Google sign-in with an email allow-list, encrypted Firestore storage
- `src/hydros_mcp/clients.py`: which assistants may finish a sign-in: each known assistant's return address, the person's own computer, and what `EXTRA_REDIRECT_URIS` adds
- `src/hydros_mcp/tenants.py`: which device key each signed-in user gets (only the one they saved); per-user encrypted key store
- `src/hydros_mcp/app_page.py`: the one app page at `/`. Signed out it is the public home page with **Ask for access**; signed in it is a wizard (`STEPS`: ask, approval, device key, connect, done) that opens at the person's own step, with the guide's pictures inside each step; admins also see the **Admin** tab and land on it from a bare `/` (My setup is `/?view=setup`). The device key step is a Back/Next wizard (`?k=N`, the last screen holds the box), and so is each assistant's connect steps (`?app=<slug>&s=N`); numbers out of range are clamped and unknown assistants ignored. Saving and deleting a device key (`/setup/key`, `/setup/key/delete`; Delete asks once more on the page with `?del=1`), leaving the server (`/setup/leave`, asked first with `?leave=1`: takes the person off the allow-list, deletes their key and calls `UsageLog.forget` with the saved record; never for an admin), sign-out, the signed-out security card and the Copy buttons (`copy_button`; never on a key or secret) live here, and the route for the site's only script, `/copy.js`; `/setup` only redirects to `/?view=setup`
- `src/hydros_mcp/setup_page.py`: the shared sign-in (`SignIn`: Google sign-in, the 30-day session cookie on path `/`, CSRF; the admin page uses the same session, and an old `hydros_admin` cookie is just deleted), `tabs`, `render` and the pages' CSS, `read_form`, and the pages' one script (`COPY_SCRIPT`, `SCRIPT_TAG`: the Copy buttons, times in the viewer's zone, the `hydros_tz` cookie) with `local_time` and `browser_zone`
- `src/hydros_mcp/public_pages.py`: privacy policy (/privacy), the security page (/security, `SECURITY_UPDATED`), the terms of use (/terms, `TERMS_UPDATED`; all three linked in every page's footer), `/robots.txt` and words shared with the app page's signed-out home view (Google's Branding page links home and privacy); keep the policy and the security page in step with what the code stores and does. `page_footer` is the footer on every page (one row of links, then `NOTICE`, the one unofficial and trademark note; no copyright line); `about` says who made the project (`AUTHOR`) and who runs this server (`OPERATOR_NAME`, a plain name or nothing); the privacy and security pages each open with a TL;DR, and the security page's picture (`security_picture`) is the page's own markup, every label true to the code
- `src/hydros_mcp/guide_page.py`: the guide's pieces that `app_page.py` puts inside its steps (the device key screens in `key_screens`, the assistant picker, sketches, things to try); `/guide` only redirects to `/`. Its addresses come from `Settings.site` (BASE_URL) and `MCP_PATH`, and it quotes the app page's buttons and messages, so keep it in step with `app_page.py`. Its real pictures are in `SHOTS`, each served at its own fixed address under /guide/: the HYDROS app for the device key step (`static/guide-app-*.png`) and an assistant's own screens for its Connect steps (`static/guide-<slug>-*.png`, named by a step's `Step.shot`; Gemini's first three so far). A picture shows only the app's or the assistant's own labels, never a device name, serial number, reading or key, and never a person's name or picture, an account, a chat or notebook title, or the connectors someone has added; it is cut from a screenshot, not redrawn or marked up. Pictures and sketches carry alt text and no caption. The Connect step's picker (`connect_picker`) offers the assistants in `PICKS` (Claude, ChatGPT and Gemini; each an `Assistant` whose `Step`s, one screen at a time, come first and open, then its three short steps in `short` and its maker's help page; keep `short` and the `Step`s saying the same) and "Other" (`OTHERS`, words only, for any other AI assistant). A step with no real picture gets a sketch (`Pic`, drawn by `step_sketch`), and so does the first question: sketches are the page's own markup (`_sketch`), not image files: plain text in a frame, never a working link, button or box. Real logos or screenshots of an assistant go in only when the owner supplies the files or has them captured in his own signed-in browser, following that maker's brand rules (Google's allow unaltered screenshots for teaching): `LOGOS` holds Claude's spark (`static/assistant-claude.svg`, shapes only, metadata stripped, never recolored, framed or on a colored background); `ICONS` holds ChatGPT's and Gemini's own site icons (`static/assistant-chatgpt*.png`, `static/assistant-gemini.png`, 96-pixel transparent PNGs drawn by the owner's browser, served under /guide/), added at the owner's word although OpenAI asks plugins not to use its mark and Google asks for approval first; "Other" keeps a letter badge; `QUOTED` checks that the words the pieces quote are still in the code
- `src/hydros_mcp/brand.py`: serves the logo (`static/logo.svg`, `static/logo.png`) at /logo.svg, /logo.png and /favicon.ico; every page shows it through `render` in `setup_page.py`, and the README uses the same PNG
- `src/hydros_mcp/request_page.py`: asking for access (and `let_in`, automatic approval for a domain in `AUTO_APPROVE_DOMAINS`): the **Ask for access** button on the app page posts to `/request/login`, and the sign-in callback files the request in `AccessRequests` and signs the person in so the app page shows where it stands; `/request` only redirects to `/`
- `src/hydros_mcp/mailer.py`: the optional emails to people who ask for access (received, approved, declined), sent through Gmail; off unless `MAIL_FROM` and `MAIL_APP_PASSWORD` are set. Every mail goes through `compose`: one HTML layout (inline styles, a table-cell button, dark colours in a small `<style>`) with the logo inside the mail (`static/logo-mail.png`, by Content-ID) and a plain-text part with the same words. No setup steps in a mail: one button to the app page (the "you're in" mail's goes to `/welcome`, the app page's short "You're approved" page with one Google button, which lands on the person's own step). Keep attribute values free of `'` (they are single-quoted)
- `src/hydros_mcp/idle_keys.py`: off by default (`KEY_IDLE_DAYS` is 0); when the owner sets it, switches off saved device keys that go that many days without use: a warning mail 5 days before, the app page sign-in that keeps a key on, and the sweep that checks everyone (at most every 6 hours, started by a tool call or the admin page; no timer of its own)
- `src/hydros_mcp/admin_page.py`: the /admin page (admins only): requests for access (approve, decline, forget, stop taking them), allow-list, per-user status, provider key
- `src/hydros_mcp/access.py`: runtime allow-list, requests for access, replacement provider key, last-used times and which keys were used each quarter (encrypted Firestore)
- `src/hydros_mcp/config.py`: settings from environment variables
- `src/hydros_mcp/logs.py`: log lines (JSON with a severity on Cloud Run); `call` in `server.py` logs one line per tool call
- `src/hydros_mcp/write_guard.py`: the per-person limit on changes (in memory); `change` in `_add_write_tools` applies it and logs the record of each change
- `tests/test_server.py`: offline tests against a fake HYDROS API (the fake lives here)
- `tests/conftest.py`: remembers each derived encryption key for the test run, so tests stay fast enough for the deploy build's 15-minute limit; it changes no key and nothing outside the tests
- `tests/test_history_data.py`: history tool tests (big queries cut up, hourly repeats, renamed series, the event log)
- `tests/test_writes.py`: write tool tests (checks before sending, read-only keys, no retries)
- `tests/test_multiuser.py`: shared-server tests (per-user keys, saving a key, sign-in checks)
- `tests/test_admin.py`: admin page tests
- `tests/test_mail.py`: the access emails (off by default, only to verified addresses, Gmail over checked TLS, failures logged without details)
- `tests/test_idle_keys.py`: keys that go unused (warning once, switch-off, what keeps a key on, use still counted for the quarter)
- `tests/test_requests.py`: asking for access (only a Google-verified address can ask, the limits, approve and decline on the admin page, what is stored and logged)
- `tests/test_auto_approve.py`: automatic approval for `AUTO_APPROVE_DOMAINS` (exact domain only, look-alikes and unverified addresses wait, Remove sticks, the emails and the log line)
- `tests/test_public_pages.py`: home, privacy, security and terms page tests, and robots.txt
- `tests/test_clients.py`: sign-in return addresses (every known assistant gets through with what it sends, strangers and look-alikes don't, a loose extra address stops the server)
- `tests/test_app_page.py`: the app page (public home, each wizard step, staying signed in, the Admin tab only for admins, saving and deleting a key, leaving, phone layout)
- `tests/test_guide_page.py`: guide piece tests (addresses from BASE_URL, that the words it quotes are still in the code, and the pictures)
- `tests/test_local_times.py`: page times marked for the viewer's browser, the saved time zone (who it is kept for, checked names, deleted on leaving) and the warning mail's date in it
- `tests/test_logs.py`: what gets logged, and what must not be
- `tests/test_write_guard.py`: the limit on changes and the record of each one
- `tests/test_key_access.py`: the key decides read or write; what the server learns about it and shows
- `tests/test_key_use.py`: each key's last use and the count of keys used in a quarter, on the admin page
- `tests/test_pacing.py`: reads paced under the HYDROS limits, on a fake clock
- `tests/test_hardening.py`: oversized form posts, the cap on saved device keys, the revision on `/health`
- `tests/test_expiry.py`: records that expire carry a timestamp for Firestore's TTL policy; records kept for good never do
- `tests/test_secret_change.py`: replacing `SERVER_SECRET` with the old one in `SERVER_SECRET_PREVIOUS` loses no saved record
- `README.md`: the front page only. Keep it short: what the server is, example questions, the five setup steps as links, and the table of docs. Detail goes in a `docs/` file, not here
- `docs/using.md`: for people using a shared server (ask to join, device key, connect, things to try); the public docs link for directory listings. Keep it in step with the app page's steps and buttons, and free of any server address
- `docs/setup.md`: running your own server (keys, GitHub, Cloud Run, auto-deploy, adding it to Claude, running locally)
- `docs/sharing.md`: inviting people, requests for access (and the alert that emails the owner about one), and the admin page
- `docs/changing-things.md`: what the write tools do and the checks around them
- `docs/security.md`: security notes, the one-time command that lets Firestore delete expired sign-in records, the steps for replacing the server secret, and what the logs hold
- `docs/reference.md`: the tools, the settings (environment variables), the HYDROS API limits and costs
- `docs/development.md`: editing from anywhere, checks on pull requests, what's untested
- `cloudbuild.yaml`: test, build and deploy on push to main. It downloads main itself, and the webhook trigger holds a copy of it (re-run `deploy/auto-deploy.sh` after changing it)
- `deploy/auto-deploy.sh`: one-time auto-deploy setup (webhook trigger, its secret and API key), run by the owner in Cloud Shell
- `.github/workflows/tests.yml`: tests, a lint check (ruff, rules in `pyproject.toml`) and a dependency audit on pull requests, pushes to main and weekly; it only checks, never deploys, and must hold no secrets. Actions are named by commit, with the version in a comment. `.github/workflows/codeql.yml` is GitHub's code scanning, with the same rules. `.github/dependabot.yml` watches the Actions, the Dockerfile's base image (named by digest) and, for security fixes only, the pinned Python packages
- `CHANGELOG.md`: what people would notice, by version; bump `__version__` in `src/hydros_mcp/__init__.py` and `pyproject.toml` together (it shows on `/health`)
- `SECURITY.md`, `CONTRIBUTING.md`, `.github/ISSUE_TEMPLATE/`: how to report a problem privately, how to help, issue forms
- `deploy/setup.sh`: one-time GCP setup, run by the owner in Cloud Shell

## Commands
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -c constraints.txt -e ".[dev]"
pytest -q
```
Pin new dependencies in `pyproject.toml` and regenerate `constraints.txt` with
`pip freeze --exclude-editable` (leave out pytest packages).

## Rules
- **Writes are narrow and deliberate.** They act on equipment that keeps
  animals alive, and HYDROS applies overrides without the controller's safety
  checks.
  - The only HYDROS write calls are `PUT /api/v1/device/overrides`,
    `DELETE /api/v1/device/overrides/{key}` and
    `POST /api/v1/device/overrides/{key}/command`, made only by `set_override`,
    `clear_override` and `send_command` in `hydros.py`. The only other non-GET
    call is `POST /api/v1/device/state/session`. Don't add a write call the
    HYDROS API reference doesn't document (no schedules, settings or
    "clear all").
  - Every write is checked against the controller's override metadata before
    it is sent: the key comes from the metadata (never built from input, and
    URL-quoted in the path), the value fits the entry's type and range, the
    command is one the entry lists. Unknown types are left alone.
  - A write is sent once. Never retry one, loop over outputs, or batch several
    outputs into one tool call.
  - Write tools are declared with `@mcp.tool(**_tool(WRITE, "<title>"))`, live in
    `_add_write_tools`, and are not registered when `WRITE_TOOLS=off`. Every
    other tool uses `_tool(READ_ONLY, ...)` and must never reach a write call;
    the test `test_no_write_endpoints_called` must keep passing. Every tool has
    its own short plain title (directories such as Claude's refuse a tool
    without one; `test_every_tool_has_a_title_and_a_read_or_change_mark`).
  - Nothing outside a write tool writes: not the app page, the admin page,
    key checks or startup.
  - The device key decides read or write; the server has no switch of its
    own. No HYDROS read call reports a key's access, so the server learns it
    only from HYDROS's answer to a change the person asked for (`change`
    calls `DeviceKeyStore.note_access`: accepted is "write", the read-only
    403 is "read") and never sends a change, not even an empty one, to find
    out. A key known to be read-only is refused in `change` without a call;
    saving a new key forgets what was learned.
  - Every write tool goes through `change`, which counts the attempt against
    the person's limit before anything is sent and logs a `write` line however
    it ends. `hydros_clear_override` is recorded but never limited. A new write
    tool must do the same.
  - If what the server can change on a controller changes, update
    `docs/changing-things.md`, the tools tables in `docs/reference.md`, the home and privacy pages
    (`public_pages.py`, with `POLICY_UPDATED`), the app page's notes and the
    guide pieces (`changes_section` in `guide_page.py`).
- **Public repo.** Never commit keys, project IDs, project numbers, email
  addresses, Cloud Run URLs or real tank data. Config comes only from
  environment variables (Secret Manager on Cloud Run, `.env` locally, which is
  git-ignored). Test data uses obvious fakes like `hydros_provider_TESTONLY`.
  The contact address the public pages show comes from `CONTACT_EMAIL`
  (`contact_link` in `public_pages.py`), which shows nothing unless it is one
  plain address.
- Only send credentials to https hosts under `coralvuehydros.com`; keep
  `follow_redirects=False`.
- Respect the API's rate limits (`docs/reference.md`). Cache instead of polling. Every read
  goes through `HydrosClient._pace` (the `pace=` argument of `_get`), which
  keeps each kind of read a little under CoralVue's limit for one device and
  says how long to wait instead of sending a request HYDROS would refuse. A new
  read call must name its kind in `_PACE`. The lookup before a change passes
  `hold=False`: it is counted but never waits or is turned away, so pacing can
  never hold up clearing an override.
- **HYDROS history, as a real controller returns it** (the API reference doesn't
  say these; keep the fake in `tests/test_server.py` behaving the same):
  - A history point is not a change. Inputs also log their unchanged value about
    hourly; outputs log changes only. Count changes with
    `analysis.real_changes`, never with `len(points)`, and fetch on/off data
    from `_look_back(start)` so the first point in a window has one before it.
  - More than roughly 10,000 points in one answer is a 413 with no paging.
    `HydrosClient.query_logs` cuts the range up (at most 12 requests); don't
    call `_query_logs_once` from a tool.
  - Names are filed with the capitals they had at the time and the name
    filter is exact, while the series list shows one spelling. Tools fetch
    through `_fetch` in `server.py`, which asks for every known spelling.
  - The event log holds schedule steps, boots and resets. Alerts are not
    logged anywhere; only the live state has them.
- **Users' device keys** are never returned by a tool or the app page, never
  logged, and only stored through `DeviceKeyStore` (encrypted, keyed by a hash
  of the email). A tool must only ever use the signed-in caller's own key, so
  a write can only reach the caller's own controller.
- **Keys used in a quarter are counted by fingerprint.** CoralVue bills a
  provider by the device keys that make a request in a quarter, so `UsageLog`
  in `access.py` notes each key's use as `key_print(key)`, a short hash kept
  only inside the encrypted usage record, never the key. `Tenants.client_for`
  notes a tool's use and the app page notes its check of a new key. Call
  `UsageLog.keep` before a saved key is replaced or deleted and pass the saved
  record to `UsageLog.forget`, so a key that is gone still counts for its
  quarter. The fingerprint is not derived from `SERVER_SECRET`, so replacing
  the secret doesn't change it. If what is kept changes, update the privacy
  page and `docs/security.md`.
- **No default device key.** With Google sign-in on, every account, the
  owner's and admins' included, uses only the key it saved on the app page.
  `HYDROS_DEVICE_KEY` is read only in the local modes (stdio, `AUTH_MODE=none`),
  through `Settings.local_device_key`; `deploy/setup.sh` must not ask for a
  device key or map one onto the service.
- **Logs hold no tank or personal data.** A log line may name the tool, a
  status code, a fixed reason and a duration; never an email address, a key,
  a sensor or output name, a reading, or the text of a HYDROS error. The one
  exception is the `write` line, the record of a change: it also holds the
  person's log ID (`DeviceKeyStore.log_id`), the output's key and the value or
  command, each only after it was checked against the controller's own list,
  never text the caller typed. Keep the
  HTTP client's own request logging off (`logs.quiet_libraries`), because
  HYDROS addresses carry sensor names. An unexpected error reaches the
  assistant only as a plain message with a reference; the trace goes to the
  log. If what is logged changes, update the privacy page.
- Health check is `/health`. Cloud Run answers `/healthz` itself, so don't
  point anything at that path. On Cloud Run it also names the serving
  revision (`K_REVISION`), and nothing else about the service.
- **Forms are small and read with a cap.** Every form goes through
  `read_form` in `setup_page.py`, which stops reading at `MAX_BODY`; don't
  call `request.body()` or `request.form()` on a page route.
- **At most `MAX_DEVICE_KEYS` saved device keys** (default 20). The setup
  page refuses a new key past that (`Tenants.room_for_new_key`); replacing
  your own key is always allowed.
- **One person, at most `MAX_KEYS_PER_PERSON` different keys a quarter** (5,
  in `access.py`; admins aside), and a key check with HYDROS only a few times
  a minute (`key_checks` in `app_page.py`). Both are settled in
  `setup_save_key` before `Tenants.check_key`, because every key HYDROS
  answers for counts toward the quarter's bill. Don't add a call to HYDROS
  ahead of them.
- **Compare secrets with `same`, read page numbers with `small_number`** (both
  in `setup_page.py`). `hmac.compare_digest` raises on a str outside ASCII and
  `str.isdigit` accepts characters `int` can't read; either turns a stranger's
  odd input into a logged error.
- **Unused keys are switched off by `IdleKeys` only.** A key's dates come from
  its saved record (`savedAt`, `keptAt`, `warnedAt`) and the usage record's
  last use of that key; switching off calls `UsageLog.keep` before the
  delete, so the key still counts for its quarter. Only a signed-in visit to
  the caller's own app page keeps a key on, never a link token. No timer or
  Cloud Scheduler job: the check runs on use and in `sweep`.
- **Records that expire carry `expireAt`.** `firestore_store` in `auth.py`
  writes the expiry as a Firestore timestamp (`EXPIRY_FIELD`) on every record
  stored with a `ttl`, so the TTL policies in `docs/security.md` can delete it. Device
  keys, the allow-list and last-used times are stored without a `ttl` and must
  stay that way. A new collection whose records expire goes in
  `EXPIRING_COLLECTIONS` and in the `docs/security.md` command (a test compares them).
- **The previous secret only reads.** `SERVER_SECRET_PREVIOUS` exists for the
  changeover in `docs/security.md` ("Replacing the server secret").
  `TwoSecretStore` in `auth.py` reads with it when the current secret can't
  and saves the record again under the current one; `DeviceKeyStore` and
  `UsageLog` look under the old hash of a person's address and move what they
  find. Never sign, encrypt or file anything new with it. Anything new that is
  derived from `SERVER_SECRET` and stored must be readable through the same
  path, and a store whose loss would be silent (device keys, the allow-list)
  stays `strict`: an unreadable record is an error there, never "nothing
  saved".
- **A request for access lets nobody in.** Only an admin's Approve (or Add)
  on the admin page changes the allow-list, with the one exception below; the app page must never
  call `AccessList.add`, and `request_page.py` only through `let_in`. A request is filed only from the sign-in callback,
  with the address Google verified, never from a form field or a query
  string. What the app page says about a request comes from the fixed codes in
  `OUTCOMES`, the request form has only its button (nothing a visitor types
  is read, stored or shown), and the caps in `access.py` (`MAX_PENDING`,
  `NEW_PER_HOUR`, the 30 and 90 days) stay in step with the privacy page and
  `docs/sharing.md`. The owner hears of a request through the admin email
  when mail is on, and through `access_request` (a count only) and an
  optional alert in the owner's project. Approve works only for
  an address that is waiting and only while there is room under
  `MAX_DEVICE_KEYS`.
- **Automatic approval is one narrow door.** `let_in` in `request_page.py`
  puts an address on the list only from the sign-in callback, only for an
  address Google verified, and only when `auto_domain` in `access.py` says
  the part after the last `@` equals a domain in `AUTO_APPROVE_DOMAINS`
  (`split_domains` in `config.py`; default `coralvue.com`, set to nothing
  for off). No subdomains, suffixes, wildcards or public mail domains, and
  no second way to match. The owner's `APPROVALS=off` (default on) is the
  one exception, his choice for now: it lets every verified address through
  the same `let_in`, with the same limits, mails and marks. It never overrides the admin: not an address
  under Turned down, not while requests are off, not past
  `MAX_DEVICE_KEYS`. An admin's Remove of such an address also turns it
  down (`AccessRequests.turn_down`), so Remove sticks. The owner still
  hears: the `admin_auto_approved` mail and the `access_auto_approved` log
  line (no fields). The mark on the Admin tab comes from `auto` in the
  allow-list record. If any of this changes, update the privacy page,
  `docs/sharing.md`, `docs/security.md` and `docs/reference.md`.
- **Mail is narrow and optional.** `mailer.py` sends at most seven kinds
  (request received, approved, declined, the admins' new-request notice, the
  admins' notice that someone was approved automatically, and
  for a saved key that goes unused a warning and a switched-off note from
  `idle_keys.py`), only when `MAIL_FROM` and `MAIL_APP_PASSWORD` are both
  set, only to an address Google verified (for a waiting or new request, or
  the account that saved the key) or to the admins (one mail each), and once
  per event. The admin notice names the verified address and a count; the
  automatic one names the address and its domain. The host
  is fixed to smtp.gmail.com:587 with checked STARTTLS before login; don't
  make it a setting. Nothing a visitor types goes into a
  mail or its headers. A send never raises into a page: it returns "sent",
  "failed" or "off", and the `mail` log line holds the kind, the result and
  an error class name only. The app password and the addresses never go in
  the repo or a log. If what is mailed changes, update the privacy page
  (`POLICY_UPDATED`), `docs/sharing.md` and the app page
  wording (`OUTCOMES_WITH_MAIL`).
- **The sign-in's return addresses are a closed list.** A sign-in code goes
  only to an address in `clients.py` (`KNOWN`, `THIS_COMPUTER`) or one the
  owner set in `EXTRA_REDIRECT_URIS`; never pass `None` (which accepts any
  address a client registers) or a host or scheme wildcard, and keep
  FastMCP's consent page on. An assistant's registration is refused if any
  one of its addresses is missing, so an entry holds every address that
  assistant sends, with an example in `SENDS` in `tests/test_clients.py`.
  The guide's assistants (`PICKS` and `OTHERS` in `guide_page.py`) may list only
  assistants in `KNOWN`, and the pages say "your AI assistant" (or "your AI"; never a bare "assistant") except where a
  step is one assistant's own. If the list changes, update the guide's assistants,
  `docs/security.md`, `docs/reference.md` and the guide Claude Doc.
- **Times on a page go through `local_time`** (`setup_page.py`): a `<time>` element with the
  moment in UTC and the server's wording in `DISPLAY_TZ`, which the pages' script rewrites in
  the viewer's own zone. A page that shows a time must carry `SCRIPT_TAG` (signed-in pages
  only, one script, nothing inline, and the script makes no request). The script leaves the
  browser's zone name in the `hydros_tz` cookie; only the app page and the admin page read it
  (`browser_zone`), only for someone signed in and on the list, and only through `clean_zone`.
  It is kept as `tz` in the person's usage record (`UsageLog.note_zone`), never logged, and
  goes with the record on `UsageLog.forget`. A mail's dates use `UsageLog.zone` and fall back
  to `DISPLAY_TZ`. If what is kept changes, update the privacy page and `docs/security.md`.
- **Admins** come only from environment variables (`ADMIN_EMAILS`, default
  the owner). Nothing on the admin page may grant admin rights. Admin page
  messages come from fixed codes, never from query text.
- Pushing to `main` deploys to production. Work on a branch and let the owner
  merge.
