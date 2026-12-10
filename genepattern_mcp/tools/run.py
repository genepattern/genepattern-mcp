"""run_module and cancel_job: starting and stopping jobs.

run_module checks inputs before submitting, but doesn't second-guess GenePattern: it refuses only
what would certainly fail (an unknown parameter, a missing required value, a value outside a fixed
list, several values for a one-value parameter, a file on this server that doesn't exist, a license
not yet accepted, a pipeline with a missing step). Anything else it's unsure of becomes a warning,
and the job is submitted."""
import difflib
import os
import re
from typing import Dict, List, Optional, Union
from urllib.parse import quote, urlparse

from mcp.server.fastmcp import Context
from pydantic import BaseModel, Field

from ..client import GenePatternClient, GenePatternError
from .jobs import MAX_WAIT_SECONDS, JobState, _check_id, _wait, job_state
from .modules import _multiple, _param_type, job_option_entries, load_module, module_link

MAX_TAGS = 10
Value = Union[str, int, float, bool]


class RunResult(BaseModel):
    submitted: bool = Field(description="false when check_only was set: nothing was started")
    job_id: Optional[int] = None
    module: str
    module_version: Optional[str] = None
    inputs: Dict[str, List[str]] = Field(description="the values sent, after turning file references into URLs")
    defaults: Dict[str, str] = Field(default_factory=dict,
                                     description="parameters left out, which GenePattern sets to these defaults")
    tags: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list,
                                description="things that may be wrong but didn't stop the job; tell the user")
    status: Optional[JobState] = Field(None, description="the job's status, after waiting if wait_seconds was set")
    web_link: Optional[str] = Field(None, description="the job's page (or, with check_only, the module's page)")


class CancelResult(BaseModel):
    job_id: int
    cancelled: bool
    status: JobState = Field(description="the job's status before cancelling")
    message: str


class _Param:
    """What run_module needs to know about one parameter, from GenePattern's description."""

    def __init__(self, entry: dict, job_option: bool = False):
        self.name, info = next(iter(entry.items()))
        attrs = info.get("attributes") or {}
        self.required = attrs.get("optional", "") != "on"
        default = attrs.get("default_value")
        self.default = default if default not in (None, "") else None
        self.type = _param_type(attrs)
        self.formats = [f.lower() for f in (attrs.get("fileFormat") or "").split(";") if f]
        self.multiple = _multiple(attrs.get("numValues", ""))
        self.job_option = job_option
        self.choices: Optional[List[dict]] = None
        self.fixed = False
        ci = info.get("choiceInfo")
        if isinstance(ci, dict):
            self.choices = [c for c in ci.get("choices") or [] if isinstance(c, dict)
                            and (c.get("value") not in (None, "") or c.get("label"))]
            allow = ci.get("choiceAllowCustomValue")
            self.fixed = not (allow is True or str(allow).lower() == "true")


def _values(v) -> List[str]:
    """The values as strings, exactly as given (text can mean its spaces); None and "" mean no value."""
    vs = v if isinstance(v, list) else [v]
    out = [("true" if x else "false") if isinstance(x, bool) else str(x) for x in vs if x is not None]
    return [x for x in out if x != ""]


def _choose(p: _Param, value: str, warnings: List[str]) -> Optional[str]:
    """The choice value to send, or None if the value isn't one of the choices."""
    values = [str(c.get("value", "")) for c in p.choices]
    if value in values:
        return value
    for c in p.choices:   # the label the web UI shows, or the value in another case or with spaces around it
        if value.strip().lower() in (str(c.get("label", "")).lower(), str(c.get("value", "")).lower()):
            warnings.append(f"{p.name}: used {c.get('value')!r} for {value!r}.")
            return str(c.get("value", ""))
    return None


def _number_warning(p: _Param, value: str) -> Optional[str]:
    if p.type == "integer" and not re.fullmatch(r"[+-]?\d+", value):
        return f"{p.name} should be a whole number; {value!r} may be rejected."
    if p.type == "number":
        try:
            float(value)
        except ValueError:
            return f"{p.name} should be a number; {value!r} may be rejected."
    return None


async def _file_url(gp: GenePatternClient, p: _Param, value: str, errors: List[str], warnings: List[str]) -> str:
    """A file input as GenePattern expects it: a URL. Accepts a URL, `job:<id>/<file>` for an earlier job's
    output, or a path in the user's Files tab. Files on this server are checked to exist."""
    base = gp.settings.genepattern_url
    value = value.strip()
    if re.match(r"^(https?|ftp)://", value, re.I):
        url = value
    elif value.lower().startswith("job:"):
        m = re.match(r"^job:\s*(\d+)/(.+)$", value, re.I)
        if not m:
            errors.append(f"{p.name}: write an earlier job's output as job:<job id>/<file name>, e.g. job:123/out.gct.")
            return value
        url = f"{base}/jobResults/{m.group(1)}/{quote(m.group(2).lstrip('/'), safe='/')}"
    else:
        user = await gp.current_user_cached()
        url = f"{base}/users/{quote(user, safe='')}/{quote(value.lstrip('/'), safe='/')}"
    if url.startswith(base + "/"):
        if not await gp.file_exists(url):
            upload = ("upload it in the GenePattern web UI" if gp.settings.read_only
                      else "upload it with upload_local_file")
            where = ("that job's outputs (get_job lists them)" if "/jobResults/" in url
                     else f"your Files tab ({upload}, or give a URL)")
            errors.append(f"{p.name}: {value} isn't in {where}.")
    if p.formats:
        name = os.path.basename(urlparse(url).path).lower()
        name = name[:-3] if name.endswith(".gz") else name
        ext = name.rsplit(".", 1)[-1] if "." in name else ""
        if ext not in p.formats:
            warnings.append(f"{p.name} expects {', '.join(p.formats)}; {os.path.basename(urlparse(url).path)} "
                            "may not be one of those.")
    return url


def register(registry, gp: GenePatternClient):

    async def run_module(name: str, inputs: Dict[str, Union[Value, List[Value]]], tags: Optional[List[str]] = None,
                         check_only: bool = False, wait_seconds: int = 0, ctx: Context = None) -> RunResult:
        """Start a GenePattern module or pipeline as a job for the signed-in user. Call describe_module
        first, show the user the inputs you plan to use, and run only once they agree (check_only checks
        everything and shows what would be sent without starting anything).

        inputs maps parameter names to a value or a list of values; leave a parameter out to use its
        default. File inputs can be a URL, an earlier job's output as job:<job id>/<file name> (e.g.
        job:123/all_aml.preprocessed.gct), or a path in the user's Files tab (e.g. data/all_aml.gct).
        Job options such as job.memory go in inputs too. Refuses unknown parameters, missing required
        values, values outside a fixed list, and files on this server that don't exist; anything else it
        isn't sure of is a warning. Returns the job ID and its web link; with wait_seconds (at most 50) it
        waits for the job first. Use get_job to follow the job."""
        data = await load_module(gp, name)
        lsid = data.get("lsid") or name
        module = data.get("name") or name
        params = [_Param(e) for e in data["params"] if isinstance(e, dict) and e]
        params += [_Param(e, job_option=True) for e in job_option_entries(data)]
        by_name = {p.name: p for p in params}
        errors: List[str] = []
        warnings: List[str] = []

        if (data.get("eulaInfo") or {}).get("pendingEulas"):
            errors.append(f"{module} has a license that must be accepted first: open {module_link(gp, lsid)} in the "
                          "GenePattern web UI, accept it, then try again.")
        missing_steps = [c.get("name") for c in data.get("children") or [] if isinstance(c, dict) and c.get("NOT_FOUND")]
        if missing_steps:
            errors.append(f"{module} can't run: these pipeline steps aren't installed: {', '.join(map(str, missing_steps))}.")

        for key in inputs:
            if key not in by_name:
                lower = {n.lower(): n for n in by_name}
                close = [lower[key.lower()]] if key.lower() in lower else difflib.get_close_matches(key, list(by_name), n=2)
                hint = f" Did you mean {' or '.join(close)}?" if close else ""
                errors.append(f"{module} has no parameter {key}.{hint} describe_module lists them.")

        sent: Dict[str, List[str]] = {}
        defaults: Dict[str, str] = {}
        for p in params:
            values = _values(inputs.get(p.name)) if p.name in inputs else []
            if not values:
                if p.default is not None:
                    if not p.job_option:
                        defaults[p.name] = p.default
                elif p.required and not p.job_option:
                    errors.append(f"{p.name} is required and has no default.")
                continue
            if len(values) > 1 and not p.multiple:
                errors.append(f"{p.name} takes one value; got {len(values)}.")
                continue
            checked = []
            for v in values:
                if p.choices:
                    chosen = _choose(p, v, warnings)
                    if chosen is None:
                        allowed = ", ".join(repr(str(c.get("value"))) for c in p.choices[:20])
                        more = f" (and {len(p.choices) - 20} more)" if len(p.choices) > 20 else ""
                        if p.fixed and not p.job_option:
                            errors.append(f"{p.name} must be one of {allowed}{more}; got {v!r}.")
                            continue
                        if p.job_option:
                            warnings.append(f"{p.name}: {v!r} isn't one of the server's usual values ({allowed}{more}); "
                                            "GenePattern may refuse it.")
                    else:
                        v = chosen
                if p.type == "file" and p.choices and v in [str(c.get("value")) for c in p.choices]:
                    # a listed file: sent as it is, but one on this server must still be there
                    base = gp.settings.genepattern_url
                    if v.startswith(base + "/") and not await gp.file_exists(v):
                        errors.append(f"{p.name}: the listed file {v} is no longer on the server; "
                                      "ask the GenePattern administrator, or choose another.")
                elif p.type == "file":
                    v = await _file_url(gp, p, v, errors, warnings)
                elif p.type in ("integer", "number"):
                    w = _number_warning(p, v)
                    if w:
                        warnings.append(w)
                checked.append(v)
            sent[p.name] = checked

        tags = [t.strip() for t in (tags or []) if t and t.strip()]
        if len(tags) > MAX_TAGS:
            errors.append(f"At most {MAX_TAGS} tags.")
        if errors:
            raise GenePatternError(f"Didn't start {module}:\n- " + "\n- ".join(errors))

        result = RunResult(submitted=False, module=module, module_version=data.get("version"), inputs=sent,
                           defaults=defaults, tags=tags, warnings=warnings, web_link=module_link(gp, lsid))
        if check_only:
            return result
        job_id = await gp.submit_job(lsid, [{"name": k, "values": v} for k, v in sent.items()], tags)
        result.submitted, result.job_id = True, int(job_id)
        result.web_link = f"{gp.settings.genepattern_url}/pages/index.jsf?jobid={job_id}"
        wait_seconds = max(0, min(wait_seconds, MAX_WAIT_SECONDS))
        try:   # the job has started: from here on, problems are warnings, so its ID is never lost
            if wait_seconds:
                await _wait(gp, job_id, wait_seconds, ctx)
            result.status = job_state(await gp.job_status(job_id))
        except GenePatternError as e:
            result.warnings.append(f"Started, but couldn't read the job's status: {e} get_job {job_id} checks it.")
        return result

    async def cancel_job(job_id: int) -> CancelResult:
        """Stop one of the signed-in user's GenePattern jobs that is pending or running. Its results so far
        are kept. Ask the user before cancelling. A job that has already finished is left as it is."""
        job_id = _check_id(job_id)
        before = job_state(await gp.job_status(str(job_id)))
        if before in ("finished", "failed"):
            return CancelResult(job_id=job_id, cancelled=False, status=before,
                                message=f"Job {job_id} had already {'finished' if before == 'finished' else 'failed'}; "
                                        "nothing was changed.")
        message = await gp.terminate_job(str(job_id))
        return CancelResult(job_id=job_id, cancelled=True, status=before, message=message or f"Cancelled job {job_id}.")

    registry.add("write", run_module)
    registry.add("destructive", cancel_job)
