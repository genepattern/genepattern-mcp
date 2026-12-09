"""list_jobs, get_job and read_job_output: the user's jobs and their results.

Results stay small: lists are capped, previews and windows are capped and say when they were cut,
binary files are never read, and nothing here is logged."""
import asyncio
import base64
import io
import os
import time
import warnings
from typing import Annotated, Dict, List, Literal, Optional, Tuple, Union
from urllib.parse import quote

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ImageContent, TextContent
from pydantic import BaseModel, Field

from ..client import GenePatternClient, GenePatternError

MAX_LIST = 100
MAX_OUTPUTS, MAX_CHILDREN = 200, 100            # get_job lists at most these; the rest are counted
SCAN_PAGES, SCAN_PAGE_SIZE = 4, 50       # list_jobs with a status filter looks at the 200 newest jobs
MAX_WAIT_SECONDS = 50
POLL_SECONDS = 3.0
PREVIEW_FILES, PREVIEW_MAX_BYTES, PREVIEW_LINES = 3, 64 * 1024, 10
STDERR_TAIL_LINES, STDERR_MAX_BYTES = 50, 1_000_000
READ_MAX_BYTES = 4_000_000
MAX_LINES, MAX_LINE_CHARS, MAX_TEXT_CHARS = 1000, 2000, 100_000
LOG_NAMES = {"stdout.txt", "stderr.txt", "gp_execution_log.txt"}
BINARY_EXTENSIONS = {
    "zip", "gz", "tgz", "bz2", "xz", "7z", "tar", "bam", "bai", "cram", "crai", "bw", "bigwig", "bb", "pdf",
    "png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp", "xls", "xlsx", "doc", "docx", "ppt", "pptx", "h5",
    "h5ad", "hdf5", "loom", "rds", "rda", "rdata", "pkl", "pickle", "npy", "npz", "jar", "class", "so",
    "bin", "dat", "parquet", "feather", "sqlite", "db", "mat", "fcs", "cel",
}

# Images read_job_output returns as MCP image content, so the assistant can see a plot. Over
# IMAGE_MAX_BYTES (or not a format clients show), the whole image is scaled down, never cropped.
IMAGE_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
IMAGE_CONVERT = {"bmp", "tif", "tiff"}          # sent as PNG
IMAGE_MAX_BYTES = 1_000_000                       # what's returned
IMAGE_MAX_READ = 50_000_000                       # larger image files are link-only
IMAGE_MAX_PIXELS = 200_000_000                    # Pillow's guard against decompression bombs

JobState = Literal["pending", "running", "finished", "failed", "unknown"]


class JobSummary(BaseModel):
    job_id: int
    module: str
    owner: Optional[str] = Field(None, description="the GenePattern user the job belongs to")
    status: JobState
    submitted: Optional[str] = None
    completed: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    outputs: Optional[int] = Field(None, description="number of output files")


class JobList(BaseModel):
    jobs: List[JobSummary]
    page: int
    total_jobs: Optional[int] = Field(None, description="all of this user's jobs that match (without a status filter)")
    more: bool = Field(description="whether there are more matching jobs on later pages")
    note: Optional[str] = None


class OutputFile(BaseModel):
    name: str = Field(description="the file's name in the job (pass it to read_job_output)")
    size: Optional[int] = Field(None, description="bytes")
    kind: Optional[str] = Field(None, description="GenePattern's file kind, usually the format, e.g. gct, txt")
    url: str = Field(description="link to the file (opens for a signed-in user)")


class Preview(BaseModel):
    file: str
    lines: List[str]
    more: bool = Field(description="the file has more lines; read_job_output reads them")
    table: Optional[str] = Field(None, description="for GCT files, the number of rows and columns")


class JobDetail(BaseModel):
    job_id: int
    module: str
    owner: Optional[str] = Field(None, description="the GenePattern user the job belongs to")
    module_version: Optional[str] = None
    status: JobState
    status_message: Optional[str] = None
    submitted: Optional[str] = None
    completed: Optional[str] = None
    cpu_time: Optional[str] = None
    max_memory: Optional[str] = None
    inputs: Dict[str, Union[str, List[str]]] = Field(default_factory=dict, description="parameter values used")
    outputs: List[OutputFile] = Field(default_factory=list, description="result files, including stdout.txt and stderr.txt")
    total_outputs: int = Field(0, description="all of the job's files; more than listed when the list was cut")
    previews: List[Preview] = Field(default_factory=list, description="the first lines of small text outputs")
    stderr_tail: Optional[List[str]] = Field(None, description="for a failed job, the end of stderr.txt")
    children: List[JobSummary] = Field(default_factory=list, description="the steps of a pipeline or batch job")
    total_children: int = Field(0, description="all child jobs; more than listed when the list was cut")
    web_link: str = Field(description="the job's page in the GenePattern web UI")
    notes: List[str] = Field(default_factory=list)


class ImageInfo(BaseModel):
    format: str = Field(description="MIME type of the image returned with this result")
    width: int
    height: int
    original_width: int
    original_height: int
    bytes: int = Field(description="size of the image returned")
    downsampled: bool = Field(description="the whole image was scaled down to fit in about 1 MB")


class FileWindow(BaseModel):
    job_id: int
    file: str
    size: Optional[int] = Field(None, description="bytes")
    url: str
    start_line: int
    lines: List[str] = Field(default_factory=list)
    next_start_line: Optional[int] = Field(None, description="where to continue reading, if there's more")
    total_lines: Optional[int] = Field(None, description="lines in the file, when the whole file was read")
    table: Optional[str] = None
    image: Optional[ImageInfo] = Field(None, description="set when the file is an image, returned as image content")
    notes: List[str] = Field(default_factory=list)


# ---- reading GenePattern's job JSON

def job_state(status: Optional[dict]) -> JobState:
    if not isinstance(status, dict) or not status:
        return "unknown"
    if status.get("isPending"):
        return "pending"
    if not status.get("isFinished"):
        return "running"
    return "failed" if status.get("hasError") else "finished"


def _tags(job: dict) -> List[str]:
    out = []
    for t in job.get("tags") or []:
        while isinstance(t, dict):
            t = t.get("tag")
        if isinstance(t, str) and t:
            out.append(t)
    return out


def _version(lsid: str) -> Optional[str]:
    parts = (lsid or "").split(":")
    return parts[5] if len(parts) >= 6 and parts[5] else None


def _summary(job: dict) -> JobSummary:
    return JobSummary(job_id=int(job["jobId"]), module=job.get("taskName") or "?", owner=job.get("userId"),
                      status=job_state(job.get("status")),
                      submitted=job.get("dateSubmitted"), completed=job.get("dateCompleted"), tags=_tags(job),
                      outputs=job.get("numOutputFiles"))


def _files(job: dict) -> List[dict]:
    """Output files then logs, each {name, size, kind}."""
    files = []
    for f in (job.get("outputFiles") or []) + (job.get("logFiles") or []):
        if not isinstance(f, dict):
            continue
        name = f.get("path") or (f.get("link") or {}).get("name")
        if name:
            kinds = f.get("kind") or []
            files.append({"name": name, "size": f.get("fileLength"), "kind": kinds[0] if kinds else None})
    return files


def _listed(files: List[dict]) -> List[dict]:
    """At most MAX_OUTPUTS files, always including stdout.txt, stderr.txt and the execution log."""
    logs = [f for f in files if f["name"] in LOG_NAMES]
    return [f for f in files if f["name"] not in LOG_NAMES][:MAX_OUTPUTS - len(logs)] + logs


def _inputs(job: dict, base: str) -> Dict[str, Union[str, List[str]]]:
    inputs: Dict[str, Union[str, List[str]]] = {}
    for entry in job.get("inputParams") or []:
        for k, v in (entry.items() if isinstance(entry, dict) else ()):
            v = "" if v is None else str(v)
            if v.startswith("<GenePatternURL>"):   # how GenePattern stores files on itself
                v = base + "/" + v[len("<GenePatternURL>"):]
            if v == f"{job.get('jobId')}/{k}":
                continue  # GenePattern lists each output file among the parameters, as "<job>/<file>"
            if k in inputs:
                prev = inputs[k]
                inputs[k] = (prev if isinstance(prev, list) else [prev]) + [v]
            else:
                inputs[k] = v
    return inputs


def _extension(name: str) -> str:
    return os.path.splitext(name.lower())[1].lstrip(".")


def _is_binary(name: str, data: bytes = b"") -> bool:
    return _extension(name) in BINARY_EXTENSIONS or b"\x00" in data[:8192]


def _gct_shape(lines: List[str]) -> Optional[str]:
    if len(lines) >= 2 and lines[0].strip().startswith("#1.2"):
        dims = lines[1].split("\t")
        if len(dims) >= 2 and dims[0].strip().isdigit() and dims[1].strip().isdigit():
            return f"GCT: {dims[0].strip()} rows (features) x {dims[1].strip()} columns (samples)"
    return None


def _lines(data: bytes, complete: bool) -> List[str]:
    lines = data.decode("utf-8", "replace").splitlines()
    if not complete and lines and not data.endswith((b"\n", b"\r")):
        lines = lines[:-1]  # the last line was cut off
    return lines


def _cut(line: str) -> str:
    return line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + " …"


def register(registry, gp: GenePatternClient):
    base = gp.settings.genepattern_url

    def file_url(job_id: int, name: str) -> str:
        return f"{base}/jobResults/{job_id}/{quote(name, safe='/')}"

    async def list_jobs(status: Literal["any", "active", "finished", "failed"] = "any", module: Optional[str] = None,
                        tag: Optional[str] = None, user: Optional[str] = None, limit: int = 20,
                        page: int = 1) -> JobList:
        """GenePattern jobs, newest first: job ID, module, owner, status (pending, running, finished,
        failed), submitted and completed times, tags and number of outputs. By default the signed-in
        user's own jobs. Filter by module name, tag, or status ("active" means pending or running). Use
        page for older jobs. Admins only: user lists another user's jobs (their GenePattern user ID), and
        user "*" lists every user's jobs; leave it out for your own."""
        limit = max(1, min(limit, MAX_LIST))
        page = max(1, page)
        search = {"module": module, "tag": tag}
        user = (user or "").strip()
        if user:
            if (user == "*" or user != await gp.current_user_cached()) and not await gp.is_admin_cached():
                raise GenePatternError("Only GenePattern admins can list other users' jobs; leave out user to "
                                       "list your own.")
            if user == "*":
                search["all_users"] = True
            else:   # always sent, even for yourself, so a new login can't silently change whose jobs these are
                search["user_id"] = user
        if status == "any":
            data = await gp.search_jobs(page=page, page_size=limit, **search)
            nav = data.get("nav") or {}
            jobs = [_summary(j) for j in data["items"] if isinstance(j, dict) and "jobId" in j]
            return JobList(jobs=jobs, page=page, total_jobs=nav.get("numItems"),
                           more=page < (nav.get("numPages") or page))
        wanted = {"active": ("pending", "running"), "finished": ("finished",), "failed": ("failed",)}[status]
        matches, scanned, more_to_scan = [], 0, False
        for p in range(1, SCAN_PAGES + 1):
            data = await gp.search_jobs(page=p, page_size=SCAN_PAGE_SIZE, **search)
            items = [j for j in data["items"] if isinstance(j, dict) and "jobId" in j]
            scanned += len(items)
            matches += [s for s in map(_summary, items) if s.status in wanted]
            more_to_scan = p < ((data.get("nav") or {}).get("numPages") or p)
            if not more_to_scan:
                break
        start = (page - 1) * limit
        note = (f"Looked at the {scanned} newest jobs; older {status} jobs aren't listed. List with status \"any\" "
                "and page to see older jobs.") if more_to_scan else None
        return JobList(jobs=matches[start:start + limit], page=page, more=len(matches) > start + limit, note=note)

    async def get_job(job_id: int, wait_seconds: int = 0, preview: bool = True, ctx: Context = None) -> JobDetail:
        """A GenePattern job's status and, once it has finished, its results: the parameter values used,
        each output file (name, size, kind, link), the first lines of small text outputs (preview), and
        for a failed job the end of stderr.txt. For pipelines and batch jobs, the child jobs. With
        wait_seconds (at most 50), waits for the job to finish first; for long jobs, report the job ID
        and check back later instead of waiting repeatedly."""
        job_id = _check_id(job_id)
        wait_seconds = max(0, min(wait_seconds, MAX_WAIT_SECONDS))
        if wait_seconds:
            await _wait(gp, str(job_id), wait_seconds, ctx)
        job = await gp.get_job(str(job_id))
        status = job.get("status") or {}
        files = _files(job)
        result = JobDetail(
            job_id=job_id, module=job.get("taskName") or "?", owner=job.get("userId"),
            module_version=_version(job.get("taskLsid") or ""),
            status=job_state(status), status_message=status.get("statusMessage") or None,
            submitted=job.get("dateSubmitted"), completed=job.get("dateCompleted"),
            cpu_time=status.get("cpuTime"), max_memory=status.get("maxMemory"),
            inputs=_inputs(job, base),
            outputs=[OutputFile(name=f["name"], size=f["size"], kind=f["kind"], url=file_url(job_id, f["name"]))
                     for f in _listed(files)],
            total_outputs=len(files),
            web_link=f"{base}/pages/index.jsf?jobid={job_id}",
        )
        if len(files) > len(result.outputs):
            result.notes.append(f"Listed {len(result.outputs)} of the job's {len(files)} files; web_link shows them "
                                "all, and read_job_output reads any of them by name.")
        children = (job.get("children") or {}).get("items") if isinstance(job.get("children"), dict) else None
        kids = [c for c in children or [] if isinstance(c, dict) and "jobId" in c and str(c["jobId"]) != str(job_id)]
        result.children = [_summary(c) for c in kids[:MAX_CHILDREN]]
        result.total_children = len(kids)
        if len(kids) > MAX_CHILDREN:
            result.notes.append(f"Listed {MAX_CHILDREN} of the job's {len(kids)} child jobs; web_link shows them all.")
        if result.status == "failed" and any(f["name"] == "stderr.txt" for f in files):
            result.stderr_tail = await _stderr_tail(gp, str(job_id), result)
        if preview and result.status in ("finished", "failed"):
            await _previews(gp, str(job_id), files, result)
        if result.status in ("pending", "running"):
            result.notes.append("The job hasn't finished. Check again later with get_job (wait_seconds waits up to 50 s).")
        return result

    async def read_job_output(job_id: int, file: str, start_line: int = 1,
                              max_lines: int = 200) -> Annotated[CallToolResult, FileWindow]:
        """Read lines of a text result file of a GenePattern job (or its stdout.txt, stderr.txt or
        gp_execution_log.txt), starting at start_line (the first line is 1), at most max_lines (up to 1000).
        Says where to continue if there's more. Reads only the first 4 MB of a text file. An image (PNG,
        JPEG, GIF, WebP, TIFF, BMP) is returned as an image you can look at, scaled down as a whole if
        it's over about 1 MB. Other binary files (PDF, ZIP, BAM, ...) aren't read: it returns the link."""
        job_id = _check_id(job_id)
        start_line = max(1, start_line)
        max_lines = max(1, min(max_lines, MAX_LINES))
        job = await gp.get_job(str(job_id))
        files = _files(job)
        f = _find_file(files, file)
        if f is None:
            names = ", ".join(x["name"] for x in files[:50]) or "none"
            more = f" (and {len(files) - 50} more; get_job lists them)" if len(files) > 50 else ""
            raise GenePatternError(f"Job {job_id} has no file {file}. Its files: {names}{more}.")
        window = FileWindow(job_id=job_id, file=f["name"], size=f["size"], url=file_url(job_id, f["name"]),
                            start_line=start_line)
        ext = _extension(f["name"])
        if ext in IMAGE_MIME or ext in IMAGE_CONVERT:
            return await _image(gp, str(job_id), f, window)
        if _is_binary(f["name"]):
            window.notes.append("This isn't a text file, so it isn't read here; open url to see it.")
            return window
        content = await gp.read_job_file(str(job_id), f["name"], READ_MAX_BYTES)
        if _is_binary(f["name"], content.data):
            window.notes.append("This isn't a text file, so it isn't read here; open url to see it.")
            return window
        lines = _lines(content.data, content.complete)
        if content.complete:
            window.total_lines = len(lines)
        window.table = _gct_shape(lines)
        if start_line > len(lines):
            window.notes.append(
                f"The file has {len(lines)} lines." if content.complete else
                f"Line {start_line} is past the first {READ_MAX_BYTES // 1_000_000} MB of the file, which is all "
                "this tool reads; open url to download the whole file.")
            return window
        chars = 0
        for i, line in enumerate(lines[start_line - 1:start_line - 1 + max_lines]):
            line = _cut(line)
            if chars + len(line) > MAX_TEXT_CHARS and window.lines:
                window.notes.append("Stopped early to keep the answer short.")
                break
            window.lines.append(line)
            chars += len(line) + 1
        end = start_line + len(window.lines)
        if end <= len(lines):
            window.next_start_line = end
        elif not content.complete:
            window.notes.append(f"This tool reads only the first {READ_MAX_BYTES // 1_000_000} MB of a file; "
                                "open url to download the whole file.")
        return window

    registry.add("read", list_jobs)
    registry.add("read", get_job)
    registry.add("read", read_job_output)


async def _image(gp: GenePatternClient, job_id: str, f: dict, window: FileWindow):
    if isinstance(f["size"], int) and f["size"] > IMAGE_MAX_READ:
        window.notes.append(f"This image is over {IMAGE_MAX_READ // 1_000_000} MB, so it isn't read here; "
                            "open url to see it.")
        return window
    content = await gp.read_job_file(job_id, f["name"], IMAGE_MAX_READ)
    if not content.complete:
        window.notes.append(f"This image is over {IMAGE_MAX_READ // 1_000_000} MB, so it isn't read here; "
                            "open url to see it.")
        return window
    try:
        data, mime, info = await asyncio.to_thread(prepare_image, content.data, _extension(f["name"]))
    except ImageTooLarge as e:
        window.notes.append(f"This image is too large ({e} pixels) to scale down here; open url to see it.")
        return window
    except Exception as e:  # a damaged or unusual file: say so, and give the link
        window.notes.append(f"Couldn't read this as an image ({type(e).__name__}); open url to see it.")
        return window
    window.image = info
    if info.downsampled:
        window.notes.append(f"Scaled down from {info.original_width}x{info.original_height} to "
                            f"{info.width}x{info.height} to fit in about 1 MB; url has the full-size image.")
    return CallToolResult(
        content=[TextContent(type="text", text=window.model_dump_json()),
                 ImageContent(type="image", data=base64.b64encode(data).decode(), mimeType=mime)],
        structuredContent=window.model_dump(mode="json"))


class ImageTooLarge(Exception):
    """More pixels than IMAGE_MAX_PIXELS: not decoded at all."""


def prepare_image(data: bytes, ext: str, limit: Optional[int] = None) -> Tuple[bytes, str, ImageInfo]:
    """The image to return, at most `limit` bytes: the file itself when it's small enough and in a format
    clients show; otherwise the whole image re-encoded, scaled down step by step until it fits."""
    from PIL import Image
    limit = limit or IMAGE_MAX_BYTES
    Image.MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            opened = Image.open(io.BytesIO(data))   # reads only the header
    except Image.DecompressionBombError:            # over twice the limit: Pillow refuses it outright
        raise ImageTooLarge(f"over {IMAGE_MAX_PIXELS:,}")
    with opened as im:
        ow, oh = im.size
        if ow * oh > IMAGE_MAX_PIXELS:     # Pillow only warns up to twice its limit: check before decoding
            raise ImageTooLarge(f"{ow}x{oh}")
        im.load()                     # the first frame of an animation
        if ext in IMAGE_MIME and len(data) <= limit:
            return data, IMAGE_MIME[ext], ImageInfo(format=IMAGE_MIME[ext], width=ow, height=oh, original_width=ow,
                                                    original_height=oh, bytes=len(data), downsampled=False)
        fmt = {"jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}.get(ext, "PNG")
        if fmt == "JPEG":
            img = im.convert("RGB")
        elif im.mode in ("RGB", "RGBA", "L", "LA"):
            img = im.copy()
        elif im.mode == "F" or im.mode.startswith("I"):
            img = _to_8bit(im)        # 16-bit, 32-bit and float grayscale: stretched, not clipped
        else:                         # palette and 1-bit images: to 8-bit, so scaling is smooth
            alpha = "A" in im.getbands() or "transparency" in im.info
            img = im.convert("RGBA" if alpha else "RGB")
    mime = {"JPEG": "image/jpeg", "WEBP": "image/webp", "PNG": "image/png"}[fmt]
    scale = 1.0
    for _ in range(20):
        w, h = max(1, round(ow * scale)), max(1, round(oh * scale))
        frame = img if (w, h) == (ow, oh) else img.resize((w, h), Image.LANCZOS)
        buf = io.BytesIO()
        frame.save(buf, fmt, **({"quality": 85} if fmt in ("JPEG", "WEBP") else {"optimize": True}))
        out = buf.getvalue()
        if len(out) <= limit:
            return out, mime, ImageInfo(format=mime, width=w, height=h, original_width=ow, original_height=oh,
                                        bytes=len(out), downsampled=(w, h) != (ow, oh))
        # encoded size grows roughly with the pixel count
        scale *= min(0.9, max(0.3, (limit / len(out)) ** 0.5 * 0.95))
    raise ValueError("could not make the image small enough")


def _to_8bit(im):
    """A 16-bit, 32-bit or float grayscale image as 8-bit grayscale, with its own range stretched over 0-255.
    Converting directly would clip (every 16-bit value over 255 turns white), erasing the image."""
    from PIL import Image
    f = (im.convert("I") if im.mode.startswith("I;") else im).convert("F")
    low, high = f.getextrema()
    scale = 255.0 / (high - low) if high > low else 0.0
    return f.point(lambda v: v * scale - low * scale).convert("L", dither=Image.Dither.NONE)


def _check_id(job_id) -> int:
    try:
        job_id = int(job_id)
    except (TypeError, ValueError):
        job_id = -1
    if job_id < 0:   # a new server's first job is 0
        raise GenePatternError("A job ID is a whole number, as list_jobs shows.")
    return job_id


def _find_file(files: List[dict], name: str) -> Optional[dict]:
    name = name.strip()
    for test in (lambda f: f["name"] == name,
                 lambda f: f["name"].lower() == name.lower(),
                 lambda f: os.path.basename(f["name"]).lower() == os.path.basename(name).lower()):
        found = [f for f in files if test(f)]
        if len(found) == 1:
            return found[0]
    return None


async def _wait(gp: GenePatternClient, job_id: str, seconds: int, ctx: Optional[Context]):
    start = time.monotonic()
    while True:
        remaining = seconds - (time.monotonic() - start)
        if remaining <= 0:
            return
        try:   # each status check gets only the time that's left
            status = await asyncio.wait_for(gp.job_status(job_id), timeout=remaining)
        except asyncio.TimeoutError:
            return
        if status.get("isFinished"):
            return
        elapsed = time.monotonic() - start
        if elapsed >= seconds:
            return
        if ctx is not None:
            try:
                await ctx.report_progress(elapsed, seconds, f"job {job_id} is {job_state(status)}")
            except Exception:  # progress is a courtesy; never fail the call over it
                pass
        await asyncio.sleep(min(POLL_SECONDS, seconds - elapsed))


async def _stderr_tail(gp: GenePatternClient, job_id: str, result: JobDetail) -> Optional[List[str]]:
    try:
        content = await gp.read_job_file(job_id, "stderr.txt", STDERR_MAX_BYTES)
    except GenePatternError as e:
        result.notes.append(f"Couldn't read stderr.txt: {e}")
        return None
    lines = _lines(content.data, content.complete)
    if not content.complete:
        result.notes.append("stderr.txt is large; stderr_tail is from its first MB. read_job_output reads more.")
    return [_cut(line) for line in lines[-STDERR_TAIL_LINES:]]


async def _previews(gp: GenePatternClient, job_id: str, files: List[dict], result: JobDetail):
    candidates = [f for f in files if f["name"] not in LOG_NAMES and not _is_binary(f["name"])
                  and isinstance(f["size"], int) and 0 < f["size"] <= PREVIEW_MAX_BYTES]
    for f in candidates[:PREVIEW_FILES]:
        try:
            content = await gp.read_job_file(job_id, f["name"], PREVIEW_MAX_BYTES)
        except GenePatternError as e:
            result.notes.append(f"Couldn't preview {f['name']}: {e}")
            continue
        if _is_binary(f["name"], content.data):
            continue
        lines = _lines(content.data, content.complete)
        result.previews.append(Preview(file=f["name"], lines=[_cut(x) for x in lines[:PREVIEW_LINES]],
                                       more=len(lines) > PREVIEW_LINES or not content.complete,
                                       table=_gct_shape(lines)))
    if len(candidates) > PREVIEW_FILES:
        result.notes.append(f"Previewed {PREVIEW_FILES} of {len(candidates)} small text outputs; "
                            "read_job_output reads the others.")
