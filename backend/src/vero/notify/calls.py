"""Urgent calls: Vero phones the user (and only the user) when something they marked urgent
happens.

A call goes through Twilio's REST API with the words in the request itself (inline TwiML),
so this server never needs to be reachable from the internet, and nothing calls back into
it. (Remote approval is the one exception, and only when the operator sets
VERO_REMOTE_APPROVAL_PUBLIC_URL: see services/remote_approval.py.)

What is spoken comes from Vero's own templates and the user's own labels ("Ada replied,
about the signed contract"), never from an email, a web page or model output; it does pass
through Twilio and the phone network, which the settings page says.

The number is the user's own, confirmed by a code read out in a first call: Vero can't be
made to ring anyone else.
"""

from __future__ import annotations

import logging
import re
from xml.sax.saxutils import escape

import httpx

from vero.config import Settings

log = logging.getLogger("vero.calls")

E164 = re.compile(r"^\+[1-9]\d{7,14}$")
SID = re.compile(r"^CA[0-9a-fA-F]{32}$")
API = "https://api.twilio.com/2010-04-01"
RING_SECONDS = 30
MAX_WORDS = 400


class CallError(Exception):
    """Shown to the user (no detail from the provider)."""


def clean_number(raw: str) -> str:
    """'+234 801 234 5678' → '+2348012345678'; anything else is refused."""
    number = re.sub(r"[\s().-]", "", raw or "")
    if not E164.fullmatch(number):
        raise CallError("Give the number with its country code, like +234 801 234 5678")
    return number


def speakable(text: str) -> str:
    """One line of plain words: no control characters, no markup, a sane length."""
    flat = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return flat[:MAX_WORDS]


def twiml(text: str) -> str:
    said = escape(speakable(text))
    return f'<Response><Say>{said}</Say><Pause length="1"/><Say>Again. {said}</Say></Response>'


class Caller:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport  # tests

    @property
    def available(self) -> bool:
        s = self.settings
        return bool(s.twilio_account_sid and s.twilio_auth_token and s.twilio_from)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=20, follow_redirects=False)

    def _auth(self) -> tuple[str, str]:
        s = self.settings
        token = s.twilio_auth_token.get_secret_value() if s.twilio_auth_token else ""
        return (s.twilio_account_sid or "", token)

    async def call(self, to: str, text: str) -> str:
        """Places the call; returns the provider's id for it ("" if it gave none)."""
        s = self.settings
        if not self.available or s.twilio_auth_token is None:
            raise CallError("Calls aren't set up on this server")
        to = clean_number(to)
        sid = s.twilio_account_sid or ""
        try:
            async with self._client() as client:
                r = await client.post(
                    f"{API}/Accounts/{sid}/Calls.json",
                    auth=self._auth(),
                    data={
                        "To": to,
                        "From": s.twilio_from or "",
                        "Twiml": twiml(text),
                        "Timeout": str(RING_SECONDS),
                        # Tells a person from voicemail, so a call taken by voicemail
                        # counts as missed (read back later; no webhook).
                        "MachineDetection": "Enable",
                    },
                )
        except httpx.HTTPError as exc:
            raise CallError(f"The call couldn't be placed ({type(exc).__name__})") from None
        if r.status_code >= 400:
            log.warning("call refused by the provider: HTTP %s", r.status_code)
            raise CallError(f"The call provider refused it (HTTP {r.status_code})")
        try:
            got = str(r.json().get("sid") or "")
        except ValueError:
            got = ""
        return got if SID.fullmatch(got) else ""

    async def call_url(self, to: str, url: str, status_callback: str) -> str:
        """Places a call whose words come from this server: Twilio fetches `url` (signed
        with the auth token) when the call is answered. Only remote approval uses this;
        it needs VERO_REMOTE_APPROVAL_PUBLIC_URL. Returns the call's SID ("" if none)."""
        s = self.settings
        if not self.available or s.twilio_auth_token is None:
            raise CallError("Calls aren't set up on this server")
        if not url.startswith("https://") or not status_callback.startswith("https://"):
            raise CallError("Remote approval needs an https address")
        to = clean_number(to)
        sid = s.twilio_account_sid or ""
        try:
            async with self._client() as client:
                r = await client.post(
                    f"{API}/Accounts/{sid}/Calls.json",
                    auth=self._auth(),
                    data={
                        "To": to,
                        "From": s.twilio_from or "",
                        "Url": url,
                        "Method": "POST",
                        "StatusCallback": status_callback,
                        "StatusCallbackMethod": "POST",
                        "Timeout": str(RING_SECONDS),
                    },
                )
        except httpx.HTTPError as exc:
            raise CallError(f"The call couldn't be placed ({type(exc).__name__})") from None
        if r.status_code >= 400:
            log.warning("approval call refused by the provider: HTTP %s", r.status_code)
            raise CallError(f"The call provider refused it (HTTP {r.status_code})")
        try:
            got = str(r.json().get("sid") or "")
        except ValueError:
            got = ""
        return got if SID.fullmatch(got) else ""

    async def outcome(self, call_sid: str) -> str | None:
        """How a placed call went: "answered", "missed", or None while it's still going
        (or can't be read now)."""
        if not self.available or not SID.fullmatch(call_sid):
            return None
        sid = self.settings.twilio_account_sid or ""
        try:
            async with self._client() as client:
                r = await client.get(f"{API}/Accounts/{sid}/Calls/{call_sid}.json",
                                     auth=self._auth())  # fmt: skip
            got = r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return None
        status = str(got.get("status") or "")
        if status in ("busy", "no-answer", "failed", "canceled"):
            return "missed"
        if status != "completed":
            return None
        answered_by = str(got.get("answered_by") or "")
        return "missed" if answered_by.startswith(("machine", "fax")) else "answered"
