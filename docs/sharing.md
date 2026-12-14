# Sharing with other reef keepers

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

1. **Add their Google account** on the [admin page](#the-admin-page):
   type it under *Add a Google account*. It works at once.
2. **Only if your Google sign-in app is still in *Testing*:** also add them as
   a test user in the console (**Google Auth Platform → Audience → Test
   users**; the admin page links there). Google has no API for this list.
   Publishing the app once ends this step for good (see
   [Publish the sign-in app](setup.md#publish-the-sign-in-app)).
3. **Send them the setup guide,** `https://…run.app/guide`. The server serves
   it itself; it walks them through the steps below and shows the two
   addresses they need, the setup page (`/setup`) and the connector URL
   (`/mcp`). It names the provider to pick as **HYDROS MCP**, this project's
   own listing in the app. With your own provider key, set `PROVIDER_NAME` to
   the name your provider has in the HYDROS app, or the guide sends people to
   the wrong one. The guide shows a picture of each screen of the device key
   step; the two that show the provider's name are left out when
   `PROVIDER_NAME` is set to another name.
4. **They make a device key** in the HYDROS app: the menu at the top right →
   **Device Properties** → **Manage Device Keys** at the bottom of that screen
   → the round **+** on the Device Keys screen. On the **Issue Device Key**
   screen they pick **your provider** from the list, type a **Key Name**, set
   **Permissions** to **Read only** (or **Read & write**, if they want Claude
   to be able to change things on their controller) and press **Issue Key**.
   Permissions starts on Read & write, so it is worth a look before pressing.
5. **They open the setup page**, sign in with the Google account you added,
   and paste the key. The server checks it with one read call, then stores it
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

## The admin page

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
| Replace your own device key | The [setup page](#sharing-with-other-reef-keepers) link at the bottom |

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
