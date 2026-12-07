# hydros-mcp: notes for Claude Code

Read-only MCP server for CoralVue HYDROS reef controllers, deployed to Google
Cloud Run. See README.md for setup.

## Layout
- `src/hydros_mcp/server.py`: FastMCP server and the tools
- `src/hydros_mcp/hydros.py`: HYDROS public API client (api.coralvuehydros.com)
- `src/hydros_mcp/analysis.py`: summaries (stats, on/off runs, flapping)
- `src/hydros_mcp/auth.py`: Google sign-in with an email allow-list, encrypted Firestore storage
- `src/hydros_mcp/tenants.py`: which device key each signed-in user gets; per-user encrypted key store
- `src/hydros_mcp/setup_page.py`: the /setup page where each user saves or deletes their own device key
- `src/hydros_mcp/public_pages.py`: public home page (/) and privacy policy (/privacy) for Google's Branding page; keep the policy in step with what the code stores
- `src/hydros_mcp/admin_page.py`: the /admin page (admins only): allow-list, per-user status, provider key
- `src/hydros_mcp/access.py`: runtime allow-list, replacement provider key, last-used times (encrypted Firestore)
- `src/hydros_mcp/config.py`: settings from environment variables
- `tests/test_server.py`: offline tests against a fake HYDROS API
- `tests/test_multiuser.py`: shared-server tests (per-user keys, setup page, sign-in checks)
- `tests/test_admin.py`: admin page tests
- `tests/test_public_pages.py`: home and privacy page tests
- `cloudbuild.yaml`: test, build and deploy on push to main
- `deploy/setup.sh`: one-time GCP setup, run by the owner in Cloud Shell

## Commands
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -c constraints.txt -e ".[dev]"
pytest -q
```
Pin new dependencies in `pyproject.toml` and regenerate `constraints.txt` with
`pip freeze --exclude-editable` (leave out pytest packages).

## Rules
- **Read-only.** Never add a call to a HYDROS write endpoint (PUT/DELETE/POST
  on overrides or commands). The only allowed non-GET call is
  `POST /api/v1/device/state/session`. Every tool keeps `annotations=READ_ONLY`.
  The test `test_no_write_endpoints_called` must keep passing.
- **Public repo.** Never commit keys, project IDs, project numbers, email
  addresses, Cloud Run URLs or real tank data. Config comes only from
  environment variables (Secret Manager on Cloud Run, `.env` locally, which is
  git-ignored). Test data uses obvious fakes like `hydros_provider_TESTONLY`.
- Only send credentials to https hosts under `coralvuehydros.com`; keep
  `follow_redirects=False`.
- Respect the API's rate limits (README). Cache instead of polling.
- **Users' device keys** are never returned by a tool or the setup page, never
  logged, and only stored through `DeviceKeyStore` (encrypted, keyed by a hash
  of the email). A tool must only ever use the signed-in caller's own key.
- **Admins** come only from environment variables (`ADMIN_EMAILS`, default
  the owner). Nothing on the admin page may grant admin rights. Admin page
  messages come from fixed codes, never from query text.
- Pushing to `main` deploys to production. Work on a branch and let the owner
  merge.
