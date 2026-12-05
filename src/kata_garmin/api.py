"""The Garmin Connect Personal API, with the standard library.

The whole protocol is two calls: the personal API key is exchanged for a
bearer token (a JWT), which then authorizes read-only GETs. The token is
cached beside the store (0600) until an hour before it expires, the same rule
as Garmin's own client. Neither the key nor the token is ever printed.
"""

import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__

TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
REFRESH_WINDOW_SECONDS = 3600
TIMEOUT_SECONDS = 30
RETRIES = 3


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}" if status else message)
        self.status = status


def _expiry(jwt: str) -> float:
    try:
        payload = jwt.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except Exception:
        return time.time() + 3600


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def checked_base(url: str) -> str:
    """The key goes to this address, so it must be Garmin's over HTTPS; a local address is for tests."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    garmin = host == "garmin.com" or host.endswith((".garmin.com", ".garmin.cn"))
    if (parts.scheme == "https" and garmin) or (parts.scheme in ("http", "https") and host in LOCAL_HOSTS):
        return url.rstrip("/")
    raise ValueError(f"api_base {url!r} is not a Garmin address over HTTPS; the API key is sent there, so "
                     "kata-garmin refuses it (a local address is allowed, for tests)")


class Client:
    def __init__(self, base_url: str, key: str, token_cache: Path, on_call=None):
        self.base_url = checked_base(base_url)
        self._key = key
        self._cache = token_cache
        self._token = None
        self._on_call = on_call or (lambda: None)

    # --- token ---------------------------------------------------------------

    def _cached(self):
        try:
            data = json.loads(self._cache.read_text())
        except (OSError, ValueError):
            return None
        if data.get("key") != _fingerprint(self._key):
            return None
        if data.get("expires_at", 0) - time.time() <= REFRESH_WINDOW_SECONDS:
            return None
        return data.get("access_token")

    def token(self, force: bool = False) -> str:
        if self._token and not force:
            return self._token
        if not force:
            cached = self._cached()
            if cached:
                self._token = cached
                return cached
        request = urllib.request.Request(
            self.base_url + TOKEN_PATH, data=b"", method="POST",
            headers={"Accept": "*/*", "Authorization": f"ApiKey {self._key}",
                     "User-Agent": f"kata-garmin/{__version__}"})
        body = self._send(request).decode().strip()
        if body.count(".") != 2:
            raise ApiError(0, "the token service did not return a token")
        self._token = body
        self._cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self._cache, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)  # the mode above applies only to a new file
        except OSError:
            pass  # a file system without permissions
        with os.fdopen(fd, "w") as f:
            json.dump({"key": _fingerprint(self._key), "access_token": body,
                       "expires_at": _expiry(body)}, f)
        return body

    # --- requests ------------------------------------------------------------

    def get(self, path: str, params: dict | None = None):
        query = "?" + urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None}) \
            if params else ""
        for attempt in (1, 2):
            request = urllib.request.Request(
                self.base_url + path + query,
                headers={"Accept": "application/json", "Authorization": f"Bearer {self.token(attempt > 1)}",
                         "User-Agent": f"kata-garmin/{__version__}"})
            try:
                body = self._send(request)
            except ApiError as e:
                if e.status == 401 and attempt == 1:
                    continue  # a token can stop working early: get a new one, once
                raise
            return json.loads(body) if body.strip() else None

    def download(self, path: str) -> bytes:
        request = urllib.request.Request(
            self.base_url + path,
            headers={"Accept": "*/*", "Authorization": f"Bearer {self.token()}",
                     "User-Agent": f"kata-garmin/{__version__}"})
        return self._send(request)

    def _send(self, request: urllib.request.Request) -> bytes:
        delay = 2.0
        for attempt in range(1, RETRIES + 1):
            self._on_call()
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                    return response.read()
            except urllib.error.HTTPError as e:
                with e:
                    message = e.read()[:300].decode(errors="replace").strip() or e.reason
                if e.code in (429, 500, 502, 503, 504) and attempt < RETRIES:
                    wait = e.headers.get("Retry-After")
                    time.sleep(min(float(wait), 60) if wait and wait.isdigit() else delay)
                    delay *= 2
                    continue
                raise ApiError(e.code, message) from None
            except urllib.error.URLError as e:
                if attempt < RETRIES:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise ApiError(0, f"cannot reach {self.base_url}: {e.reason}") from None
        raise ApiError(0, "unreachable")
