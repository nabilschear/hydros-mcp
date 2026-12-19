# Security notes

**In short:** only Google accounts you let in can use the server. Each
person's device key is stored encrypted, never shown or logged, and only sent
to CoralVue's API over HTTPS. Tank readings aren't stored. Changes to a
controller happen only with a write-access key, only when the person asks,
and each one is checked, sent once and logged. The rest of this page has the
detail and the one-time setup steps.

- **Who can use it:** your AI assistant registers with the server and sends you
  through Google sign-in. The server accepts only verified Google accounts
  listed in the allow-list (seeded from `ALLOWED_EMAILS`, edited on the admin
  page). Anyone else stops at Google's answer: the AI assistant gets no code, and
  the person sees a page saying they aren't approved yet, with a link to the
  server's page. Every tool call is checked against the list as well, so a
  token held by someone removed later gets 401. The server's own page (`/`) uses its own
  Google sign-in (with PKCE) and the same allow-list. Cloud Run must allow
  unauthenticated *network* access so the AI assistant's servers can reach it;
  the sign-in check happens inside the app.
- **Which AI assistants can sign you in:** a sign-in ends with the server sending
  a one-time code to the AI assistant's return address (its OAuth redirect URI).
  Whoever gets that code can act as you, so the server sends it only to the
  addresses in `src/hydros_mcp/clients.py`: each known assistant's own address
  (Claude, ChatGPT, Gemini, Mistral, Perplexity, Grok, Copilot Studio, Cursor,
  VS Code), your own computer for desktop and command-line tools, and anything
  you add with `EXTRA_REDIRECT_URIS`. The list is not open on purpose: with an
  open list, anyone could register a client that returns to their own site
  and send you a sign-in link that ends there. An AI assistant that isn't listed
  is refused when it registers. An AI assistant that names itself by a web
  address instead of registering (a Client ID Metadata Document, which Claude
  uses when a server offers it) is held to the same list. The page that asks you to allow the AI assistant
  stays on as a second check: it names the AI assistant and where the code goes.
  A hosted assistant uses one return address for all its users, so the server
  relies on the AI assistant to hand a sign-in back only to the account that
  started it. That was already true with Claude alone.
  Gemini Enterprise can't connect: it needs a fixed client secret, which this
  server doesn't give out.
- **Why Google sign-in, not something simpler:** a static bearer token is
  simpler, but assistants' custom connectors expect OAuth, and a long-lived
  token would sit in config. Cloud Run's built-in IAM auth needs Google ID
  tokens, which an AI assistant can't send. Putting Identity-Aware Proxy in front adds a load
  balancer, which isn't free. The built-in Google OAuth proxy costs nothing
  and uses accounts you already have.
- **Where secrets live:** the HYDROS provider key, the OAuth client secret and
  the server secret are in Secret Manager and reach the container as
  environment variables at start-up. Sign-in records in Firestore are
  encrypted with a key derived from the server secret.
- **Device keys (everyone's, the owner's too):** stored in Firestore (`hydros_device_keys`),
  encrypted with their own key derived from the server secret, under a keyed
  hash of the email address rather than the address. The app page never
  shows a saved key back, keys are never logged, and a tool only ever uses the
  signed-in caller's own key. Each device key also gets its own cached state
  session.
- **How many keys:** the server holds at most `MAX_DEVICE_KEYS` device keys
  (20 unless you change it), one per person. When it is full, nobody new can
  save a key until one is deleted; replacing your own key always works. The
  admin page shows the count. One person can save at most 5 different keys in
  a quarter (admins aside) and can have a key checked with HYDROS only a few
  times a minute, so nobody can run up the count of keys by replacing theirs. CoralVue's API terms count the device keys used
  with a provider key in a quarter (the admin page shows that number too), so
  read them before raising the limit.
- **Privacy and security pages and the signed-out app page** (`/privacy`,
  `/security`, and `/` before anyone signs in): public, set no cookies, same security headers as the
  other pages, and show no addresses, keys or project details. The old
  addresses `/setup`, `/guide` and `/request` only send the browser to `/`.
- **Logo** (`/logo.svg`, `/logo.png`, `/favicon.ico`): the two image files in
  `src/hydros_mcp/static/`, served by the server itself, so every page shows
  the logo and a browser tab icon without loading anything from another
  host. The pages' content security policy allows images from the server's
  own address only. The server also gives MCP clients these two addresses as
  its icon. The AI assistant picker's two makers' marks (`assistant-*.svg`)
  are drawn inline in the page from the same folder, plain shapes with no
  scripts or links. The wizard's pictures (`/guide/*.png`) are served the
  same way, each from its own fixed address: small PNG files cut from
  screenshots of the HYDROS app and of an AI assistant's own screens, showing
  only their own labels and never an account, a name or a key.
- **App and admin pages:** signed, HttpOnly, Secure, SameSite=Lax cookies.
  The app page's sign-in cookie (path `/`) holds the verified email
  address and a random session id and lasts up to 30 days, so people come back to their own step
  without signing in again; **Sign out** deletes it, and a removed person's
  cookie opens nothing. The admin page uses the same cookie: it opens only
  for an address that is an admin right now (`ADMIN_EMAILS`), checked on
  every request, so removing an admin takes effect at once. Each session has
  a CSRF token, and every form has an Origin check. Pages use `no-store`
  caching and a strict Content Security Policy; the one script allowed is
  the site's own `/copy.js` (`script-src 'self'`), a few lines that make the
  **Copy** buttons work, show each time in the viewer's own time zone, and
  note that zone's name in a cookie (`hydros_tz`, 30 days). Only signed-in
  pages carry the script, and it makes no request of its own. Copy buttons
  hold only the connector address and the
  example questions, never a key. The public `/security` page says the same
  in plain words; keep it in step with the code. A form post bigger than a few kilobytes
  is dropped while it is being read, before sign-in is even checked.
  Messages on both pages come from fixed codes, so a crafted link can't put
  words on them.
- **Asking for access:** the **Ask for access** press is a Google sign-in,
  so the only address ever filed is one Google verified, and asking lets
  nobody in, with one exception the owner sets: an address at a domain in
  `AUTO_APPROVE_DOMAINS` (default `coralvue.com`) is put on the list at that
  sign-in. Google must have verified the address, and the part after the
  last `@` must equal the domain exactly, whatever its capitals; a
  subdomain, a longer name or a look-alike doesn't match. The setting
  refuses wildcards and public mail domains. The owner can also set
  `APPROVALS=off`, which lets in every address Google verified by the same
  path, until it is set back. Neither overrides the admin:
  not an address under *Turned down* (where Remove puts such a person), not
  while requests are off, not past `MAX_DEVICE_KEYS`. After it, the person
  is signed in to the app page, which shows only where their request
  stands. The form has nothing to type, and the server takes one request
  per address, 25 waiting and 10 new ones an hour at most.
- **Allow-list and admin data:** the allow-list, requests for access, any
  replacement provider key
  and last-used times are in Firestore (`hydros_admin`, `hydros_usage`),
  encrypted with their own key derived from the server secret. Last-used times
  are stored under the same keyed hash as device keys, not the address. Logs
  record that an admin did something, never which address or key.
- **Time zone:** when someone on the list opens the app page or the admin
  page signed in, the server reads the zone name from that cookie, checks it
  is a real zone, and keeps it in the person's last-used record (`tz`), so a
  mail to them gives dates in their own time. It is deleted with the record
  when they leave or are removed. Nothing is kept for someone who has only
  asked for access. With no zone saved, mails use `DISPLAY_TZ`; with scripts
  off, so do the pages.
- **Which keys were used:** each person's last-used record also holds a short
  fingerprint (16 hex characters of a hash) of every device key they used this
  quarter or last, with the quarters. That is how the admin page shows when a
  key was last used and how many keys CoralVue would count for a quarter. A
  fingerprint is never the key and can't be turned back into one. When someone
  is removed, their fingerprints move to one record that names nobody
  (`removed-keys`) and are deleted two quarters on.
- **Keys that go unused:** only when the owner sets `KEY_IDLE_DAYS` (off by
  default), a saved key that goes that many days without use is deleted ([how](sharing.md#keys-that-go-unused)). To know when,
  the saved key record also holds when the person was last warned
  (`warnedAt`) and when they last signed in to the app page to keep it on
  (`keptAt`); the last-used record holds when a key of theirs was last
  switched off (`switchedOffAt`). All of it is inside the encrypted records.
- **Read or write:** use a **Read only** device key unless you want Claude to
  change things. Then nothing, including a bug or a mistaken request, can
  change your tank, because HYDROS itself refuses. With a write key, see
  [Changing things on the controller](changing-things.md);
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

### The mail app password

When email is on ([Sharing](sharing.md#emails-to-the-person-who-asked)), the
server holds a Google app password for its sending Gmail account, read from
Secret Manager as `MAIL_APP_PASSWORD`. It is sent only to smtp.gmail.com,
port 587, after the connection is upgraded to TLS with Google's certificate
checked; that host isn't a setting, so the password can't be pointed
anywhere else. It is never logged or shown. Use an account made only for
this server: an app password can read and send that account's mail. If it
leaks, delete it at <https://myaccount.google.com/apppasswords> and make a
new one.

Mail only ever goes to an address Google verified for the person who asked,
and to the admins in `ADMIN_EMAILS`, and only when something happens (a new
request, an Approve or a Decline, an automatic approval), or to the account that saved a key that
is going unused (a warning, then a switched-off note). An admin's email names the address Google
verified for the person who asked and nothing else about them. Nothing a
visitor types becomes an address, a subject or a header. The `mail` log line names the kind
(`request_received`, `request_approved`, `request_declined`,
`admin_new_request`, `admin_auto_approved`, `key_warning`, `key_off`), whether it went and the kind of failure only.

## What the logs hold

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

- `key_warned` (Info) and `key_switched_off` (Notice): a key that went
  unused got its warning email, or was deleted, with the number of days
  only.
- `access_request` (Info): someone filed a new request for access, with how
  many are waiting. An alert on this line is how the owner gets an email
  ([how](sharing.md#an-email-to-you-when-someone-asks)).
- `access_auto_approved` (Info): someone at a domain in
  `AUTO_APPROVE_DOMAINS`, or anyone while `APPROVALS=off`, was put on the
  list. Nothing else: no address and
  no domain.
- `mail` (Info, or Warning when it fails): an email to someone who asked for
  access or whose key goes unused, or to an admin, with its kind (`request_received`,
  `request_approved`, `request_declined`, `admin_new_request`,
  `admin_auto_approved`, `key_warning`, `key_off`) and
  `sent` or `failed`. A failure names only the kind
  of error (for example `SMTPAuthenticationError` when the app password is
  wrong), never the mail server's own words, which can repeat the address.
- `mail_off` (Warning, at start): only one of `MAIL_FROM` and
  `MAIL_APP_PASSWORD` is set, so no mail is sent.

A person appears in a `write` line as a log ID, the first 12 characters of a
keyed hash of their email address. The admin page shows each person's log ID
next to their address, so only an admin can tell whose line it is.

No line carries an email address, a key, a sensor or
output name, or a reading. Set `LOG_FORMAT=text` for plain lines, or `LOG_FORMAT=json` to get
JSON when running locally. Cloud Logging keeps these logs for 30 days unless
you change the bucket's retention.

---

[Back to the README](../README.md)
