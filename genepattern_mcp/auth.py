"""
How the server authenticates to GenePattern. Tools never see tokens: the GenePattern client asks the
auth handler for credentials on each request, and tells it when GenePattern answers 401.

2.0 ships TokenAuth (a fixed token from GENEPATTERN_KEY, else the keychain entry written by
`genepattern-mcp login`). Later handlers (Okta for a remote server, GenePattern Copilot's case) plug
in here without changing the tools.
"""
import abc
import asyncio
import logging
from typing import Callable, Dict, Optional

from . import keychain
from .settings import Settings

log = logging.getLogger("genepattern_mcp")


class GenePatternCredentials:
    """What authenticates one request. Its repr never shows the token."""
    __slots__ = ("_token",)

    def __init__(self, token: str):
        self._token = token

    def headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def same_as(self, other: Optional["GenePatternCredentials"]) -> bool:
        return other is not None and other._token == self._token

    def __repr__(self):
        return "GenePatternCredentials(<hidden>)"


class AuthHandler(abc.ABC):
    @abc.abstractmethod
    async def credentials(self) -> Optional[GenePatternCredentials]:
        """Credentials for the next request, or None if there are none."""

    async def refresh(self) -> bool:
        """Called after GenePattern answered 401: True if different credentials are now available."""
        return False

    @abc.abstractmethod
    def unauthorized_message(self, had_credentials: bool) -> str:
        """What to tell the user when GenePattern answers 401 (or there were no credentials)."""


class TokenAuth(AuthHandler):
    """A fixed token if one was given (GENEPATTERN_KEY or --key); otherwise the token in the keychain
    entry, re-read when GenePattern rejects it, so a new `genepattern-mcp login` takes effect without
    restarting the MCP server."""

    def __init__(self, settings: Settings, read_token: Callable = keychain.read_token):
        self._settings = settings
        self._fixed = settings.token.get_secret_value() if settings.token else None
        self._read_token = read_token
        self._cached: Optional[str] = None

    @property
    def uses_keychain(self) -> bool:
        return self._fixed is None

    async def credentials(self):
        if self._fixed:
            return GenePatternCredentials(self._fixed)
        if self._cached is None:   # not read yet, or empty: a first login may have happened since
            await self._load()
        return GenePatternCredentials(self._cached) if self._cached else None

    async def _load(self):
        try:
            token = await asyncio.to_thread(self._read_token, self._settings.keychain_entry,
                                            self._settings.keychain_account)
        except keychain.KeychainError as e:
            log.warning("%s", e)
            token = None
        self._cached = token or None

    async def refresh(self):
        if self._fixed:
            return False
        before = self._cached
        await self._load()
        return self._cached is not None and self._cached != before

    def unauthorized_message(self, had_credentials):
        cmd = self._settings.login_command()
        if self._fixed:
            return ("GenePattern didn't accept the fixed token this MCP server was started with (GENEPATTERN_KEY, "
                    "or --key in a 1.x start script); it may have expired (tokens last one day). Remove that "
                    "token from the MCP server's configuration so it uses the keychain instead, run "
                    f"`{cmd}` in a terminal, then restart the MCP server.")
        if had_credentials:
            return (f"Your GenePattern login has expired. Run `{cmd}` in a terminal, then try again "
                    "(no need to restart the MCP server).")
        return (f"Not signed in to GenePattern: there's no token in the keychain entry "
                f"{self._settings.keychain_entry}. Run `{cmd}` in a terminal, then try again.")
