"""API client for eSolva / Optimatik 'ebp' customer portals.

The portal SPA uses the OAuth2 *implicit* flow (response_type="id_token token")
behind Keycloak — there is no refresh token, and the direct password grant is
disabled. So we authenticate the way the browser does: fetch the Keycloak login
page, POST username+password to its form action, and read the access token from
the redirect fragment. Tokens are short-lived; we simply re-login per poll
(the data is only T+1 anyway).

No secrets or personal identifiers are hard-coded here.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import logging
import re
import secrets
import time
import urllib.parse
from typing import Any

import aiohttp

from .const import API_PATH, DEFAULT_AGGREGATION

_LOGGER = logging.getLogger(__name__)

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
# GUARDRAIL: hard timeout so a stuck request can never hang HA or pile up.
_TIMEOUT = aiohttp.ClientTimeout(total=45)
_FORM_ACTION_RE = re.compile(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', re.I)
_FORM_ACTION_FALLBACK_RE = re.compile(r'<form[^>]*action="([^"]+)"[^>]*method="post"', re.I)


class AuthError(Exception):
    """Raised when authentication fails."""


class ApiError(Exception):
    """Raised when a data request fails."""


class _Unauthorized(Exception):
    """Internal: 401 -> retry once after re-login. Carries a short diagnosis."""


_SECRET_RE = re.compile(r"(?i)(bearer\s+|access_token=|id_token=)[A-Za-z0-9._~+/=-]+")


async def _diagnose(resp: aiohttp.ClientResponse) -> str:
    """Short, secret-free description of a rejected response (for the log)."""
    try:
        body = (await resp.text())[:200]
    except Exception:  # noqa: BLE001 - diagnosis must never raise
        body = ""
    parts = [
        f"www-authenticate={resp.headers.get('WWW-Authenticate', '-')!r}",
        f"content-type={resp.headers.get('Content-Type', '-')!r}",
        f"body={body!r}",
    ]
    return _SECRET_RE.sub(r"\1<redacted>", ", ".join(parts))


class CHLastgangApi:
    """Talks to one household's portal account."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        host: str,
        issuer: str,
        client_id: str,
        metering_point: str,
        subject_id: str,
        username: str | None = None,
        password: str | None = None,
        refresh_token: str | None = None,  # unused (login-form flows) — kept for config compat
        role: str | None = None,
    ) -> None:
        self._session = session
        self._host = host.strip().rstrip("/").replace("https://", "").replace("http://", "")
        self._issuer = issuer.strip().rstrip("/")
        self._client_id = client_id
        self._metering_point = metering_point
        self._subject_id = str(subject_id)
        self._username = username
        self._password = password
        self._role = (role or "").strip() or None
        self._access_token: str | None = None
        self._access_expiry: float = 0.0

    @property
    def refresh_token(self) -> str | None:
        """Implicit flow has no refresh token."""
        return None

    @property
    def _api_base(self) -> str:
        return f"https://{self._host}/{API_PATH}"

    @property
    def _redirect_uri(self) -> str:
        return f"https://{self._host}/silent-refresh.html"

    @property
    def _code_redirect_uri(self) -> str:
        # same redirect the portal SPA itself registers for the code flow
        return f"https://{self._host}/?kcCallback=1"

    @property
    def _uses_code_flow(self) -> bool:
        """Portals migrated to the new SPA use a PKCE client (e.g. 'ebp-pkce')
        with the authorization-code flow; older ones use the implicit flow."""
        return "pkce" in self._client_id.lower()

    # -- auth (login-form: implicit OR code+PKCE) ----------------------------
    async def _browser_login(self, auth_url: str) -> str:
        """Replicate the browser login: GET the Keycloak login page, POST the
        credentials to its form action, return the redirect ``Location``.
        Uses an isolated cookie jar. Network errors are TRANSIENT (ApiError),
        a rejected form is a credential problem (AuthError)."""
        jar = aiohttp.CookieJar(unsafe=True)
        try:
            async with aiohttp.ClientSession(
                cookie_jar=jar, headers={"User-Agent": _UA}, timeout=_TIMEOUT
            ) as s:
                async with s.get(auth_url, headers={"Accept": "text/html"}) as r:
                    if r.status != 200:
                        raise AuthError(f"login page HTTP {r.status}")
                    html = await r.text()
                m = _FORM_ACTION_RE.search(html) or _FORM_ACTION_FALLBACK_RE.search(html)
                if not m:
                    raise AuthError("login form not found (portal changed or blocked)")
                action = m.group(1).replace("&amp;", "&")

                async with s.post(
                    action,
                    data={
                        "username": self._username,
                        "password": self._password,
                        "credentialId": "",
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    allow_redirects=False,
                ) as r2:
                    if r2.status not in (302, 303):
                        raise AuthError("login rejected (wrong credentials or extra login step)")
                    return r2.headers.get("Location", "")
        except (aiohttp.ClientError, TimeoutError) as err:
            # network/timeout during login is TRANSIENT -> retry later, NOT a
            # credential failure (never trip reauth / brute-force lockout on a blip)
            raise ApiError(f"login request failed (transient): {err}") from err

    async def async_login(self) -> None:
        """Log in the way the portal's own web app does (see class docstring)."""
        if not (self._username and self._password):
            raise AuthError("username and password required")
        if self._uses_code_flow:
            await self._login_code_pkce()
        else:
            await self._login_implicit()

    async def _login_implicit(self) -> None:
        """Legacy portals: response_type='id_token token', token in the fragment."""
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        auth_url = f"{self._issuer}/protocol/openid-connect/auth?" + urllib.parse.urlencode(
            {
                "response_type": "id_token token",
                "client_id": self._client_id,
                "state": state,
                "redirect_uri": self._redirect_uri,
                "scope": "openid profile email",
                "nonce": nonce,
            }
        )
        location = await self._browser_login(auth_url)
        parsed = urllib.parse.urlparse(location)
        params = urllib.parse.parse_qs(parsed.fragment or parsed.query)
        token = params.get("access_token", [None])[0]
        if not token:
            err = params.get("error", ["no access_token in redirect"])[0]
            raise AuthError(str(err))
        self._access_token = token
        self._access_expiry = time.monotonic() + int(params.get("expires_in", ["300"])[0]) - 30

    async def _login_code_pkce(self) -> None:
        """New portals: authorization-code flow with PKCE (S256) via the same
        login form, then exchange the code at the token endpoint."""
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        state = secrets.token_urlsafe(24)
        auth_url = f"{self._issuer}/protocol/openid-connect/auth?" + urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "state": state,
                "redirect_uri": self._code_redirect_uri,
                "scope": "openid profile email",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "nonce": secrets.token_urlsafe(24),
            }
        )
        location = await self._browser_login(auth_url)
        parsed = urllib.parse.urlparse(location)
        params = urllib.parse.parse_qs(parsed.query or parsed.fragment)
        if "error" in params:
            raise AuthError(str(params["error"][0]))
        code = params.get("code", [None])[0]
        if not code:
            raise AuthError("no authorization code in redirect")
        if params.get("state", [state])[0] != state:
            raise AuthError("state mismatch in login redirect")

        try:
            async with self._session.post(
                f"{self._issuer}/protocol/openid-connect/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": self._client_id,
                    "code": code,
                    "redirect_uri": self._code_redirect_uri,
                    "code_verifier": verifier,
                },
                headers={"Accept": "application/json"},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status >= 500:
                    raise ApiError(f"token endpoint HTTP {resp.status}")
                body = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise AuthError(
                        f"token endpoint HTTP {resp.status}: {body.get('error', 'error')}"
                    )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ApiError(f"token request failed (transient): {err}") from err
        token = body.get("access_token")
        if not token:
            raise AuthError("no access_token in token response")
        self._access_token = token
        self._access_expiry = time.monotonic() + int(body.get("expires_in", 300)) - 30

    async def _ensure_token(self) -> str:
        if not self._access_token or time.monotonic() >= self._access_expiry:
            await self.async_login()
        assert self._access_token is not None
        return self._access_token

    # -- data ----------------------------------------------------------------
    async def async_get_meterdata(
        self,
        date_from: dt.datetime,
        date_to: dt.datetime,
        aggregation: int = DEFAULT_AGGREGATION,
    ) -> list[dict[str, Any]]:
        """GET /meterdatavalues/{mp}?subject_id&date_from&date_to&aggregation."""
        url = f"{self._api_base}/meterdatavalues/{self._metering_point}"
        params = {
            "subject_id": self._subject_id,
            "date_from": date_from.strftime("%Y-%m-%dT%H:%M:%S"),
            "date_to": date_to.strftime("%Y-%m-%dT%H:%M:%S"),
            "aggregation": str(aggregation),
            "compareActive": "false",
        }
        if self._role:
            params["role"] = self._role

        async def _do() -> list[dict[str, Any]]:
            token = await self._ensure_token()
            async with self._session.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status == 401:
                    self._access_token = None
                    raise _Unauthorized(await _diagnose(resp))
                if resp.status >= 400:
                    raise ApiError(
                        f"meterdata HTTP {resp.status}: {await _diagnose(resp)}"
                    )
                data = await resp.json(content_type=None)
                # New portals wrap the series: {"timeseries": [...], ...}
                if isinstance(data, dict):
                    data = data.get("timeseries") or []
                # GUARDRAIL: a 200 OK with a null/empty/non-list body (seen on
                # some date ranges, e.g. large backfill chunks) must never
                # reach parse_series() as anything but a list - otherwise
                # "for s in raw" crashes with an uncaught TypeError that takes
                # down the whole async_import_history() backfill, including
                # chunks that already succeeded.
                if not isinstance(data, list):
                    data = []
                return data

        try:
            try:
                return await _do()
            except _Unauthorized:
                return await _do()
        except _Unauthorized as err:
            # Login worked (else AuthError) but the data API rejects a FRESH token:
            # a portal-side problem, not a credential problem. Report it as a
            # normal transient API error with the portal's own answer, instead of
            # an unhandled exception that spams "Unexpected error" in the log.
            raise ApiError(f"data API rejected a fresh token (HTTP 401): {err}") from err
        except aiohttp.ClientError as err:
            raise ApiError(f"meterdata request failed: {err}") from err
