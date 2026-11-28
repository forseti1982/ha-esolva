"""Login + data request against a local fake portal (no network, no secrets)."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import importlib.util
import sys
import types
import urllib.parse
from pathlib import Path

import pytest
from aiohttp import ClientSession, web

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "esolva"


def _load():
    pkg = types.ModuleType("esolva_t")
    pkg.__path__ = [str(PKG)]
    sys.modules["esolva_t"] = pkg
    for name in ("const", "api"):
        spec = importlib.util.spec_from_file_location(f"esolva_t.{name}", PKG / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"esolva_t.{name}"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["esolva_t.api"]


api = _load()
REDIRECT = "https://portal.example/?kcCallback=1"


class FakePortal:
    """Keycloak-like login form + token endpoint + data endpoint."""

    def __init__(self, *, good_password="pw", data_status=200, wrapped=False):
        self.wrapped = wrapped
        self.good_password = good_password
        self.data_status = data_status
        self.challenge = None
        self.state = None
        self.seen = {}

    async def auth(self, req):
        q = req.query
        assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
        assert q["redirect_uri"] == REDIRECT and q["client_id"] == "ebp-pkce"
        self.challenge, self.state = q["code_challenge"], q["state"]
        base = f"http://{req.host}"
        return web.Response(
            text=f'<form id="kc-form-login" action="{base}/login?x=1&amp;y=2" method="post"></form>',
            content_type="text/html",
        )

    async def login(self, req):
        form = await req.post()
        if form["password"] != self.good_password:
            return web.Response(text="bad", status=200)  # Keycloak re-renders the form
        loc = REDIRECT + "&" + urllib.parse.urlencode({"state": self.state, "code": "CODE123"})
        return web.Response(status=302, headers={"Location": loc})

    async def token(self, req):
        form = await req.post()
        assert form["grant_type"] == "authorization_code" and form["code"] == "CODE123"
        digest = base64.urlsafe_b64encode(
            hashlib.sha256(form["code_verifier"].encode()).digest()
        ).rstrip(b"=").decode()
        if digest != self.challenge:
            return web.json_response({"error": "invalid_grant"}, status=400)
        return web.json_response({"access_token": "TOK", "expires_in": 300})

    async def data(self, req):
        self.seen = dict(req.query)
        if req.headers.get("Authorization") != "Bearer TOK":
            return web.json_response({"code": "token_not_valid"}, status=401)
        if self.data_status != 200:
            return web.json_response({"detail": "role missing"}, status=self.data_status)
        if self.wrapped:
            return web.json_response({"timeseries": [{"direction": "in", "data": []}], "hasComparisonDataPreviousYear": False})
        return web.json_response([])


def _run(portal, *, password="pw", role=None):
    async def go():
        app = web.Application()
        app.router.add_get("/auth/realms/r/protocol/openid-connect/auth", portal.auth)
        app.router.add_post("/login", portal.login)
        app.router.add_post("/auth/realms/r/protocol/openid-connect/token", portal.token)
        app.router.add_get("/ebpapi/ebp/meterdatavalues/{mp}", portal.data)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            async with ClientSession() as s:
                c = api.CHLastgangApi(
                    s, host="portal.example", issuer=f"http://127.0.0.1:{port}/auth/realms/r",
                    client_id="ebp-pkce", metering_point="MP", subject_id="1",
                    username="u", password=password, role=role,
                )
                type(c)._api_base = property(lambda self: f"http://127.0.0.1:{port}/ebpapi/ebp")
                now = dt.datetime.now()
                await c.async_login()
                return await c.async_get_meterdata(now, now)
        finally:
            await runner.cleanup()

    return asyncio.run(go())


def test_code_pkce_login_and_data_request_with_role():
    p = FakePortal()
    assert _run(p, role="ROLE_X") == []
    assert p.seen["role"] == "ROLE_X" and p.seen["compareActive"] == "false"


def test_no_role_param_when_unset():
    p = FakePortal()
    _run(p)
    assert "role" not in p.seen


def test_wrong_password_is_auth_error():
    with pytest.raises(api.AuthError):
        _run(FakePortal(), password="wrong")


def test_data_400_is_api_error_with_portal_answer():
    with pytest.raises(api.ApiError) as exc:
        _run(FakePortal(data_status=400))
    assert "400" in str(exc.value) and "role missing" in str(exc.value)


def test_wrapped_timeseries_object_is_unwrapped():
    assert _run(FakePortal(wrapped=True)) == [{"direction": "in", "data": []}]
