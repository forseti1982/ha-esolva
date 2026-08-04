<p align="center">
  <img src="brands/logo.png" alt="eSolva for Home Assistant" width="360">
</p>

<h1 align="center">eSolva — Swiss smart‑meter load curve for Home Assistant</h1>

Bring **your own** Swiss smart‑meter data (15‑minute load curve / *Lastgang*, in kW, and
daily kWh) from your electricity utility's **web customer portal** into Home Assistant —
as sensors and as long‑term statistics you can feed into the Energy Dashboard.

It targets customer portals built on the **eSolva / Optimatik “ebp” (Energie‑Business‑Portal)**
platform, which is used by ~70 Swiss utilities (e.g. SAK, EWL, EW Lindau, Thurplus, IBC Chur,
LKW and many more). You log in with **your own** portal account; the integration reads **only
your own** metering data.

> ⚖️ **This project is not affiliated with, authorized, sponsored or endorsed by eSolva AG,
> Optimatik AG, or any electricity utility.** All product and company names are the property
> of their respective owners and are used here **only nominatively**, to describe compatibility.
> See **[Legal](#legal--your-responsibility)** below and [DISCLAIMER.md](DISCLAIMER.md).

---

## What it does

- **15‑minute load curve** (`Wirkleistung Bezug` / import, and `Abgabe` / export if you have PV).
- **Daily kWh** total (energy = kW × 0.25 h per interval).
- Handles the portal's **T+1 upload delay**: trailing not‑yet‑reported `0.0` values are trimmed,
  so Home Assistant never shows a fake “0 W”.
- Imports history into **long‑term statistics** so real grid consumption shows up in the
  **Energy Dashboard** (many portals expose no live meter otherwise).
- One poll per day is enough — **the data only updates ~once per day** (see *Rate limiting*).

> ℹ️ **Not real‑time.** The portal delivers **day‑delayed (T+1)** 15‑minute data. If you want
> live (seconds) power, use the meter's **local customer interface** instead (e.g. a Tibber
> Pulse IR / whatwatt Go on the meter's optical/wired interface) — a different, local approach.

---

## How it works

1. **Login = Keycloak (OpenID Connect).** The portals authenticate against an eSolva‑hosted
   Keycloak realm (e.g. `https://portalauth.esolva.ch/auth/realms/<Realm>`), public client `ebp`.
   The integration obtains a bearer token the same way your browser does — with **your**
   credentials — and refreshes it automatically.
2. **Data = REST/JSON** under `https://<your‑portal‑host>/ebpapi/ebp/meterdatavalues/<meteringpoint>`
   with `subject_id`, `date_from`, `date_to`, `aggregation` query parameters.
3. The integration parses the series, converts kW → kWh, trims the T+1 gap, and exposes
   sensors + imports statistics.

No portal JavaScript, assets, or proprietary material are included in this repository — it is
100 % original, clean‑room code written against the observable HTTP interface for the sole
purpose of accessing your own data (interoperability).

---

## Installation

**HACS (recommended):** HACS → Integrations → ⋮ → *Custom repositories* → add this repo
(category *Integration*) → install **eSolva** → restart Home Assistant.

**Manual:** copy `custom_components/esolva/` into your HA `config/custom_components/` → restart.

Then: *Settings → Devices & Services → Add Integration → “eSolva”*.

---

## Configuration (each user enters their own household's data)

The integration is **multi‑tenant**: every user/household enters their **own** portal login and
their **own** metering identifiers. Nothing is hard‑coded to one utility or account.

You will be asked for:

| Field | What it is | Where to find it |
|---|---|---|
| **Portal host** | your portal, e.g. `kundenportal.ewlindau.ch` | your browser address bar |
| **Keycloak issuer** | e.g. `https://portalauth.esolva.ch/auth/realms/<Realm>` | see *Finding your values* |
| **Client ID** | usually `ebp` | default provided |
| **Metering point** | your `CH…` metering point ID | portal → *Lastgang* header |
| **Subject ID** | numeric account id (`subject_id`) | see *Finding your values* |
| **Authentication** | see [Authentication](#authentication) | — |

### Finding your values (2 minutes, once)

Log into your portal, open the consumption/*Lastgang* page, open your browser's **DevTools →
Network** tab, and look at the request to `…/ebpapi/ebp/meterdatavalues/…`. Its URL contains
your **metering point** and **`subject_id`**; the `Authorization` bearer token's issuer
(`iss`) is your **Keycloak issuer**. *(Do not paste tokens anywhere except your own HA config.)*

### Authentication

Two supported methods — pick whatever matches how you log into the portal:

- **Username + password** — if your portal uses a local password. The integration performs a
  standard OAuth2 *password grant* (`scope=openid offline_access`) and stores only the resulting
  **refresh token**.
- **Refresh token (one‑time)** — required if you sign in via **Google / another IdP / 2FA**
  (no local password). Obtain the `refresh_token` once from the token response in DevTools and
  paste it into the config. The integration refreshes access tokens from then on.

Credentials are stored by Home Assistant in its config entry (local). **They are never written
to logs and never leave your Home Assistant.**

---

## Security

- **Secret‑free repository.** No tokens, passwords, metering points, subject IDs or e‑mail
  addresses are contained in this code — you supply your own at runtime.
- Tokens/passwords live **only** in your local HA config; they are redacted from diagnostics
  and never logged.
- The integration talks **only** to your utility's portal and its Keycloak — nowhere else.

---

## Rate limiting / being a good citizen

The load‑curve data changes **at most once per day** (T+1). This integration therefore polls
**once per day** by default. Please do **not** lower this — hammering the portal is pointless
(no fresher data) and disrespectful to the operator.

---

## Legal — your responsibility

This is an **interoperability tool for accessing your own metering data**, to which you have a
right. Nonetheless, please understand and accept the following before using it:

1. **Own data, own account, no circumvention.** It logs in with *your* credentials to *your*
   account and reads *your* meter data using the portal's normal interface. It does **not**
   bypass, break or exploit any security mechanism, and it does not access anyone else's data.
2. **Terms of Service.** Automated/programmatic access **may** be restricted by your utility's
   or the portal operator's **terms of use**. Whether you may use this tool is a **contractual
   matter between you and your utility** — **you are responsible** for checking your ToS. If in
   doubt, ask your utility.
3. **No warranty, no liability.** Provided **“AS IS”** under the MIT license. Data may be
   delayed, incomplete or inaccurate. **Do not** rely on it for billing, legal, tax or financial
   decisions. The authors accept **no liability** for any consequence of use, including account,
   contractual or data issues.
4. **Trademarks.** “eSolva”, “Optimatik”, “ebp” and utility names are trademarks of their
   owners, used here only to state factual compatibility (nominative fair use). No affiliation
   or endorsement is implied.
5. **No redistribution of third‑party material.** This repository contains no portal code,
   assets, branding or proprietary data.

Use of this software constitutes acceptance of the above and of [DISCLAIMER.md](DISCLAIMER.md).

---

## Status

Early / community. The Keycloak + REST flow is implemented against the observable interface;
verify against your own account. Contributions for other eSolva/ebp tenants welcome
(only the issuer/realm/host differ).

## License

[MIT](LICENSE) © 2026 forseti1982
