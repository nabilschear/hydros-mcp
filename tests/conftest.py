"""Keeps the test run short by working out each encryption key once.

Every server a test builds turns its secret into four keys, and each one is a
slow key derivation by design. Nearly all of a test run's time went there: the
same few secrets, derived again for every test. The deploy build runs these
tests on a small machine with a 15-minute limit (`cloudbuild.yaml`), and the
run had grown past it.

The helpers below are remembered by their arguments, so a test still gets
exactly the key the library would have made for that secret and salt, and a
different secret still gets a different key. Nothing outside the tests is
changed: the server itself derives its keys once, at startup.
"""

import functools
import importlib

# (module, name) of each place a library looks its key helper up.
_SLOW_HELPERS = (
    ("key_value.aio.wrappers.encryption.fernet", "_generate_encryption_key"),
    ("fastmcp.server.auth.jwt_issuer", "derive_jwt_key"),
    ("fastmcp.server.auth.oauth_proxy.proxy", "derive_jwt_key"),
)


def _remember(helper):
    known: dict = {}

    @functools.wraps(helper)
    def remembered(*args, **kwargs):
        asked = (args, tuple(sorted(kwargs.items())))
        if asked not in known:
            known[asked] = helper(*args, **kwargs)
        return known[asked]

    return remembered


def _remember_slow_helpers() -> None:
    wrapped: dict = {}
    for module_name, name in _SLOW_HELPERS:
        try:
            module = importlib.import_module(module_name)
            helper = getattr(module, name)
        except (ImportError, AttributeError):
            continue  # the library moved it: the tests still pass, only slower
        if helper not in wrapped:
            wrapped[helper] = _remember(helper)
        setattr(module, name, wrapped[helper])


_remember_slow_helpers()
