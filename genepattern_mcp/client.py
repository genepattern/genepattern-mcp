"""
GenePatternClient: the only code that talks to GenePattern's REST API. Tools call its typed methods;
REST details, response quirks and error messages live here.

Logging: at DEBUG, each request's method, path and status, never tokens, parameters, bodies or
responses (see cli.configure_logging for the library loggers).
"""
import html
import logging
import re
import ssl
from typing import Any, Optional

import httpx

from .auth import AuthHandler
from .settings import Settings

log = logging.getLogger("genepattern_mcp")


class GenePatternError(Exception):
    """A failure to report to the user, with a message that says what to do."""


def _is_certificate_error(e: BaseException) -> bool:
    while e is not None:
        if isinstance(e, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e):
            return True
        e = e.__cause__ or e.__context__
    return False


def html_to_text(text: str, limit: int = 1000) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " …"


class GenePatternClient:
    def __init__(self, settings: Settings, auth: AuthHandler, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.settings = settings
        self.auth = auth
        self._http = httpx.AsyncClient(
            base_url=settings.rest_url,
            timeout=httpx.Timeout(settings.read_timeout, connect=settings.connect_timeout),
            verify=settings.ssl_verify(),
            follow_redirects=False,
            transport=transport,
        )

    async def aclose(self):
        await self._http.aclose()

    async def request(self, method: str, path: str, *, accept: str = "application/json", **kwargs) -> httpx.Response:
        """Send an authenticated request; returns the response, or raises GenePatternError."""
        for attempt in (1, 2):
            creds = await self.auth.credentials()
            headers = {"Accept": accept, **(creds.headers() if creds else {})}
            try:
                r = await self._http.request(method, path, headers=headers, **kwargs)
            except httpx.TimeoutException:
                raise GenePatternError(f"GenePattern at {self.settings.genepattern_url} didn't answer in time. "
                                       "Try again; if it keeps happening, check that the server is up.")
            except httpx.HTTPError as e:
                if _is_certificate_error(e):
                    raise GenePatternError(
                        f"Couldn't verify the certificate of {self.settings.genepattern_url}. If the server uses "
                        "an internal certificate authority, start the MCP server with --ca-bundle pointing to "
                        "that authority's certificate file.")
                if isinstance(e, httpx.ConnectError):
                    raise GenePatternError(f"Couldn't connect to GenePattern at {self.settings.genepattern_url}. "
                                           "Check the address, and that you're on the right network or VPN.")
                raise GenePatternError(f"The request to GenePattern failed ({type(e).__name__}).")
            log.debug("%s %s -> %s", method, path, r.status_code)
            if r.status_code == 401 and creds is not None and attempt == 1 and await self.auth.refresh():
                continue  # the keychain has a newer token: try once more with it
            break
        if r.status_code == 401:
            raise GenePatternError(self.auth.unauthorized_message(creds is not None))
        if r.status_code == 403:
            raise GenePatternError(f"GenePattern refused this ({path}): your account isn't allowed to do it. "
                                   f"{html_to_text(r.text, 200)}".strip())
        if r.status_code == 404:
            raise GenePatternError(f"Not found on GenePattern: {path}")
        if r.status_code >= 400:
            raise GenePatternError(f"GenePattern answered HTTP {r.status_code} for {path}: {html_to_text(r.text, 300)}")
        return r

    async def get_json(self, path: str, **kwargs) -> Any:
        r = await self.request("GET", path, **kwargs)
        try:
            return r.json()
        except ValueError:
            raise GenePatternError(f"GenePattern sent an unexpected answer for {path} (not JSON).")

    async def _result(self, path: str) -> Any:
        data = await self.get_json(path)
        if not isinstance(data, dict) or "result" not in data:
            raise GenePatternError(f"GenePattern sent an unexpected answer for {path}.")
        return data["result"]

    # ---- typed methods

    async def current_user(self) -> str:
        return str(await self._result("/v1/config/user"))

    async def is_admin(self) -> bool:
        return bool(await self._result("/v1/config/admin"))

    async def version(self) -> str:
        return str(await self._result("/v1/config/gp-version"))

    async def disk_info(self) -> dict:
        """numProcessingJobs, maxSimultaneousJobs, diskUsageTotal {displayValue, numBytes},
        diskQuota (null without a quota), aboveQuota, ..."""
        data = await self.get_json("/v1/disk")
        if not isinstance(data, dict):
            raise GenePatternError("GenePattern sent an unexpected answer for /v1/disk.")
        return data

    async def system_message(self) -> Optional[str]:
        """The server's system message as plain text, or None if there isn't one."""
        r = await self.request("GET", "/v1/config/system-message", accept="text/html")
        text = html_to_text(r.text)
        return text or None
