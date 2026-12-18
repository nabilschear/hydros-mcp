<p align="center"><img src="src/hydros_mcp/static/logo.png" alt="Hydros MCP logo" width="128" height="128"></p>

# Hydros MCP

[![tests](https://github.com/nabilschear/hydros-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/nabilschear/hydros-mcp/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An [MCP](https://modelcontextprotocol.io) server for CoralVue HYDROS reef
controllers. It lets an AI assistant (Claude, ChatGPT, Gemini and others)
read your controller's live state, sensor
history, and event log, so you can ask things like *"which level sensors have
been flapping this month?"* or *"how long did each water change drain run last
week?"*. With a device key that has write access it can also change a few
things when you ask: override an output, clear an override, send an output's
one-off command, or switch the operating mode
(see [Changing things on the controller](docs/changing-things.md)).

**Unofficial.** This is an independent open source project. It is not
affiliated with, made by or endorsed by CoralVue
(see [Not affiliated](#not-affiliated)).

It runs on Google Cloud Run behind Google sign-in that only lets in the Google
accounts you list, and you add it to your AI assistant as a custom connector. One server can also serve other reef keepers: each signs in with Google
and saves their own device key, so each reaches only their own tank. A saved
key that goes 30 days without use is switched off, with a warning email first
([Keys that go unused](docs/sharing.md#keys-that-go-unused)).

- **Read-only unless you choose otherwise:** HYDROS fixes each device key as
  read or write when you create it. With a **Read only** key the API itself
  refuses every change, whatever the code or the AI assistant does.
- **Official API:** it uses CoralVue's public HYDROS API
  (`api.coralvuehydros.com`). It does not use your HYDROS app password.
- **Only Google Cloud:** hosting, sign-in, secrets and builds all run in
  Google Cloud, for about $0 a month ([Costs](docs/reference.md#costs)).
  GitHub's free checks run the tests on each pull request.

> **Tested on one real system only.** The server was built from CoralVue's
> API reference and tested against a fake API; every tool has since run on
> one real controller. See
> [What's untested](docs/development.md#whats-untested).

## What you can ask

- "Are any of my level sensors flapping? Compare the last 3 days to the month."
- "How long did each auto water change drain and fill take over the past 2
  weeks? Which ones were slowest?"
- "Show the event log for the last water change."
- "What's alarming right now?"
- "Put the tank in Feeding mode." (write access)

Nine tools read: live state, sensor history, on/off runs, flapping sensors,
the event log, overrides and what can be controlled. Four change things and
need a write key: set an override, clear one, send an output's command and
switch the mode. The full list is in [Tools](docs/reference.md#tools).

## Set it up

**Invited to someone else's server?** You don't need any of this. Open their
server's address in a browser and sign in: the page walks you through it.

To run your own, follow [Setting up your own server](docs/setup.md):

1. [Get your HYDROS API keys](docs/setup.md#1-get-your-hydros-api-keys): a
   provider key from CoralVue and a device key from the HYDROS app.
2. [Put the code on GitHub](docs/setup.md#2-put-the-code-on-github).
3. [Deploy to Cloud Run](docs/setup.md#3-deploy-to-cloud-run-one-time) with
   `bash deploy/setup.sh`, then
   [save your device key](docs/setup.md#save-your-device-key) and
   [publish the sign-in app](docs/setup.md#publish-the-sign-in-app).
4. [Turn on auto-deploy from GitHub](docs/setup.md#4-turn-on-auto-deploy-from-github),
   so each push to `main` is tested and deployed.
5. [Add it to your AI assistant](docs/setup.md#5-add-it-to-claude) (Claude or another) as a custom connector.

Or skip Cloud Run and use it only on your own computer:
[Running locally](docs/setup.md#running-locally-optional).

## Docs

| Doc | What's in it |
|---|---|
| [Using Hydros MCP](docs/using.md) | For people using someone else's server: ask to join, make a device key, connect |
| [Setting up your own server](docs/setup.md) | The five steps above in full, and running locally |
| [Sharing with other reef keepers](docs/sharing.md) | Inviting people, what to check with CoralVue first, and the admin page |
| [Changing things on the controller](docs/changing-things.md) | What a write key allows, the risks, and the checks before anything is sent |
| [Security notes](docs/security.md) | Who can sign in, where keys and secrets live, and what the logs hold |
| [Reference](docs/reference.md) | Every tool, every setting, the HYDROS API limits and costs |
| [Working on the code](docs/development.md) | Editing from anywhere, checks on pull requests, and what's untested |
| [Changelog](CHANGELOG.md) | What changed in each version |
| [Contributing](CONTRIBUTING.md) and [Security](SECURITY.md) | How to help, and how to report a security problem privately |

## Not affiliated

This project isn't made or endorsed by CoralVue. HYDROS is CoralVue's
trademark. The unofficial `pyhydros` library uses the HYDROS app's private
cloud and your app password; this project deliberately doesn't.

## License

MIT
