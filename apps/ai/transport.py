"""Where the adapters connect and how. Tests replace `BASE_URLS` to reach a local server."""

import httpx2

BASE_URLS = {
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/",
}
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 600.0
# A retried request can be billed twice while we account for one; the router handles failover.
MAX_RETRIES = 0


def timeout() -> httpx2.Timeout:
    return httpx2.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)


def http_client() -> httpx2.Client:
    """No redirects, so a key cannot travel to another host; no proxy or netrc from the
    environment."""
    return httpx2.Client(follow_redirects=False, trust_env=False, timeout=timeout())


def never_sent(error: BaseException) -> bool:
    """Whether the request certainly did not reach the provider."""
    cause = error.__cause__
    while cause is not None:
        if isinstance(cause, httpx2.ConnectError | httpx2.ConnectTimeout):
            return True
        cause = cause.__cause__
    return False
