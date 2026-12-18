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

A second workflow (`.github/workflows/codeql.yml`) runs GitHub's free code
scanning over the Python code at the same times; what it finds shows under
the repository's **Security** tab.

Dependabot (`.github/dependabot.yml`) opens a pull request when a pinned
Python package has a security fix, when the Dockerfile's base image has been
rebuilt, and when an Action used by the workflows has a new version. The
Actions and the base image are named by their exact commit or digest, so a
build only ever runs what was checked.

Three switches in the repository's **Settings** make it stronger. Under
**Advanced Security**, **Dependabot alerts** emails you when a dependency
gets an advisory, and **Dependabot security updates** lets Dependabot open
the pull request that fixes it (the Python part of `dependabot.yml` does
nothing without it). Adding the `Tests` and `Dependency audit` checks as
required in the `main` ruleset stops a pull request merging while either is
red.

## What's untested

- **Everything that has been tried was tried on one real system, by one
  person.** The tests use a fake HYDROS API built from CoralVue's reference.
  The first real run of the reading tools showed what the reference doesn't
  say: a week of on/off history is too much for one request, inputs log
  their unchanged value about hourly, a renamed input keeps its old spelling
  in the series list, and the event log holds schedule steps but no alerts.
  The handling of each was then written and tested against the fake API
  only, so expect another small fix or two on other controllers.
- **Each write tool has run once on that same controller.** An override was
  set on one on/off output and cleared again, one output was sent a one-off
  command, and the mode was switched and switched back. The controller
  confirmed each. Still unproven in practice: the exact wording HYDROS uses
  when it refuses a read-only key (the tool recognises the wording in the
  reference and otherwise passes HYDROS's own message through), what the
  control list contains on other systems, and what scale level values use.
  Try your first write on something harmless, such as a light, and check it
  in the HYDROS app.
- The server runs in one real Google Cloud project: Cloud Run, Firestore
  and Secret Manager, Google sign-in through Claude's custom connector, and
  a device key saved on the server's page all work there. `setup.sh` as it
  stands now hasn't been run start to finish in a new project.
- Replacing the server secret (`SERVER_SECRET_PREVIOUS`) is tested against
  in-memory and fake Firestore stores only. The Cloud Shell commands for it
  follow Google's documentation and haven't been run in a real project.
- Auto-deploy works in that project: `deploy/auto-deploy.sh` created the
  webhook trigger, and a merge to `main` was then tested, built and deployed
  by itself. Not yet seen: a merge whose tests fail in the build, which
  should stop before anything is deployed.
- Sharing is untested end to end. Nobody has yet followed the app page
  (`/`) from a second Google account and saved a second device key on
  the same server.
- Asking for access on the app page and its buttons on the admin page are
  covered by tests against a fake token endpoint. Nobody outside the list
  has yet asked through real Google sign-in and been approved.
- The admin page hasn't been run against real Google sign-in. Its sign-in,
  CSRF checks, allow-list edits and provider key swap are covered by tests
  against a fake token endpoint.

If something fails, the Cloud Run logs (**Cloud Run → hydros-mcp → Logs**)
show why. HYDROS API errors are passed back to Claude with a plain hint
(bad key, rate limit, no recent state, and so on).

---

[Back to the README](../README.md)
