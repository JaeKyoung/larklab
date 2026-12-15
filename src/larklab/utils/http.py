"""One place to build the HTTP client every metadata source shares."""

import os

import httpx

_APP_NAME = "larklab/1.0"
_PROJECT_URL = "https://github.com/JaeKyoung/larklab"
_TIMEOUT_SECONDS = 15


def build_http_client(timeout: float = _TIMEOUT_SECONDS) -> httpx.Client:
    """Create a client that follows redirects and reuses connections.

    Callers own the client: use it as a context manager and pass it to the
    source functions so a batch of lookups shares one connection pool.
    """
    return httpx.Client(
        follow_redirects=True,
        timeout=timeout,
        headers={"User-Agent": _user_agent()},
    )


def _user_agent() -> str:
    """Identify the client cleanly; include `mailto:` when CONTACT_EMAIL is set
    (puts CrossRef requests in the polite pool)."""
    email = os.getenv("CONTACT_EMAIL", "").strip()
    if email:
        return f"{_APP_NAME} ({_PROJECT_URL}; mailto:{email})"
    return f"{_APP_NAME} ({_PROJECT_URL})"
