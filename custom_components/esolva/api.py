"""API client for eSolva / Optimatik 'ebp' customer portals.

Keycloak (OIDC) auth + REST meter-data fetch. No secrets or personal
identifiers are hard-coded here. Pure parsing lives in parse.py.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any

import aiohttp

from .const import API_PATH, DEFAULT_AGGREGATION, OIDC_SCOPE

_LOGGER = logging.getLogger(__name__)


class AuthError(Exception):
    """Raised when authentication fails."""


class ApiError(Exception):
    """Raised when a data request fails."""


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
        refresh_token: str | None = None,
    ) -> None:
        self._session = session
        self._host = host.strip().rstrip("/").replace("https://", "").replace("http://", "")
        self._issuer = issuer.strip().rstrip("/")
        self._client_id = client_id
        self._metering_point = metering_point
        self._subject_id = str(subject_id)
        self._username = username
        self._password = password
        self._refresh_token = refresh_token
        self._access_token: str | None = None
        self._access_expiry: float = 0.0

    @property
    def refresh_token(self) -> str | None:
        """Current refresh token (may rotate) — persist it in the config entry."""
        return self._refresh_token

    @property
    def _token_url(self) -> str:
        return f"{self._issuer}/protocol/openid-connect/token"

    @property
    def _api_base(self) -> str:
        return f"https://{self._host}/{API_PATH}"

    # -- auth ----------------------------------------------------------------
    async def _request_token(self, data: dict[str, str]) -> dict[str, Any]:
        data = {"client_id": self._client_id, **data}
        try:
            async with self._session.post(
                self._token_url,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            ) as resp:
                payload = await resp.json(content_type=None)
                if resp.status != 200:
                    raise AuthError(
                        f"token endpoint {resp.status}: "
                        f"{payload.get('error_description', payload.get('error', ''))}"
                    )
                return payload
        except aiohttp.ClientError as err:
            raise AuthError(f"token request failed: {err}") from err

    async def async_login(self) -> None:
        """Obtain an access token; prefer refresh_token, fall back to password grant.

        Stores the (possibly rotated) refresh token so the caller can persist it.
        """
        if self._refresh_token:
            payload = await self._request_token(
                {"grant_type": "refresh_token", "refresh_token": self._refresh_token}
            )
        elif self._username and self._password:
            payload = await self._request_token(
                {
                    "grant_type": "password",
                    "scope": OIDC_SCOPE,
                    "username": self._username,
                    "password": self._password,
                }
            )
        else:
            raise AuthError("no credentials configured (need refresh_token or username/password)")

        self._access_token = payload["access_token"]
        self._access_expiry = time.monotonic() + int(payload.get("expires_in", 300)) - 30
        if payload.get("refresh_token"):
            self._refresh_token = payload["refresh_token"]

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
        }

        async def _do() -> list[dict[str, Any]]:
            token = await self._ensure_token()
            async with self._session.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            ) as resp:
                if resp.status == 401:
                    self._access_token = None  # force re-login on retry
                    raise _Unauthorized
                resp.raise_for_status()
                return await resp.json(content_type=None)

        try:
            try:
                return await _do()
            except _Unauthorized:
                return await _do()
        except aiohttp.ClientError as err:
            raise ApiError(f"meterdata request failed: {err}") from err


class _Unauthorized(Exception):
    """Internal: 401 -> retry once after re-login."""
