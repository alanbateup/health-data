#!/usr/bin/env python3
"""One-shot Oura OAuth2 authorization for personal use.

Starts a localhost callback server, opens the Oura auth page in your browser,
receives the authorization code, exchanges it for tokens, and saves them to .env.

Usage:
    python scripts/auth.py

Prerequisites — in .env:
    OURA_CLIENT_ID=...
    OURA_CLIENT_SECRET=...

Register your app at: https://cloud.ouraring.com/oauth/applications
  - Redirect URI: http://localhost:8080/callback
  - Scopes: daily, heartrate, workout, personal
"""

from __future__ import annotations

import os
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from dotenv import load_dotenv, set_key

load_dotenv()

AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
REDIRECT_URI = "http://localhost:8080/callback"
SCOPES = "daily heartrate workout personal"
PORT = 8080

ENV_PATH = Path(__file__).parent.parent / ".env"


def _check_credentials() -> tuple[str, str]:
    client_id = os.environ.get("OURA_CLIENT_ID", "").strip()
    client_secret = os.environ.get("OURA_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print(
            "Error: OURA_CLIENT_ID and OURA_CLIENT_SECRET must be set in .env\n"
            "\n"
            "Steps:\n"
            "  1. Go to https://cloud.ouraring.com/oauth/applications\n"
            "  2. Create a new application\n"
            "  3. Set Redirect URI to: http://localhost:8080/callback\n"
            "  4. Copy Client ID and Client Secret into .env\n"
        )
        sys.exit(1)
    return client_id, client_secret


def _save_tokens(access_token: str, refresh_token: str) -> None:
    if not ENV_PATH.exists():
        ENV_PATH.touch()
    set_key(str(ENV_PATH), "OURA_ACCESS_TOKEN", access_token)
    if refresh_token:
        set_key(str(ENV_PATH), "OURA_REFRESH_TOKEN", refresh_token)


def _exchange_code(code: str, client_id: str, client_secret: str) -> dict:
    resp = httpx.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def main() -> None:
    client_id, client_secret = _check_credentials()

    state = secrets.token_urlsafe(16)
    auth_url = (
        f"{AUTHORIZE_URL}?"
        + urlencode({
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "state": state,
        })
    )

    # Shared result dict populated by the HTTP handler
    result: dict[str, str] = {}
    done = threading.Event()

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/callback":
                self._respond(404, "Not found")
                return

            params = parse_qs(parsed.query)

            if "error" in params:
                result["error"] = params["error"][0]
                self._respond(200, "Authorization denied. You can close this tab.")
            elif "code" in params:
                received_state = params.get("state", [None])[0]
                if received_state != state:
                    result["error"] = "state_mismatch"
                    self._respond(200, "State mismatch. Close this tab.")
                else:
                    result["code"] = params["code"][0]
                    self._respond(
                        200,
                        "Authorized! Tokens are being saved. You can close this tab.",
                    )
            else:
                result["error"] = "unexpected_response"
                self._respond(200, "Unexpected response. Close this tab.")

            done.set()

        def _respond(self, status: int, message: str) -> None:
            body = (
                f"<html><body style='font-family:sans-serif;padding:2rem'>"
                f"<h2>{message}</h2></body></html>"
            ).encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass  # suppress access logs

    server = HTTPServer(("localhost", PORT), CallbackHandler)
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()

    print(f"Opening Oura authorization in your browser...")
    print(f"If it doesn't open, visit:\n  {auth_url}\n")
    webbrowser.open(auth_url)

    print(f"Waiting for callback on http://localhost:{PORT}/callback ...")
    timed_out = not done.wait(timeout=120)
    server.shutdown()

    if timed_out:
        print("Timed out (2 min) waiting for authorization. Try again.")
        sys.exit(1)

    if "error" in result:
        print(f"Authorization failed: {result['error']}")
        sys.exit(1)

    print("Exchanging code for tokens...")
    try:
        tokens = _exchange_code(result["code"], client_id, client_secret)
    except httpx.HTTPStatusError as exc:
        print(f"Token exchange failed: {exc.response.status_code} {exc.response.text}")
        sys.exit(1)

    access_token = tokens.get("access_token", "")
    refresh_token = tokens.get("refresh_token", "")

    if not access_token:
        print(f"Unexpected token response: {tokens}")
        sys.exit(1)

    _save_tokens(access_token, refresh_token)

    print("\nTokens saved to .env:")
    print(f"  OURA_ACCESS_TOKEN  = {access_token[:12]}...")
    if refresh_token:
        print(f"  OURA_REFRESH_TOKEN = {refresh_token[:12]}...")
    else:
        print("  (no refresh_token returned — token will expire in 30 days)")
    print("\nSetup complete. Run: python -m ingest.oura")


if __name__ == "__main__":
    main()
