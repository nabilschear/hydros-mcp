"""Settings, all read from environment variables.

Nothing secret or personal lives in this repository. On Cloud Run the secret
values arrive as environment variables mounted from Secret Manager; locally
they come from a `.env` file that git ignores.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .clients import split_extra

DEFAULT_SOURCE_URL = "https://github.com/nabilschear/hydros-mcp"

# The path of the MCP endpoint, the one address people paste into their assistant.
MCP_PATH = "/mcp"

# This project's own entry in the HYDROS app's list of providers, as the app
# shows it. A copy run with another provider key sets PROVIDER_NAME to its own.
DEFAULT_PROVIDER_NAME = "HYDROS MCP"


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    if value is not None:
        value = value.strip()
    return value or default


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader for local runs (does not override real env vars)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


def _flag(name: str, default: bool) -> bool:
    """An on/off setting. A value that is neither stops the server rather than guessing."""
    raw = (_env(name) or "").lower()
    if not raw:
        return default
    if raw in ("on", "true", "yes", "1"):
        return True
    if raw in ("off", "false", "no", "0"):
        return False
    raise SystemExit(f"{name} must be 'on' or 'off'")


def _count(name: str, default: int) -> int:
    """A whole number of zero or more. Anything else stops the server rather than guessing."""
    raw = (_env(name) or "").strip()
    if not raw:
        return default
    if not raw.isdigit():
        raise SystemExit(f"{name} must be a whole number, 0 or more")
    return int(raw)


def _email_list(raw: str | None) -> list[str]:
    return [e.strip().lower() for e in (raw or "").split(",") if e.strip()]


# CoralVue makes the HYDROS controller and runs the API this server calls, so
# its own staff are let in without waiting. A copy of this server that doesn't
# want that sets AUTO_APPROVE_DOMAINS to nothing.
DEFAULT_AUTO_APPROVE_DOMAINS = "coralvue.com"

# Mail domains where anyone can get an address. Approving one of these
# automatically would open the server to everybody, so it stops the server.
_OPEN_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
    "yahoo.com", "ymail.com", "icloud.com", "me.com", "mac.com", "aol.com", "proton.me",
    "protonmail.com", "pm.me", "gmx.com", "gmx.net", "mail.com", "zoho.com", "yandex.com",
    "fastmail.com", "hey.com", "duck.com", "tutanota.com", "tuta.com",
})
_DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*\.[a-z]{2,}")


def split_domains(raw: str | None) -> list[str]:
    """AUTO_APPROVE_DOMAINS as a list of whole domain names, lower case.

    Each entry must be one plain domain (no @, no wildcard, no address), and
    never a public mail domain. Anything else stops the server rather than
    letting in more people than the owner meant."""
    domains: list[str] = []
    for entry in (raw or "").split(","):
        domain = entry.strip().lower()
        if not domain:
            continue
        if len(domain) > 253 or not _DOMAIN.fullmatch(domain):
            raise SystemExit("AUTO_APPROVE_DOMAINS must be plain domain names like example.com, "
                             "separated by commas")
        if domain in _OPEN_MAIL_DOMAINS:
            raise SystemExit("AUTO_APPROVE_DOMAINS can't hold a public mail domain: anyone can "
                             "get an address there")
        if domain not in domains:
            domains.append(domain)
    return domains


@dataclass
class Settings:
    # HYDROS API credentials (secrets)
    provider_key: str | None
    # Local modes only (stdio, or AUTH_MODE=none on 127.0.0.1), which have no
    # sign-in and no app page. A server with Google sign-in never uses it:
    # there every account, the owner's included, saves its own key on the app page.
    device_key: str | None
    api_base: str = "https://api.coralvuehydros.com"

    # How to run
    transport: str = "http"  # "http" (Cloud Run / remote) or "stdio" (local desktop app)
    host: str = "0.0.0.0"
    port: int = 8080
    auth_mode: str = "google"  # "google" or "none" (none is only for local testing)

    # Offer the tools that change the controller (overrides, commands, mode).
    # HYDROS still refuses them for a device key created as Read only.
    # WRITE_TOOLS=off removes them, so the server can only read.
    write_tools: bool = True
    # The most changes one person may send in a minute and in an hour
    # (clearing an override is never limited). 0 switches a limit off.
    write_limit_per_minute: int = 6
    write_limit_per_hour: int = 30
    # APPROVALS=off lets anyone Google verifies in at sign-in, with no wait for
    # an admin, as if every domain were in AUTO_APPROVE_DOMAINS: the admins
    # still get the "approved automatically" email, the Admin tab still lists
    # everyone, and the limits below and an admin's Remove still hold. On (the
    # default), everyone else asks and waits.
    approvals: bool = True
    # The most device keys the server will hold, one per person. CoralVue's
    # API terms count device keys per provider, so check them before raising
    # this; 0 means no cap.
    max_device_keys: int = 20
    # A saved device key that goes this many days without use is switched off
    # (deleted; the person can save one again). 0, the default, keeps keys
    # until deleted: CoralVue counts only keys that make a request in a
    # quarter, so a saved key nobody uses costs nothing.
    key_idle_days: int = 0

    # Public URL of the deployed service, e.g. https://hydros-mcp-123.us-west1.run.app
    base_url: str | None = None

    # Google sign-in (OAuth client created in the GCP console)
    google_client_id: str | None = None
    google_client_secret: str | None = None
    allowed_emails: list[str] = field(default_factory=list)
    # The owner's account(s). Only used as the default for ADMIN_EMAILS; it has
    # nothing to do with device keys. Default: the first address in ALLOWED_EMAILS.
    owner_emails: list[str] | None = None
    # Accounts that may open the admin page (/admin). Default: the owners.
    admin_emails: list[str] | None = None
    # Project ID, only used to link the admin page to the right console pages.
    gcp_project: str | None = None

    # Random secret used to sign tokens and encrypt stored OAuth state
    server_secret: str | None = None
    # The secret that was in use before SERVER_SECRET was replaced. Set only
    # while changing over: records saved under it are still read, and are
    # saved again under the new secret as they are read (`docs/security.md`,
    # "Replacing the server secret"). It never signs or encrypts anything new.
    server_secret_previous: str | None = None

    # Where OAuth state is kept: "firestore" (Cloud Run) or "memory" (local)
    storage: str = "firestore"
    firestore_database: str | None = None

    # Time zone used when showing timestamps
    display_tz: str = "UTC"

    # Public source code, linked from the home and privacy pages (contact goes
    # through its issues page). Point it at your fork if you run your own copy.
    source_url: str = DEFAULT_SOURCE_URL

    # The provider name people see in the HYDROS app when they make a device
    # key for this server. Only shown on the setup guide. A copy of this server
    # with its own provider key sets PROVIDER_NAME; set to nothing, the guide
    # says "this server's provider" instead.
    provider_name: str = DEFAULT_PROVIDER_NAME

    # An address people can write to about this copy of the server (a support
    # group or mailbox). Shown on the public pages when set; never put one in
    # the repo. Anything that isn't one plain address is ignored.
    contact_email: str = ""

    # The name of the person who runs this copy of the server, shown on the
    # privacy and security pages ("This server is run by ..."). Unset, the
    # pages say "an individual". Anything that isn't one short plain name is
    # ignored. Set it on the service, never in the repo.
    operator_name: str = ""

    # Email to people who ask for access (request received, approved, declined),
    # sent through Gmail. Off unless both are set: MAIL_FROM is the sending Gmail
    # address and MAIL_APP_PASSWORD a Google app password for it (a secret: keep
    # it in Secret Manager). Replies go to CONTACT_EMAIL when that is set.
    mail_from: str = ""
    mail_app_password: str | None = None
    # The name shown beside MAIL_FROM.
    mail_from_name: str = "Hydros MCP"

    # More places a sign-in may end, on top of the built-in list of known
    # assistants in clients.py: the return address (OAuth redirect URI) of an
    # assistant that list doesn't have yet. Each must be a full https address;
    # anything looser stops the server. Whoever controls an address here can
    # receive a person's sign-in, so add only an AI assistant's own documented one.
    extra_redirect_uris: list[str] = field(default_factory=list)

    # Mail domains whose people are approved automatically when they ask for
    # access: a Google-verified address at exactly one of these domains goes
    # straight onto the list, and the admins get an email saying so. From the
    # environment the default is coralvue.com (DEFAULT_AUTO_APPROVE_DOMAINS);
    # AUTO_APPROVE_DOMAINS set to nothing switches it off.
    auto_approve_domains: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv()
        emails = _email_list(_env("ALLOWED_EMAILS", ""))
        owners = _email_list(_env("OWNER_EMAILS", "")) or None
        admins = _email_list(_env("ADMIN_EMAILS", "")) or None
        return cls(
            provider_key=_env("HYDROS_PROVIDER_KEY"),
            device_key=_env("HYDROS_DEVICE_KEY"),
            api_base=_env("HYDROS_API_BASE", "https://api.coralvuehydros.com") or "https://api.coralvuehydros.com",
            transport=(_env("MCP_TRANSPORT", "http") or "http").lower(),
            host=_env("HOST", "0.0.0.0") or "0.0.0.0",
            port=int(_env("PORT", "8080") or "8080"),
            auth_mode=(_env("AUTH_MODE", "google") or "google").lower(),
            write_tools=_flag("WRITE_TOOLS", True),
            approvals=_flag("APPROVALS", True),
            write_limit_per_minute=_count("WRITE_LIMIT_PER_MINUTE", 6),
            write_limit_per_hour=_count("WRITE_LIMIT_PER_HOUR", 30),
            max_device_keys=_count("MAX_DEVICE_KEYS", 20),
            key_idle_days=_count("KEY_IDLE_DAYS", 0),
            base_url=(_env("BASE_URL") or None),
            google_client_id=_env("GOOGLE_CLIENT_ID"),
            google_client_secret=_env("GOOGLE_CLIENT_SECRET"),
            allowed_emails=emails,
            owner_emails=owners,
            admin_emails=admins,
            gcp_project=_env("GOOGLE_CLOUD_PROJECT"),
            server_secret=_env("SERVER_SECRET"),
            server_secret_previous=_env("SERVER_SECRET_PREVIOUS"),
            storage=(_env("OAUTH_STORAGE", "firestore") or "firestore").lower(),
            firestore_database=_env("FIRESTORE_DATABASE"),
            display_tz=_env("DISPLAY_TZ", "UTC") or "UTC",
            source_url=_env("SOURCE_URL", DEFAULT_SOURCE_URL) or DEFAULT_SOURCE_URL,
            # Unset means this project's own listing; set but empty means "don't name one".
            provider_name=os.environ.get("PROVIDER_NAME", DEFAULT_PROVIDER_NAME).strip(),
            contact_email=_env("CONTACT_EMAIL", "") or "",
            operator_name=_env("OPERATOR_NAME", "") or "",
            mail_from=_env("MAIL_FROM", "") or "",
            mail_app_password=_env("MAIL_APP_PASSWORD"),
            mail_from_name=_env("MAIL_FROM_NAME", "Hydros MCP") or "Hydros MCP",
            extra_redirect_uris=split_extra(_env("EXTRA_REDIRECT_URIS")),
            # Unset means the default; set but empty means "approve nobody automatically".
            auto_approve_domains=split_domains(
                os.environ.get("AUTO_APPROVE_DOMAINS", DEFAULT_AUTO_APPROVE_DOMAINS)),
        )

    @property
    def site(self) -> str:
        """The server's public address with no trailing slash, or "" when none is set.

        Every address the server shows or hands out (the app page, the
        connector address, the logo) is built from this, so moving to another
        domain is one change: the BASE_URL setting."""
        return (self.base_url or "").strip().rstrip("/")

    @property
    def previous_secret(self) -> str | None:
        """SERVER_SECRET_PREVIOUS, or None when it is unset or the same as SERVER_SECRET."""
        old = self.server_secret_previous
        return old if old and self.server_secret and old != self.server_secret else None

    @property
    def signed_in(self) -> bool:
        """True for the shared server: people sign in with Google and save their own key."""
        return self.transport == "http" and self.auth_mode == "google"

    @property
    def local_device_key(self) -> str | None:
        """HYDROS_DEVICE_KEY, but only in a local mode. With sign-in on it is never used."""
        return None if self.signed_in else self.device_key

    @property
    def owners(self) -> set[str]:
        """The owner's account(s): the default admins. They get no key of their own."""
        if self.owner_emails is not None:
            return {e.lower() for e in self.owner_emails}
        return {self.allowed_emails[0].lower()} if self.allowed_emails else set()

    @property
    def admins(self) -> set[str]:
        """Accounts that may open the admin page. Set only by environment variables."""
        if self.admin_emails is not None:
            return {e.lower() for e in self.admin_emails}
        return set(self.owners)

    def validate_for_remote(self) -> None:
        """Refuse to start a public server without sign-in configured."""
        missing = [
            name
            for name, value in [
                ("BASE_URL", self.base_url),
                ("GOOGLE_CLIENT_ID", self.google_client_id),
                ("GOOGLE_CLIENT_SECRET", self.google_client_secret),
                ("SERVER_SECRET", self.server_secret),
            ]
            if not value
        ]
        if not self.allowed_emails:
            missing.append("ALLOWED_EMAILS")
        if missing:
            raise SystemExit(
                "Google sign-in is on (AUTH_MODE=google) but these settings are missing: "
                + ", ".join(missing)
            )
        if self.server_secret and len(self.server_secret) < 32:
            raise SystemExit("SERVER_SECRET must be at least 32 characters (use: openssl rand -base64 48)")
        parsed = urlparse(self.base_url or "")
        if parsed.scheme != "https":
            raise SystemExit("BASE_URL must start with https://")
