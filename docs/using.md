# Using Hydros MCP

Hydros MCP lets your AI assistant read your CoralVue HYDROS reef controller,
and, if you allow it, change a few things when you ask. This page is for
people using a server someone else runs. To run your own, see
[Setting up your own server](setup.md).

The server's own page walks you through the same steps, with pictures.

## 1. Ask to join

Open the server's page and press **Sign in with Google**. If you're new, that
asks the owner to add you, and you can add a short note for them. Google shares
only your email address. Each server is run by one person, who lets people in
one at a time.

## 2. Wait for approval

The page shows that your request is waiting. If the server sends email, you get
one when the owner looks at it.

## 3. Make a device key

In the HYDROS app, open the menu at the top right, tap **Device Properties**,
then **Manage Device Keys**, then **+** and **Issue Device Key**. Pick the
provider **HYDROS MCP**, give the key a name and choose:

- **Read only**: your assistant can look but never change anything.
- **Read & write**: your assistant can also override an output, clear an
  override, send an output's command or switch the mode, only when you ask
  ([what that means](changing-things.md)).

Copy the key, paste it on the server's page and press **Save key**. The key is stored
encrypted and never shown again. A key that goes 30 days without use is
switched off; signing in to the page keeps it on.

## 4. Connect your assistant

In Claude, add Hydros MCP from the connector directory, or add the server's
address (it ends in `/mcp`) as a custom connector. Other assistants that take
remote MCP connectors work the same way. Sign in with the same Google account.
The server's page has three short steps for Claude, ChatGPT, Gemini,
Perplexity and Mistral, with each screen if you want it: pick yours on the
**Connect** step.

If you connect before you're approved, the sign-in stops at a page that says
so. Connect again once you're approved.

## 5. Done

Ask your assistant things like:

- "Make a chart of my temperature and pH over the last week."
- "Build me a one-page dashboard of my tank right now."
- "Look at my water changes over the last month. Are the drain and fill
  getting slower?"
- "Is my top-off pump short cycling?"
- "Which of my level sensors look stuck, bouncing or dead?"

Every tool is listed in [Reference](reference.md#tools).

## If something isn't working

- **Your assistant says no device key is saved:** you signed in to the
  connector with a different Google account. Remove the connector and add it
  again, signing in with the account you used on the server's page.
- **Your assistant says HYDROS didn't accept your device key:** the key was
  revoked or deleted in the HYDROS app, or it switched off after 30 days
  without use. Make a new key and save it on the server's page.
- **Your assistant says your key is read only:** you asked for a change with a
  **Read only** key. Make a **Read & write** key if you want to allow changes.
- **Your assistant can't connect, or keeps asking you to sign in:** check the
  connector address, then remove the connector and add it again.
- **Times look off:** give a time with its zone, like "since 8 AM Pacific".

## Stop using it

On the server's page, press **Leave this server**. That deletes your device
key and your place on the list. Also revoke the key in the HYDROS app and
remove the connector in your assistant. To keep your account but stop for now,
press **Delete my key** instead. The server's privacy page (`/privacy`) says
what is kept and for how long.

## Help

Ask the person who runs the server, or open an issue on
[GitHub](https://github.com/nabilschear/hydros-mcp/issues). Issues are
public, so never put a key in one.
