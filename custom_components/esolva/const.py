"""Constants for the eSolva integration.

Contains NO secrets and NO personal identifiers — every account-specific value
(host, issuer, metering point, subject id, credentials) is supplied by the user
via the config flow.
"""
from __future__ import annotations

from datetime import timedelta

DOMAIN = "esolva"

# --- Config keys -------------------------------------------------------------
CONF_HOST = "host"                 # e.g. "kundenportal.ewlindau.ch"
CONF_ISSUER = "issuer"             # e.g. "https://portalauth.esolva.ch/auth/realms/EWLPortal"
CONF_CLIENT_ID = "client_id"       # "ebp" (legacy, implicit flow) or "ebp-pkce" (new portal, code+PKCE)
CONF_METERING_POINT = "metering_point"  # "CH..."
CONF_SUBJECT_ID = "subject_id"     # numeric account id
CONF_ROLE = "role"                 # optional 'role' query value the new portal sends (the object's "Rolle")
CONF_AUTH_METHOD = "auth_method"   # "password" | "refresh_token"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"         # noqa: S105 - config key name, not a secret value
CONF_REFRESH_TOKEN = "refresh_token"

AUTH_PASSWORD = "password"
AUTH_REFRESH_TOKEN = "refresh_token"

# --- Defaults ----------------------------------------------------------------
DEFAULT_CLIENT_ID = "ebp"
DEFAULT_AGGREGATION = 1            # 1 = 15-minute resolution
OIDC_SCOPE = "openid offline_access"

# GUARDRAIL: the load curve only updates ~once per day (T+1), so poll rarely
# (twice a day) — good-citizen behaviour, no rate-limit / lockout risk.
# = 2 logins + 2 data requests per day, nothing more.
UPDATE_INTERVAL = timedelta(hours=12)
HISTORY_DAYS = 7                   # rolling window fetched each poll (one request regardless of size)

# --- Meter data ---------------------------------------------------------------
INTERVAL_HOURS = 0.25             # 15-minute intervals
DIRECTION_IMPORT = "in"           # Bezug
DIRECTION_EXPORT = "out"          # Abgabe (PV feed-in)

# API path template (relative to https://<host>/ebpapi/ebp)
API_PATH = "ebpapi/ebp"
