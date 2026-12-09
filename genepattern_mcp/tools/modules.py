"""find_modules and describe_module: what can be run, and how."""
import difflib
import re
from typing import Dict, List, Optional
import html
from urllib.parse import quote, urljoin, urlparse

from pydantic import BaseModel, Field

from ..client import GenePatternClient, GenePatternError

MAX_LIMIT = 50
MAX_CHOICES = 50          # choices listed per parameter; the rest are counted
MAX_DOC_CHARS = 20000
DOC_MAX_BYTES = 2_000_000


class ModuleSummary(BaseModel):
    name: str
    version: Optional[str] = None
    description: str = ""
    categories: List[str] = Field(default_factory=list)


class FoundModules(BaseModel):
    modules: List[ModuleSummary]
    total_matches: int = Field(description="how many modules matched; only the first `limit` are listed")
    note: Optional[str] = None


class Choice(BaseModel):
    value: str
    label: Optional[str] = Field(None, description="what the web UI shows, when it differs from the value")


class Parameter(BaseModel):
    name: str
    description: str = ""
    required: bool
    default: Optional[str] = None
    type: str = Field(description="file, text, integer, number or password")
    file_formats: List[str] = Field(default_factory=list, description="accepted file formats (extensions)")
    multiple: bool = Field(False, description="whether it takes more than one value")
    choices: Optional[List[Choice]] = Field(None, description="the allowed values, if it has a list")
    choices_fixed: Optional[bool] = Field(
        None, description="true: only these values are allowed; false: they're suggestions, other values work")
    more_choices: int = Field(0, description="choices not listed here, to keep the answer short")


class PipelineStep(BaseModel):
    module: str
    version: Optional[str] = None
    installed: bool = True


class ModuleDescription(BaseModel):
    name: str
    version: Optional[str] = None
    lsid: str
    description: str = ""
    type: Optional[str] = Field(None, description="the module's task type, e.g. Preprocess & Utilities, pipeline")
    categories: List[str] = Field(default_factory=list)
    output_formats: List[str] = Field(default_factory=list)
    parameters: List[Parameter]
    job_options: List[Parameter] = Field(
        default_factory=list, description="the server's job options (e.g. job.memory, job.cpuCount, job.queue); "
        "run_module accepts them like parameters; leave them out for the server's defaults")
    pipeline_steps: Optional[List[PipelineStep]] = None
    license_required: bool = Field(
        False, description="the user must accept the module's license in the GenePattern web UI before running it")
    web_link: str = Field(description="the module's page in the GenePattern web UI")
    documentation_url: Optional[str] = None
    documentation: Optional[str] = Field(None, description="the documentation as text (include_docs), trimmed")
    notes: List[str] = Field(default_factory=list)


def _words(text: str) -> List[str]:
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def _tag_names(module: dict) -> List[str]:
    names = []
    for t in module.get("tags") or []:
        if isinstance(t, dict):
            t = t.get("tag")
        if isinstance(t, str) and t:
            names.append(t)
    return names


def _score(module: dict, query: str, words: List[str]) -> int:
    """0 if a query word appears nowhere; otherwise higher for matches in the name."""
    name = (module.get("name") or "").lower()
    if query and name == query:
        return 1000
    fields = (
        (10, name),
        (4, " ".join(module.get("categories") or []).lower() + " " + " ".join(_tag_names(module)).lower()
         + " " + " ".join(module.get("suites") or []).lower()),
        (2, (module.get("description") or "").lower()),
    )
    score = 50 if query and query in name else 0
    for w in words:
        best = max((weight for weight, text in fields if w in text), default=0)
        if not best:
            return 0
        score += best
    return score


def _summary(m: dict) -> ModuleSummary:
    return ModuleSummary(name=m.get("name") or "", version=m.get("version"),
                         description=(m.get("description") or "").strip(), categories=m.get("categories") or [])


def _param_type(attrs: Dict[str, str]) -> str:
    if attrs.get("TYPE") == "FILE" or attrs.get("type") == "java.io.File":
        return "file"
    if attrs.get("type") == "PASSWORD" or attrs.get("TYPE") == "PASSWORD":
        return "password"
    return {"java.lang.Integer": "integer", "java.lang.Float": "number",
            "java.lang.Double": "number"}.get(attrs.get("type", ""), "text")


def _multiple(num_values: str) -> bool:
    """Whether a parameter takes more than one value. GenePattern writes numValues as a count (1, 2),
    a range (0..1, 1..5), or a minimum with + (0+, 1+)."""
    m = re.match(r"^(\d+)(?:\.\.(\d+))?(\+)?$", (num_values or "").replace(" ", ""))
    if not m:
        return False
    low, high, more = int(m.group(1)), m.group(2), m.group(3)
    return bool(more) or int(high or low) > 1


def _parameter(entry: dict) -> Parameter:
    name, info = next(iter(entry.items()))
    attrs = info.get("attributes") or {}
    default = attrs.get("default_value")
    p = Parameter(
        name=name,
        description=(info.get("description") or "").strip(),
        required=attrs.get("optional", "") != "on",
        default=default if default not in (None, "") else None,
        type=_param_type(attrs),
        file_formats=[f for f in (attrs.get("fileFormat") or "").split(";") if f],
        multiple=_multiple(attrs.get("numValues", "")),
    )
    choice_info = info.get("choiceInfo")
    if isinstance(choice_info, dict):
        choices = [c for c in choice_info.get("choices") or [] if isinstance(c, dict)]
        choices = [c for c in choices if c.get("value") not in (None, "") or c.get("label")]
        listed = [Choice(value=str(c.get("value", "")),
                         label=c.get("label") if c.get("label") not in (None, "", c.get("value")) else None)
                  for c in choices[:MAX_CHOICES]]
        p.choices = listed
        p.more_choices = max(0, len(choices) - MAX_CHOICES)
        allow = choice_info.get("choiceAllowCustomValue")
        p.choices_fixed = not (allow is True or str(allow).lower() == "true")
    return p


def _version(lsid: str) -> Optional[str]:
    parts = (lsid or "").split(":")
    return parts[5] if len(parts) >= 6 and parts[5] else None


def job_option_entries(data: dict) -> List[dict]:
    """The server's job options for this module (config.job.inputParams), in the params format."""
    entries = ((data.get("config") or {}).get("job.inputParams")) or []
    return [e for e in entries if isinstance(e, dict) and e]


async def load_module(gp: GenePatternClient, name: str) -> dict:
    """A module's description from GenePattern, by name (any case) or LSID, with a did-you-mean on a typo."""
    name = name.strip()
    suggestion = ""
    if ":" not in name:
        names = [m.get("name") or "" for m in await gp.list_modules()]
        exact = [n for n in names if n.lower() == name.lower()]
        if exact:
            name = exact[0]
        else:
            close = difflib.get_close_matches(name, names, n=3, cutoff=0.6)
            if close:
                suggestion = " Did you mean " + " or ".join(close) + "?"
    return await gp.get_module(name, not_found=f"There's no module {name} on this GenePattern server that "
                               f"you can run.{suggestion} find_modules searches by keyword.")


def module_link(gp: GenePatternClient, lsid_or_name: str) -> str:
    return f"{gp.settings.genepattern_url}/pages/index.jsf?lsid={quote(lsid_or_name, safe='')}"


def register(registry, gp: GenePatternClient):

    async def find_modules(query: str = "", category: Optional[str] = None, limit: int = 20) -> FoundModules:
        """Search the GenePattern modules and pipelines this user can run, by name, description,
        category, suite and tag. Every word in the query must match somewhere; name matches rank first.
        Leave the query empty and give a category to list that category. Returns name, version, a
        one-line description and categories; call describe_module for a module's parameters."""
        limit = max(1, min(limit, MAX_LIMIT))
        modules = await gp.list_modules()
        if category:
            cat = category.strip().lower()
            modules = [m for m in modules if cat in [c.lower() for c in m.get("categories") or []]]
        q = query.strip().lower()
        words = _words(q)
        note = None
        if words:
            ranked = sorted(((_score(m, q, words), m) for m in modules), key=lambda sm: (-sm[0], sm[1].get("name", "").lower()))
            matches = [m for s, m in ranked if s > 0]
        else:
            matches = sorted(modules, key=lambda m: (m.get("name") or "").lower())
        if not matches:
            categories = sorted({c for m in await gp.list_modules() for c in m.get("categories") or []})
            note = ("Nothing matched. Try fewer or different words"
                    + (", or one of these categories: " + ", ".join(categories) if categories else "") + ".")
        return FoundModules(modules=[_summary(m) for m in matches[:limit]], total_matches=len(matches), note=note)

    async def describe_module(name: str, include_docs: bool = False) -> ModuleDescription:
        """How to run a GenePattern module or pipeline: each parameter's type, whether it's required, its
        default, accepted file formats and allowed values (choices_fixed says whether other values work),
        whether a license must first be accepted in the web UI, and, for pipelines, the steps. `name` is
        the module name (as find_modules gives it) or its LSID. With include_docs, also the module's
        documentation as text, which can be long; ask for it only when the parameters aren't enough."""
        data = await load_module(gp, name)
        lsid = data.get("lsid") or name
        eula = data.get("eulaInfo") or {}
        steps = None
        if isinstance(data.get("children"), list):
            steps = [PipelineStep(module=c.get("name") or "?", version=c.get("version"),
                                  installed=not c.get("NOT_FOUND")) for c in data["children"] if isinstance(c, dict)]
        result = ModuleDescription(
            name=data.get("name") or name,
            version=data.get("version") or _version(lsid),
            lsid=lsid,
            description=(data.get("description") or "").strip(),
            type=data.get("taskType") or None,
            categories=data.get("categories") or [],
            output_formats=[f for f in (data.get("file_formats") or "").split(";") if f],
            parameters=[_parameter(p) for p in data["params"] if isinstance(p, dict) and p],
            job_options=[_parameter(p) for p in job_option_entries(data)],
            pipeline_steps=steps,
            license_required=bool(eula.get("pendingEulas")),
            web_link=module_link(gp, lsid),
        )
        if steps and not all(s.installed for s in steps):
            result.notes.append("Some pipeline steps aren't installed on this server, so the pipeline can't run.")
        await _documentation(gp, result, include_docs)
        return result

    registry.add("read", find_modules)
    registry.add("read", describe_module)   # documentation is only read from the GenePattern server


async def _documentation(gp: GenePatternClient, result: ModuleDescription, include_docs: bool):
    """Where the module's documentation is, and with include_docs its text.

    Asks GenePattern's module doc servlet (/gp/module/doc/<lsid>), built from the configured server,
    rather than trusting the REST answer's documentation field, which is empty when a module's only
    documentation is a web page (documentationUrl). The servlet answers with the doc file, a
    redirect to that web page, or a redirect to its error page when there is no documentation.
    Only the configured server is ever read; a web page elsewhere is returned as a link."""
    url = f"{gp.settings.genepattern_url}/module/doc/{quote(result.lsid, safe=':')}"
    try:
        r = await gp.request("GET", url, accept="text/html, text/plain, */*",
                             max_bytes=DOC_MAX_BYTES if include_docs else 1)
    except GenePatternError as e:
        result.notes.append(f"Couldn't look up the documentation: {e}")
        return
    if r.is_redirect:
        target = urljoin(url, r.headers.get("Location", ""))
        if urlparse(target).path.endswith("/getTaskDocError.jsp"):
            result.notes.append("This module has no documentation.")
            return
        result.documentation_url = target
        if include_docs:
            result.notes.append("The documentation is a web page outside GenePattern; open documentation_url "
                                "to read it.")
        return
    result.documentation_url = url
    if not include_docs:
        return
    ctype = r.headers.get("Content-Type", "").lower()
    data, complete = r.partial
    if not complete:
        result.notes.append(f"The documentation is over {DOC_MAX_BYTES // 1_000_000} MB, so only its start is "
                            "here; documentation_url has all of it.")
    if "html" in ctype or "text/plain" in ctype:
        text = data.decode("utf-8", "replace")
        text = _doc_text(text) if "html" in ctype else text
        if len(text) > MAX_DOC_CHARS:
            text = text[:MAX_DOC_CHARS].rstrip() + "\n…"
            result.notes.append(f"The documentation was cut at {MAX_DOC_CHARS} characters; documentation_url "
                                "has all of it.")
        result.documentation = text
    else:
        result.notes.append(f"The documentation is a {ctype.split(';')[0] or 'file'} the tools can't read as "
                            "text; open documentation_url to read it.")


def _doc_text(page: str) -> str:
    """HTML documentation as text, keeping paragraphs, headings, list items and table rows on their own lines."""
    page = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", page)
    page = re.sub(r"(?i)<li\b[^>]*>", "\n- ", page)
    page = re.sub(r"(?i)<(br|/p|/h[1-6]|/tr|/div|/ul|/ol|/dt|/dd|/pre)\b[^>]*>", "\n", page)
    page = re.sub(r"(?i)</t[dh]>", "\t", page)
    page = html.unescape(re.sub(r"(?s)<[^>]+>", "", page))
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in page.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
