# Sharing with other reef keepers

**In short:** people press **Sign in with Google** on your server's page,
which files a request. You approve or decline it on the **Admin** tab. Each
person then saves their own device key, so they only ever reach their own
tank. Anyone can leave on their own with **Leave this server**.

One server can serve other reef keepers too. Each person signs in with their own Google
account and saves their own device key on the server's page. Every
tool call then uses the caller's own key, so nobody can read or change
anyone else's tank, and each controller keeps its own HYDROS rate limits.
Each person decides for their own tank whether the key is **Read only** or
has write access.

**How keys are chosen**

| Who | Which device key |
|---|---|
| Everyone on the allow-list, you included | Only the one they saved on the server's page. Until then, tools answer with a message pointing them there. |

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
- API access is free for any number of keys through **December 31, 2026**.
  After that it stays free while **20 or fewer device keys** make a request
  with your provider key in a billing quarter; a key that makes no request
  doesn't count. The [admin page](#the-admin-page) shows how many were used
  this quarter. Read CoralVue's API terms for what more than 20 costs.
- Rate limits are per device, not per provider, so friends don't eat into your
  allowance.

**Letting a friend in** (about five minutes, and never a deploy):

1. **Put their Google account on the list.** Either way works at once:
   - **They ask.** Send them the server's address, `https://…run.app/`.
     They press **Ask for access**, sign in with Google, and you find
     their request on the [admin page](#the-admin-page) under *Access
     requests*, where you press **Approve** or **Decline**. See
     [Requests for access](#requests-for-access).
   - **You add them.** Type their address on the admin page under *Add a
     Google account*.
2. **Only if your Google sign-in app is still in *Testing*:** also add them as
   a test user in the console (**Google Auth Platform → Audience → Test
   users**; the admin page links there). Google has no API for this list.
   Publishing the app once ends this step for good (see
   [Publish the sign-in app](setup.md#publish-the-sign-in-app)).
3. **Tell them to come back to `https://…run.app/`.** It's one page that
   remembers them (they stay signed in for 30 days) and walks them through
   the rest as steps with pictures: Ask, Approval, Device key, Connect, Done. Making a device key is a small
   Back/Next wizard with a picture of each HYDROS app screen, and Connect lets
   them pick their assistant (Claude, ChatGPT, Gemini or
   something else) and walks them through it one step at a time, with a real
   picture of the AI assistant's screen where one has been captured (Gemini so
   far) and a plain drawing elsewhere.
   It shows the connector URL (`/mcp`) when they get there. It names the provider to pick as **HYDROS MCP**, this project's
   own listing in the app. With your own provider key, set `PROVIDER_NAME` to
   the name your provider has in the HYDROS app, or the page sends people to
   the wrong one. The page shows a picture of each screen of the device key
   step; the two that show the provider's name are left out when
   `PROVIDER_NAME` is set to another name.
4. **They make a device key** in the HYDROS app: the menu at the top right →
   **Device Properties** → **Manage Device Keys** at the bottom of that screen
   → the round **+** on the Device Keys screen. On the **Issue Device Key**
   screen they pick **your provider** from the list, type a **Key Name**, set
   **Permissions** to **Read only** (or **Read & write**, if they want Claude
   to be able to change things on their controller) and press **Issue Key**.
   Permissions starts on Read & write, so it is worth a look before pressing.
5. **They come back to the page** (signed in, or they sign in with the same
   Google account) and paste the key. The server checks it with one read call, then stores it
   encrypted. They can replace or delete it there any time, and can revoke it
   in the HYDROS app.
6. **They add the connector in Claude** ([how](setup.md#5-add-it-to-claude)) and sign in with the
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

## Requests for access

The server's page, `https://…run.app/`, shows anyone who isn't signed in
one button, **Ask for access**. The sign-in is what files
the request, so the address on it is one Google verified, not one somebody
typed. The page then tells the person where they stand: the request is in,
it is still waiting, the account is already on the list, or it was turned
down, and it keeps showing that when they come back. Asking never lets anyone in: only your **Approve** does,
except for a domain you name ([below](#approving-a-domain-automatically)).

On the admin page, *Access requests* lists who is waiting and when they asked:

- **Approve** puts the address on the list at once and deletes the request.
  With [email set up](#emails-to-the-person-who-asked) the server emails them
  a link to the page; without it, tell them yourself (the page shows them the
  next step when they come back). Approve waits while every device key is in use
  (`MAX_DEVICE_KEYS`), because that person couldn't save a key.
- **Decline** deletes the request and keeps the address under
  *Turned down* for 90 days, so the same account can't ask over and over.
  **Forget** there removes it sooner and lets them ask again.
- **Stop taking requests** closes the page to new requests until you press
  **Take requests again**. Nothing needs a deploy.

The limits that keep the page from being abused: only an address Google
verified, one request per address, at most 25 waiting at a time, at most 10
new ones an hour, and a request nobody answers is deleted after 30 days.

**Asking only works for everyone once the Google sign-in app is
published** ([how](setup.md#publish-the-sign-in-app)). While the app is in
*Testing*, Google itself turns away anyone who isn't a listed test user
before the server ever sees them.

### Turning approvals off

Set `APPROVALS=off` on the service to let everyone in without waiting for
you: whoever signs in with Google goes onto the list at once, by the same
path as a domain in `AUTO_APPROVE_DOMAINS` below. Each admin still gets
"Someone was approved automatically on Hydros MCP", the person gets
**You're in**, and the Admin tab lists them, marked *approved
automatically*. `MAX_DEVICE_KEYS`, **Stop taking requests** and **Remove**
still hold. Delete the setting, or set it to `on`, to go back to approving
each person.

### Approving a domain automatically

`AUTO_APPROVE_DOMAINS` names domains whose people skip the wait. It comes set
to `coralvue.com`, so CoralVue's own staff can try the server without waiting
for you. Set it to nothing to turn it off, or to your own list, separated by
commas.

- Someone who presses **Ask for access** and signs in with a Google account
  at one of those domains goes onto the list at once.
- Only an address Google verified counts, and the part after the `@` has to
  be the domain exactly. A subdomain or a look-alike (`coralvue.com.example`,
  `notcoralvue.com`) files an ordinary request.
- You still hear about it: with email set up, each admin gets "Someone was
  approved automatically on Hydros MCP" and the person gets **You're in**.
- They show under *People* like anyone else, marked *approved automatically*.
- **Remove** takes them out and puts the address under *Turned down* for 90
  days, so signing in again doesn't let them back in. **Forget** there, or
  adding them by hand, undoes that.
- It holds to the same limits as your own Approve: nobody is let in while
  you've stopped taking requests or while every device key is in use. They
  file an ordinary request instead, or are let in the next time they sign in
  once there's room.
- A public mail domain such as `gmail.com` is refused, and so is anything
  that isn't a plain domain name; the server won't start with one.

It matches Google accounts only. A company whose mail isn't with Google can
still have Google accounts on its addresses, but most of its people won't.

### An email to you when someone asks

With [email set up](#emails-to-the-person-who-asked), the server emails each
admin itself when a new request comes in: one email each, subject "Someone
asked for access to Hydros MCP", from the sending account. It names the
address Google verified for the person, says how many others are waiting and
links to the admin page. Asking again sends nothing.

Without email set up, or if you'd rather have it as well, a Cloud Monitoring
alert works too. The server writes one log line per new request,
`access_request`, holding only how many are waiting, and an alert can email
you when that line appears. That email says a request is waiting and
carries whatever you put in the policy's note, such as your admin page
address. It never holds the person's address.

Run this once in Cloud Shell. It uses an email notification channel, so
make one first if you have none (**Monitoring → Alerting → Edit
notification channels → Email**; any address or group you can read):

```bash
gcloud beta monitoring channels list --format="table(name,type,labels.email_address)"

cat > request-alert.json <<'JSON'
{
  "displayName": "Hydros MCP: access request waiting",
  "documentation": {
    "subject": "Someone asked for access to Hydros MCP",
    "content": "Someone asked for access to your Hydros MCP server. Open its admin page to approve or decline.",
    "mimeType": "text/markdown"
  },
  "conditions": [{
    "displayName": "A new access request was logged",
    "conditionMatchedLog": {
      "filter": "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"hydros-mcp\" AND jsonPayload.message=\"access_request\""
    }
  }],
  "combiner": "OR",
  "alertStrategy": {
    "notificationRateLimit": {"period": "300s"},
    "autoClose": "1800s"
  },
  "notificationChannels": ["PASTE_THE_CHANNEL_NAME_FROM_THE_LIST"]
}
JSON
gcloud monitoring policies create --policy-from-file=request-alert.json
```

The `subject` line is the email's subject; without it Google writes a long
one of its own. Add your admin page address to the `content` line if you
want a link in the email (`[Open the admin page](https://…/admin)` works);
it stays in your project, not in this repository. At most one email
goes out every five minutes, however many requests arrive. Alerting is free
as of December 2026. Google has said it will start charging for alerting no
sooner than September 2027 ($0.35 a month for each metric an alerting
policy names); its pricing page doesn't say plainly whether an alert on a
log line like this one counts, so look again before then.

### Emails to the person who asked

Optional, and off until you set it up. Once on, the server sends three short
emails, each only to the address Google verified when the person signed in
to ask:

- **We got your request**, when a new request comes in (asking again sends
  nothing).
- **You're in**, when you press Approve (or when someone is approved
  automatically): a **Get started** button to a short "You're approved"
  page whose one **Sign in with Google** button opens their next step, the
  device key.
- **Your request**, a short decline note, when you press Decline.

Every email is HTML in one layout, with the logo inside the mail (nothing
loaded from elsewhere), a heading, a line or two and one button to the
server's page, in light and dark. Each also has a plain-text copy for mail
apps that don't show HTML.

Each admin also gets the email about a new request
([above](#an-email-to-you-when-someone-asks)), or the one about someone approved
automatically ([above](#approving-a-domain-automatically)).
The same account also sends the two emails about a key that goes unused
([Keys that go unused](#keys-that-go-unused)).

The page then says an email will come, and the
admin page says whether each one went. A failed send never stops a request
or an approval; the log gets a `mail` line with the kind of failure only.
Replies go to `CONTACT_EMAIL` when it's set, otherwise to the sending
account.

Mail goes out through a Gmail account, so there's no mail service to pay for.
Use a new free one made just for this, not your own:

1. Make the Gmail account. Its address is what people see the mail come
   from.
2. Turn on 2-Step Verification for it (Google Account → **Security**). Google
   only offers app passwords once that's on.
3. Make an app password at <https://myaccount.google.com/apppasswords> (name
   it "Hydros MCP"). Google shows 16 letters once; you'll paste them in the
   next step. Don't put them anywhere else.
4. In Cloud Shell, store it in Secret Manager, let the service read it, and
   turn mail on (paste the app password when asked; it isn't shown):

```bash
read -rsp "App password: " P && printf '%s' "$P" | tr -d ' ' \
  | gcloud secrets create hydros-mcp-mail-password --replication-policy=automatic --data-file=- && unset P
RUN_SA="$(gcloud run services describe hydros-mcp --region=us-west1 --format='value(spec.template.spec.serviceAccountName)')"
gcloud secrets add-iam-policy-binding hydros-mcp-mail-password \
  --member="serviceAccount:$RUN_SA" --role=roles/secretmanager.secretAccessor
gcloud run services update hydros-mcp --region=us-west1 \
  --update-secrets=MAIL_APP_PASSWORD=hydros-mcp-mail-password:latest \
  --update-env-vars=MAIL_FROM=YOUR-NEW-ADDRESS@gmail.com
```

To change the sending address later (say, to your own domain), make an app
password for the new account, add it as a new version of the secret
(`gcloud secrets versions add hydros-mcp-mail-password --data-file=-`) and
change `MAIL_FROM`. To turn mail off, remove either setting:
`gcloud run services update hydros-mcp --region=us-west1 --remove-env-vars=MAIL_FROM`.
If you change the new account's password, Google cancels its app passwords,
so make a new one and add it the same way.

Gmail allows a free account a few hundred emails a day, far more than this
server sends. One secret is within Secret Manager's free tier.

## Keys that go unused

Saved keys are kept until the person deletes theirs, leaves, or an admin
removes them. That costs nothing with CoralVue, which counts only the keys
that make a request in a quarter: a saved key nobody uses isn't counted.

If you would rather not hold keys nobody uses (fewer stored keys, and places
freed under `MAX_DEVICE_KEYS`), set `KEY_IDLE_DAYS` to a number of days, for
example `30`. A saved key that goes that long without use is then switched
off: the server deletes it. The person stays on the list and can save a key
again on the app page any time. With it on:

- **What counts as use:** a tool call with the key, saving it, or signing in
  to the app page with the same Google account. Each starts the days
  again.
- **The warning:** with [mail](#emails-to-the-person-who-asked) on, the person
  gets one email 5 days before, with a link to the app page. The link only works
  for whoever signs in, so a forwarded email can't keep someone else's key on.
  They get one more email when it is switched off. With mail off, keys are
  switched off all the same.
- **When it runs:** nothing runs on a timer. The server checks a person's key
  each time they use it or open the app page (a key past its date is
  switched off then, never used once more), and checks everyone at most every
  6 hours while it is in use (any tool call or a visit to the admin page). So
  a warning or a switch-off can come a few hours after its day.
- **What CoralVue still counts:** a key that was switched off still counts for
  the quarter it was used in, like any deleted key.

With it on, the app page shows each person, next to their saved key, the date it stays on until.

## The admin page

`https://…run.app/admin`, from any browser. Only admins can open it:
`ADMIN_EMAILS` on the Cloud Run service, or by default the owner (the first
address in `ALLOWED_EMAILS`). It uses the same Google sign-in as the server's
page and the same 30-day session, so it needs no extra redirect URI. Admin
rights are checked on every visit, so removing an address from `ADMIN_EMAILS`
takes effect at once. An admin who opens the server's page lands on **Admin**.
For an admin, the server's page and the admin page are two tabs, **My setup**
and **Admin**, and one sign-in opens both (signing out of either signs out of
both). Nobody else sees the tabs.
It follows the browser's light or dark setting, and on a phone each table
turns into a stack of cards.

| You can | How |
|---|---|
| See everyone who can sign in | Each row shows whether they saved a device key (and for which controller), how long ago a tool last used that key (point at it for the exact time), and the date the key switches off if it stays unused, with when they were warned and last kept it on ([more](#keys-that-go-unused)) |
| See how many keys CoralVue would count | The two boxes above the list: keys saved, and the device keys used this quarter, and last quarter's number. A key that was replaced, deleted or removed still counts for the quarter it was used in |
| Answer a request for access | **Approve** or **Decline** under *Access requests* ([more](#requests-for-access)) |
| Let someone in without a request | The *Add a Google account* box under the list. Works at once |
| Stop or restart taking requests | **Stop taking requests** / **Take requests again** |
| Take someone out | **Remove**. Stops their tool calls at once and deletes their saved key. Someone at an [automatically approved domain](#approving-a-domain-automatically) also goes under *Turned down*, so they stay out |
| Delete someone's saved key without removing them | **Delete key** |
| Replace the HYDROS provider key | Open *Replace the provider key* under *HYDROS provider key* and paste it. It's checked with one read of your controller first |
| Go back to the Secret Manager provider key | **Go back to the Secret Manager key** |
| Replace your own device key | The **My setup** tab at the top |
| Sign out | **Sign out**, top right |

What it can't do, and why:

- **Make someone an admin.** Admins come only from `ADMIN_EMAILS` (a Cloud
  Run setting), so a bug or a stolen admin session can't add admins.
- **Edit Google's test user list.** Google has no API for it (the old IAP
  OAuth Admin API never covered test users and was shut down in March 2026).
  Publish the sign-in app once instead ([see here](setup.md#publish-the-sign-in-app)), or add test users in the
  console; the page links there.
- **Replace the Google client secret or the server secret.** The client
  secret has to be made in the console anyway (re-run `setup.sh` for it), and
  the server secret is what protects everything this page saves, so it is
  changed from Cloud Shell:
  [Replacing the server secret](security.md#replacing-the-server-secret).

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

[Back to the README](../README.md)
