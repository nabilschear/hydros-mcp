# Working on the code

[Editing from anywhere](#editing-from-anywhere) · [Checks on pull requests](#checks-on-pull-requests) · [What's untested](#whats-untested)

## Editing from anywhere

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

## Checks on pull requests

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

---

[Back to the README](../README.md)
