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
import time
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional
from urllib.parse import quote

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


class FileContent(NamedTuple):
    """The start of a file: at most the bytes asked for, and whether that was the whole file."""
    data: bytes
    complete: bool
    size: Optional[int]          # from Content-Length, when GenePattern sends it
    content_type: str


MODULE_LIST_SECONDS = 300        # how long the module list and the user ID are cached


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

        self._cache: Dict[str, tuple] = {}

    async def aclose(self):
        await self._http.aclose()

    async def _cached(self, key: str, fetch: Callable[[], Awaitable[Any]], seconds: float = MODULE_LIST_SECONDS):
        """A value fetched for the current credentials, reused for a few minutes. A new login (different
        credentials) fetches it again, so nothing cached for one account is shown to another. If the
        credentials change while fetching (a new login, picked up after a 401), the value isn't cached
        and is fetched again for the new credentials."""
        for _ in range(3):
            creds = await self.auth.credentials()
            if creds is None:
                raise GenePatternError(self.auth.unauthorized_message(False))
            hit = self._cache.get(key)
            if hit and creds.same_as(hit[0]) and hit[1] > time.monotonic():
                return hit[2]
            value = await fetch()
            if creds.same_as(await self.auth.credentials()):
                self._cache[key] = (creds, time.monotonic() + seconds, value)
                return value
        raise GenePatternError("The GenePattern login kept changing during the request; try again.")

    async def request(self, method: str, path: str, *, accept: str = "application/json",
                      max_bytes: Optional[int] = None, not_found: Optional[str] = None,
                      forbidden: Optional[str] = None, unsure: Optional[str] = None,
                      headers: Optional[Dict[str, str]] = None, **kwargs) -> httpx.Response:
        """Send an authenticated request; returns the response, or raises GenePatternError.

        path is under /rest unless it's a full URL (only ever one built from settings.genepattern_url).
        With max_bytes, reads at most that much of the body into response.partial = (bytes, complete).
        not_found replaces the message for a 404. params may be an async function returning the query
        parameters, called for each attempt, so values that depend on the account (the user ID) are
        rebuilt when a refresh after a 401 brings different credentials. unsure replaces the message when
        the request may have reached GenePattern but no answer came back (a read timeout, a dropped
        connection): for requests that mustn't simply be retried, such as starting a job. headers are
        sent too (never Authorization, which comes from the login); a content body sent with them must be
        re-iterable, since a 401 sends it again with a new login."""
        extra = {k: v for k, v in (headers or {}).items() if k.lower() != "authorization"}
        params_fn = kwargs.pop("params") if callable(kwargs.get("params")) else None
        for attempt in (1, 2):
            if params_fn is not None:
                kwargs["params"] = await params_fn()
            creds = await self.auth.credentials()
            headers = {**extra, "Accept": accept, **(creds.headers() if creds else {})}
            try:
                if max_bytes is None:
                    r = await self._http.request(method, path, headers=headers, **kwargs)
                else:
                    r = await self._send_capped(method, path, headers, max_bytes, **kwargs)
            except httpx.TimeoutException as e:
                if unsure and not isinstance(e, (httpx.ConnectTimeout, httpx.PoolTimeout)):
                    raise GenePatternError(unsure)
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
                if unsure:
                    raise GenePatternError(unsure)
                raise GenePatternError(f"The request to GenePattern failed ({type(e).__name__}).")
            log.debug("%s %s -> %s", method, path, r.status_code)
            if r.status_code == 401 and creds is not None and attempt == 1 and await self.auth.refresh():
                continue  # the keychain has a newer token: try once more with it
            break
        if r.status_code == 401:
            raise GenePatternError(self.auth.unauthorized_message(creds is not None))
        if r.status_code == 403:
            if forbidden:
                raise GenePatternError(forbidden.format(detail=html_to_text(_text(r), 200)))
            raise GenePatternError(f"GenePattern refused this ({path}): your account isn't allowed to do it. "
                                   f"{html_to_text(_text(r), 200)}".strip())
        if r.status_code == 404:
            raise GenePatternError(not_found or f"Not found on GenePattern: {path}")
        if r.status_code >= 400:
            raise GenePatternError(f"GenePattern answered HTTP {r.status_code} for {path}: {html_to_text(_text(r), 300)}")
        return r

    async def _send_capped(self, method, path, headers, max_bytes, **kwargs) -> httpx.Response:
        r = await self._http.send(self._http.build_request(method, path, headers=headers, **kwargs), stream=True)
        try:
            buf = bytearray()
            complete = True
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > max_bytes:
                    complete = False
                    break
            r.partial = (bytes(buf[:max_bytes]), complete)
        finally:
            await r.aclose()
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

    async def current_user_cached(self) -> str:
        return await self._cached("user", self.current_user)

    async def is_admin_cached(self) -> bool:
        return await self._cached("admin", self.is_admin)

    # modules

    async def list_modules(self) -> List[dict]:
        """The modules and pipelines this user can run (latest versions; hidden categories left out):
        lsid, name, description, version, documentation, categories, suites, tags. Cached a few minutes."""
        async def fetch():
            data = await self.get_json("/v1/tasks/all.json")
            if not isinstance(data, dict) or not isinstance(data.get("all_modules"), list):
                raise GenePatternError("GenePattern sent an unexpected module list.")
            return data["all_modules"]
        return await self._cached("modules", fetch)

    async def get_module(self, name_or_lsid: str, not_found: Optional[str] = None) -> dict:
        """One module: name, version, lsid, description, documentation, categories, taskType,
        file_formats, children (pipelines), eulaInfo, params: [{name: {attributes, description,
        choiceInfo?}}], and config: {"job.inputParams": [...]}, the server's job options, same format."""
        data = await self.get_json(f"/v1/tasks/{quote(name_or_lsid, safe='')}", not_found=not_found, params={
            "includeSupportFiles": "false", "includeParamGroups": "false", "includeMemorySettings": "true"})
        if not isinstance(data, dict) or not isinstance(data.get("params"), list):
            raise GenePatternError(f"GenePattern sent an unexpected description of {name_or_lsid}.")
        return data

    # jobs

    async def search_jobs(self, page: int = 1, page_size: int = 20, module: Optional[str] = None,
                          tag: Optional[str] = None, user_id: Optional[str] = None, all_users: bool = False) -> dict:
        """Jobs, newest first: {items: [job], nav: {page, numPages, numItems}}. The signed-in user's
        unless user_id names another user or all_users is set (GenePattern allows both only for admins;
        callers check first). userId is always sent otherwise: without it, GenePattern returns every
        user's jobs to an admin."""
        async def params():   # rebuilt on a retry, so a new login's search is for the new account
            p = {"page": page, "pageSize": page_size,
                 "includeChildren": "false", "includeInputParams": "false", "includeOutputFiles": "true",
                 "includePermissions": "false", "prettyPrint": "false"}
            if not all_users:
                p["userId"] = user_id or await self.current_user_cached()
            if module:
                p["module"] = module
            if tag:
                p["tag"] = tag
            return p
        data = await self.get_json("/v1/jobs", params=params)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise GenePatternError("GenePattern sent an unexpected job list.")
        return data

    async def get_job(self, job_id: str) -> dict:
        """One job with its inputs, output files, status and (for pipelines and batches) children."""
        data = await self.get_json(f"/v1/jobs/{quote(job_id, safe='')}", not_found=_no_job(job_id), params={
            "includeInputParams": "true", "includeChildren": "true", "includeOutputFiles": "true",
            "includePermissions": "false", "prettyPrint": "false"})
        if not isinstance(data, dict) or "jobId" not in data:
            raise GenePatternError(f"GenePattern sent an unexpected answer for job {job_id}.")
        return data

    async def job_status(self, job_id: str) -> dict:
        """{isFinished, hasError, isPending, statusFlag, statusMessage, ...}"""
        data = await self.get_json(f"/v1/jobs/{quote(job_id, safe='')}/status.json", not_found=_no_job(job_id))
        if not isinstance(data, dict):
            raise GenePatternError(f"GenePattern sent an unexpected status for job {job_id}.")
        return data

    async def submit_job(self, lsid: str, params: List[dict], tags: List[str]) -> str:
        """Start a job: params are [{name, values: [str]}]; GenePattern fills defaults for the rest.
        Returns the job ID."""
        body = {"lsid": lsid, "params": params}
        if tags:
            body["tags"] = tags
        r = await self.request("POST", "/v1/jobs", json=body,
                               forbidden="GenePattern didn't start the job: {detail} (whoami shows your running "
                                         "jobs, job limit and disk use)",
                               unsure="No answer came back from GenePattern, so the job may or may not have started. "
                                      "Check list_jobs for it before running it again, so it doesn't run twice.")
        try:
            job_id = r.json()["jobId"]
        except (ValueError, KeyError, TypeError):
            raise GenePatternError("GenePattern didn't say which job it started; list_jobs shows your newest jobs.")
        return str(job_id)

    async def terminate_job(self, job_id: str) -> str:
        r = await self.request("DELETE", f"/v1/jobs/{quote(job_id, safe='')}/terminate", accept="*/*",
                               not_found=_no_job(job_id))
        return html_to_text(r.text, 200)

    async def file_exists(self, url: str) -> bool:
        """Whether a file on the configured server (a URL under it) exists, by reading its first byte."""
        if not url.startswith(self.settings.genepattern_url + "/"):
            raise ValueError("only files on the configured server are checked")
        try:
            await self.request("GET", url, accept="*/*", max_bytes=1, not_found="missing")
        except GenePatternError as e:
            if str(e) == "missing":
                return False
            raise
        return True

    def user_file_url(self, user: str, path: str) -> str:
        """The URL of a file in the user's Files tab, on the configured server."""
        return f"{self.settings.genepattern_url}/users/{quote(user, safe='')}/{quote(path.lstrip('/'), safe='/')}"

    async def upload_user_file(self, path: str, body: Any, size: int) -> None:
        """Write a file into the user's Files tab at path (PUT /rest/v1/data/upload/<path>). GenePattern
        overwrites an existing file there, and deletes it if the upload fails, so callers check first.
        body is a re-iterable async byte stream of exactly size bytes."""
        await self.request("PUT", f"/v1/data/upload/{quote(path, safe='/')}", accept="*/*", content=body,
                           headers={"Content-Length": str(size), "Content-Type": "application/octet-stream"},
                           forbidden="GenePattern refused the upload: {detail}",
                           unsure=f"No answer came back from GenePattern, so the upload of {path} may not have "
                                  "finished. Check the file in the GenePattern Files tab before using it.")

    async def read_job_file(self, job_id: str, path: str, max_bytes: int) -> FileContent:
        """The start of a job's result file. The URL is built from the configured server, never taken
        from a GenePattern answer, so the token only ever goes to that server."""
        url = (f"{self.settings.genepattern_url}/jobResults/{quote(job_id, safe='')}/"
               f"{quote(path.lstrip('/'), safe='/')}")
        r = await self.request("GET", url, accept="*/*", max_bytes=max_bytes,
                               not_found=f"Job {job_id} has no file {path} (it may have been deleted).")
        data, complete = r.partial
        size = r.headers.get("Content-Length")
        return FileContent(data, complete, int(size) if size and size.isdigit() else None,
                           r.headers.get("Content-Type", ""))

    async def system_message(self) -> Optional[str]:
        """The server's system message as plain text, or None if there isn't one."""
        r = await self.request("GET", "/v1/config/system-message", accept="text/html")
        text = html_to_text(r.text)
        return text or None


def _text(r: httpx.Response) -> str:
    partial = getattr(r, "partial", None)
    if partial is not None:
        return partial[0].decode("utf-8", "replace")
    return r.text


def _no_job(job_id: str) -> str:
    return f"There's no job {job_id} on this GenePattern server, or it isn't yours (list_jobs shows yours)."
