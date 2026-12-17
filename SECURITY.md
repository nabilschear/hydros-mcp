# Security

Hydros MCP can change equipment that keeps animals alive, and it holds
people's HYDROS device keys, so security reports are very welcome.

## Reporting a problem

Please don't open a public issue. Use **Report a vulnerability** on this
repository's **Security** tab, which reaches the maintainer privately. Say
what you found and how to reproduce it. Never include a real device key,
provider key or anything from your own tank.

You'll get a reply within a week. Fixes go out as soon as they're merged,
because a merge to `main` deploys.

## What's in scope

- This code: the MCP server, its sign-in, the app and admin pages, the
  emails, and the deploy scripts.
- Anything that lets someone read another person's tank, change a
  controller they don't own, see a saved key, or get past the allow-list.

CoralVue's HYDROS API and app aren't part of this project: report problems
there to CoralVue.

How the server protects keys and accounts is in
[docs/security.md](docs/security.md).
