"""
Shared HTTP client for the public APIs gfr-curator queries (Europe PMC, NCBI, Crossref,
EBI OLS, LegumeMine, LIS GraphQL).

- Identifies itself with a real User-Agent instead of impersonating a browser.
- Retries transient failures (HTTP 429/5xx, refused or dropped connections) with exponential
  backoff, honouring Retry-After. Timeouts are not retried.
- Spaces out requests to hosts with published rate limits (NCBI E-utilities: 3 requests/s
  without an API key, 10 with one).
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

from gfr_curator import __version__

CONTACT_EMAIL = "lis@ncgr.org"
USER_AGENT = f"gfr-curator/{__version__} (+https://github.com/legumeinfo/gfr-curator; mailto:{CONTACT_EMAIL})"

DEFAULT_TIMEOUT = 10
DEFAULT_RETRIES = 2
BACKOFF_BASE = 1.0  # seconds; doubles each retry
BACKOFF_MAX = 10.0
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

NCBI_EUTILS_HOST = "eutils.ncbi.nlm.nih.gov"

_throttle_lock = threading.Lock()
_last_request_at: Dict[str, float] = {}


def _min_interval(host: str) -> float:
    if host == NCBI_EUTILS_HOST:
        return 0.11 if os.environ.get("NCBI_API_KEY") else 0.34
    return 0.0


def _throttle(host: str):
    interval = _min_interval(host)
    if interval <= 0:
        return
    with _throttle_lock:
        wait = _last_request_at.get(host, 0.0) + interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request_at[host] = time.monotonic()


def _retry_after_seconds(err: urllib.error.HTTPError) -> Optional[float]:
    value = err.headers.get("Retry-After") if err.headers else None
    try:
        return min(float(value), BACKOFF_MAX * 3) if value else None
    except ValueError:
        return None


def _is_timeout(err: Exception) -> bool:
    return isinstance(err, TimeoutError) or isinstance(getattr(err, "reason", None), TimeoutError)


def _backoff(attempt: int) -> float:
    return min(BACKOFF_BASE * (2 ** attempt), BACKOFF_MAX)


def request(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    data: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
) -> bytes:
    """
    Performs a GET (or a POST when data is given) and returns the response body.
    Raises urllib.error.HTTPError / URLError / TimeoutError once retries are exhausted.
    """
    if params:
        url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(params)}"
    all_headers = {"User-Agent": USER_AGENT}
    all_headers.update(headers or {})
    host = urllib.parse.urlparse(url).hostname or ""

    for attempt in range(retries + 1):
        _throttle(host)
        req = urllib.request.Request(url, data=data, headers=all_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code not in RETRYABLE_STATUS or attempt >= retries:
                raise
            time.sleep(_retry_after_seconds(e) or _backoff(attempt))
        except (urllib.error.URLError, ConnectionError) as e:
            # Timeouts are not retried: the caller has already waited the full timeout once
            if _is_timeout(e) or attempt >= retries:
                raise
            time.sleep(_backoff(attempt))
    raise AssertionError("unreachable")


def get_json(url: str, **kwargs) -> Any:
    return json.loads(request(url, **kwargs).decode("utf-8"))


def post_json(url: str, payload: Any, **kwargs) -> Any:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    headers.update(kwargs.pop("headers", None) or {})
    body = request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, **kwargs)
    return json.loads(body.decode("utf-8"))


def ncbi_params(**params) -> Dict[str, Any]:
    """
    Adds the identification NCBI asks E-utilities clients to send (tool, email) and the
    optional NCBI_API_KEY, which raises the rate limit from 3 to 10 requests/s.
    """
    params = {k: v for k, v in params.items() if v is not None}
    params.setdefault("tool", "gfr-curator")
    params.setdefault("email", CONTACT_EMAIL)
    api_key = os.environ.get("NCBI_API_KEY")
    if api_key:
        params.setdefault("api_key", api_key)
    return params
