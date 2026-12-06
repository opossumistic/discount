#!/usr/bin/env python3
"""Manual Lidl Plus OAuth login (no Selenium — Akamai blocks automated browsers).

Usage:
  python -m scripts.auth

Flow:
  1. Script prints a one-time login URL (and keeps the PKCE verifier).
  2. Open that URL in normal Chrome (not the Selenium window).
  3. Log in / Captcha / MFA as usual.
  4. Browser fails on com.lidlplus.app://callback?code=... — expected.
  5. Copy that full callback URL from DevTools Network (Preserve log!)
     or from the address bar if visible, paste it back here.
  6. Refresh token is saved to data/refresh_token.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.services.token_store import TokenStore

CLIENT_ID = "LidlPlusNativeClient"
REDIRECT_URI = "com.lidlplus.app://callback"
AUTH_API = "https://accounts.lidl.com"
SCOPE = "openid profile offline_access lpprofile lpapis"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_login_url(country: str, language: str, challenge: str) -> str:
    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "scope": SCOPE,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "Country": country.upper(),
        "language": f"{language.lower()}-{country.upper()}",
    }
    return f"{AUTH_API}/connect/authorize?{urlencode(params)}"


def extract_code(pasted: str) -> str:
    text = pasted.strip()
    if not text:
        raise SystemExit("Leere Eingabe.")
    # Raw code only
    if "://" not in text and "code=" not in text and len(text) > 20:
        return text
    parsed = urlparse(text.replace("com.lidlplus.app://", "https://com.lidlplus.app/"))
    qs = parse_qs(parsed.query)
    if qs.get("code"):
        return qs["code"][0]
    # Fragment or mangled paste
    match = re.search(r"code=([^&\s#]+)", text)
    if match:
        return match.group(1)
    raise SystemExit("Kein 'code=' in der URL gefunden. Bitte die volle Callback-URL pasten.")


def exchange_code(code: str, verifier: str) -> str:
    basic = base64.b64encode(f"{CLIENT_ID}:secret".encode()).decode()
    response = httpx.post(
        f"{AUTH_API}/connect/token",
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
        },
        timeout=30.0,
    )
    if response.status_code >= 400:
        raise SystemExit(
            f"Token-Austausch fehlgeschlagen ({response.status_code}): {response.text[:400]}"
        )
    payload = response.json()
    token = payload.get("refresh_token")
    if not token:
        raise SystemExit(f"Antwort ohne refresh_token: {payload}")
    return token


def main() -> int:
    settings = get_settings()
    verifier, challenge = _pkce()
    url = build_login_url(settings.country_upper, settings.language_lower, challenge)

    print()
    print("=" * 72)
    print("1) Öffne DIESE URL in normalem Chrome (nicht Firefox, nicht Selenium):")
    print()
    print(url)
    print()
    print("2) Vor dem Login: F12 → Network → 'Preserve log' aktivieren.")
    print("3) Einloggen (Captcha / SMS wie gewohnt).")
    print("4) Danach kommt oft 'Hoppla' / Seite nicht erreichbar — das ist OK.")
    print("5) In Network nach 'callback' oder 'com.lidlplus.app' suchen,")
    print("   Rechtsklick → Copy → Copy link address.")
    print("6) Die URL hier pasten.")
    print("=" * 72)
    print()

    pasted = input("Callback-URL (oder nur code=…): ").strip()
    code = extract_code(pasted)
    token = exchange_code(code, verifier)

    store = TokenStore(settings.token_file)
    store.write(token)
    print()
    print(f"Refresh-Token gespeichert unter: {settings.token_file}")
    print("Danach im Dashboard 'Sync jetzt' klicken.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
