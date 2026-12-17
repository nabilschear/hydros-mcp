# Contributing

Thanks for helping. Issues and pull requests are both welcome.

## Before you start

- Read [CLAUDE.md](CLAUDE.md): it's the short list of rules the code keeps,
  written for coding assistants but just as true for people. The big ones:
  writes stay narrow, logs hold no tank or personal data, and nothing private
  goes in the repo.
- For anything bigger than a fix, open an issue first so we can agree on it.

## Working on the code

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -c constraints.txt -e ".[dev]"
pytest -q
ruff check src tests
```

The tests run against a fake HYDROS API, so you don't need a controller or
any keys. [docs/development.md](docs/development.md) has more, including how
to edit from a browser.

## Pull requests

- Keep each one to one change, with tests.
- Say what a person would notice, before and after.
- Never include keys, project IDs, email addresses, server addresses or real
  tank data, in code, tests or screenshots. Use obvious fakes like
  `hydros_provider_TESTONLY`.
- The tests, the lint check and the dependency audit run on every pull
  request and must pass.
- Note anything people would notice in [CHANGELOG.md](CHANGELOG.md).

A merge to `main` deploys the maintainer's server, so pull requests are
merged by the maintainer.
