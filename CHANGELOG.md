# Changelog

What people using or running Hydros MCP would notice, newest first. The
version is also on the server's `/health` answer.

## 0.4.0 (December 2026)

- A new setting, `APPROVALS=off`, lets anyone who signs in with Google in
  straight away, with no wait for the owner. The owner still gets an email
  for each, and the Admin tab lists them as approved automatically. The
  privacy page says so while it's off.

## 0.3.9 (December 2026)

- The **Get started** button in the "You're in" email opens a short
  "You're approved" page with one **Sign in with Google** button, which
  takes the person to their next step instead of the home page.
- On the Connect step, **Something else** is now **Other**.

## 0.3.8 (December 2026)

- The Connect step's picker shows ChatGPT's and Gemini's own icons, as their
  sites show them, beside Claude's. ChatGPT's turns white on a dark screen.

## 0.3.7 (December 2026)

- The Connect step leads with the screens: pick Claude, ChatGPT or Gemini and
  the first screen is there, with Back and Next, nothing to expand. The same
  steps in three short lines and the maker's help page follow. Perplexity
  and Mistral moved under **Something else**.
- Saved device keys are kept until deleted. Switching off keys that go unused
  is now off unless the owner sets `KEY_IDLE_DAYS` (it used to default to 30
  days): CoralVue counts only keys that make a request in a quarter, so a
  saved key nobody uses isn't counted either way. The "Stays on until" line
  is gone from the app page with it.

## 0.3.6 (December 2026)

- The home page is shorter and reordered: "Manage your reef tank with AI",
  what it does, **How it works**, then **Free and open source** and
  **Official HYDROS API**, and "Ready to get started?" beside the button.
- The sign-in button is Google's standard **Sign in with Google** button
  (drawn by the page; no Google script is loaded).
- Every page ends with one row of links (source, MIT License, security,
  privacy, terms, contact) and one note that the project is unofficial.
- The privacy and security pages are rewritten: each opens with a TL;DR, the
  privacy page lists what is kept in one table, and the security page has a
  picture of what travels where and what is encrypted, with the detail folded
  under **Details**. They name the project's author and say who runs the
  server (new optional setting `OPERATOR_NAME`).
- The pages say "AI assistant" instead of "assistant".
- Asking for access is just the button. The optional note for the owner is
  gone from the form, the admin page and the admins' email, and so is the
  "New here?" line under the button.

## 0.3.5 (December 2026)

- People at a domain the owner names are approved as soon as they sign in,
  with no wait. It comes set to `coralvue.com`, so CoralVue's staff can try
  the server; `AUTO_APPROVE_DOMAINS` changes the list or turns it off. Only
  an address Google verified counts, and only the exact domain.
- The owner still gets an email ("Someone was approved automatically"), the
  person still gets **You're in**, and the Admin tab marks them *approved
  automatically*. Removing one keeps them out until the owner says otherwise.

## 0.3.4 (December 2026)

- The Connect step is shorter. Pick your assistant and you get three short
  steps (copy the address, where to add it, paste and sign in) and a link to
  that assistant's own help page. Its screens, one at a time, are still
  there under **See each screen**.
- Perplexity's steps follow its help page as it reads now: **Add custom**,
  **Add MCP connector**, **Remote**, then **Add as plugin** and **Connect**.

## 0.3.3 (December 2026)

Fixes from a security review. Nothing was known to be misused.

- One person can save at most 5 different device keys in a quarter, and can
  have a key checked only a few times a minute. Each key HYDROS answers for
  counts toward what CoralVue bills, and before this one approved person
  could run that count up by replacing their key over and over. Admins are
  not held to the 5.
- A cookie, form token or address with unusual characters is now simply
  wrong. Before, a few of them made the server log an error, which anyone
  could have used to set off the owner's error alert.
- A time window that isn't a sensible length gets plain words.
- Pages ask browsers to stay on https (`Strict-Transport-Security`).

## 0.3.2 (December 2026)

- Gemini's steps on the Connect step show real pictures of Gemini's own
  screens in place of drawings, and follow where Gemini keeps connectors
  now: **More**, **Customize**, the **Connectors** tab, **+ Custom**.

## 0.3.1 (December 2026)

- Times on the app page and the admin page show in your own time zone, as
  your browser gives it.
- The server remembers that zone for people on the list, so the email
  about a key that is about to switch off gives the date in their own
  time. The server's zone (`DISPLAY_TZ`) is only the fallback.

## 0.3.0 (December 2026)

- A short terms of use page at `/terms`, linked in every page's footer.
- **Leave this server** on the app page: deletes your key and your place on
  the list, after asking once more.
- **Delete my key** asks once more before it deletes.
- The logo at the top of every page goes home, and the pages have a
  "Skip to content" link and a main landmark for screen readers.
- The privacy page opens with a short summary.
- Plain wording on the admin page about requests for access, and a help row
  for a key that switched off after going unused.
- Link previews show the name, a description and the logo; `robots.txt`
  keeps search engines to the public pages.

## 0.2.0 (December 2026)

- Answers get times right: every time carries its offset, a time given with
  no offset is read in the server's zone (`DISPLAY_TZ`), and assistants are
  asked to tell people times in their own zone.
- Assistants are asked to answer in the person's own units (°F, specific
  gravity) instead of HYDROS's fixed ones.
- A tool that fails is marked as failed, so every assistant can tell.
- A device key that HYDROS stops accepting gets plain words and a link to the
  person's page, instead of a note about the server's secrets.
- Assistants see the server as "Hydros MCP", the name the pages use.
- One app page at `/` for asking to join, saving a device key and connecting
  an assistant, with an Admin tab for admins.
- Emails: request received, approved and declined, a note to admins about a
  new request, and a warning before a key that goes 30 days unused is
  switched off. All in one layout with the logo.
- Other assistants than Claude can sign in (ChatGPT, Gemini, Mistral,
  Perplexity, Grok, Copilot Studio, Cursor, VS Code), from a fixed list.
- People ask for access on the page, and the owner approves or declines on
  the admin page.
- The admin page shows when each key was last used and how many keys were
  used this quarter.
- Tool titles, for connector directories.
- A lint check and Dependabot for GitHub Actions, plus SECURITY.md,
  CONTRIBUTING.md and issue templates.

## 0.1.0 (December 2026)

- First version: read tools for live state, history, on/off runs, flapping
  sensors and the event log; write tools for overrides, commands and the
  operating mode with a write key; Google sign-in with an allow-list; each
  person's own device key, stored encrypted; reads paced under HYDROS's
  limits; auto-deploy from GitHub to Cloud Run.
