"""Public-client OAuth for Discord's native RPC authorization flow."""

import asyncio
import base64
import hashlib
import hmac
import http.client
import json
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlencode


VOICE_READ = "rpc.voice.read"
VOICE_WRITE = "rpc.voice.write"


class AuthorizationDenied(Exception):
    """The authorization could not be accepted."""


class AuthorizationUnavailable(Exception):
    """The token service could not be reached or did not respond as expected."""


@dataclass(frozen=True)
class AccessGrant:
    token: str = field(repr=False)
    scopes: frozenset[str]
    expires_at: float


@dataclass(frozen=True)
class AuthorizationAttempt:
    client_id: str
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(48), repr=False)

    def arguments(self, *, controls: bool = False) -> dict:
        digest = hashlib.sha256(self.verifier.encode("ascii")).digest()
        return {
            "client_id": self.client_id,
            "scopes": [VOICE_READ, VOICE_WRITE] if controls else [VOICE_READ],
            "state": self.state,
            "code_challenge": base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="),
            "code_challenge_method": "S256",
        }

    async def exchange(self, reply: dict) -> AccessGrant:
        # The native callback documents only a code. The same random value used
        # for OAuth state is the outer IPC nonce echoed on this pipe's response.
        data = reply.get("data")
        if not isinstance(data, dict) or not all(
            _matches_state(value, self.state)
            for value in (reply.get("nonce"), reply.get("state", self.state), data.get("state", self.state))
        ):
            raise AuthorizationDenied
        code = data.get("code")
        if not isinstance(code, str) or not 1 <= len(code) <= 4096:
            raise AuthorizationDenied
        clock = asyncio.get_running_loop().time
        started = clock()
        token, scopes, expires_in = await asyncio.to_thread(
            _exchange_code, self.client_id, code, self.verifier
        )
        expires_at = started + expires_in
        if expires_at <= clock():
            raise AuthorizationDenied
        return AccessGrant(token, scopes, expires_at)


def _matches_state(value: object, expected: str) -> bool:
    return isinstance(value, str) and value.isascii() and hmac.compare_digest(value, expected)


def _exchange_code(client_id: str, code: str, verifier: str) -> tuple[str, frozenset[str], int]:
    body = urlencode({
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "code_verifier": verifier,
    })
    # HTTPSConnection performs certificate verification, makes a direct connection,
    # and does not follow redirects that could expose the code or verifier.
    connection = http.client.HTTPSConnection("discord.com", timeout=10)
    try:
        connection.request("POST", "/api/oauth2/token", body, {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        })
        with connection.getresponse() as response:
            if response.status in (400, 401, 403):
                raise AuthorizationDenied
            if response.status != 200:
                raise AuthorizationUnavailable
            raw = response.read(65_537)
            if len(raw) > 65_536:
                raise AuthorizationUnavailable
            data = json.loads(raw)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise AuthorizationUnavailable from None
    finally:
        connection.close()

    if not isinstance(data, dict):
        raise AuthorizationUnavailable
    token, scope, expires_in = (data.get(key) for key in ("access_token", "scope", "expires_in"))
    token_type = data.get("token_type")
    if (not isinstance(token_type, str) or token_type.lower() != "bearer"
            or not isinstance(token, str) or not 1 <= len(token) <= 4096
            or not isinstance(scope, str) or type(expires_in) is not int or not 0 < expires_in < 2**31):
        raise AuthorizationUnavailable
    scopes = frozenset(scope.split())
    if VOICE_READ not in scopes:
        raise AuthorizationDenied
    return token, scopes, expires_in
