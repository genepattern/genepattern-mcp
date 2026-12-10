"""
The 2.0 tools (find_modules, describe_module, list_jobs, get_job, read_job_output), run in-process
through an MCP client session against a fake GenePattern (an httpx mock transport). The fake's JSON
follows what b444's REST API returns (TasksResource, JobsResource, GetPipelineJobLegacy).
"""
import asyncio
import base64
import io
import json
import os
import sys
import tempfile
import time
import unittest
import unittest.mock
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from PIL import Image
from mcp.shared.memory import create_connected_server_and_client_session

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genepattern_mcp.app import create_server  # noqa: E402
from genepattern_mcp.auth import TokenAuth  # noqa: E402
from genepattern_mcp.client import GenePatternClient  # noqa: E402
from genepattern_mcp.settings import Settings  # noqa: E402
from genepattern_mcp import folders as folders_module  # noqa: E402
from genepattern_mcp.tools import files as files_module  # noqa: E402

# Settings read saved upload folders from ~/.genepattern/upload-folders by default: not in these tests
folders_module.DEFAULT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-such-dir", "upload-folders")
from genepattern_mcp.tools import jobs as jobs_module  # noqa: E402
from genepattern_mcp.tools import modules as modules_module  # noqa: E402

GP = "https://gp.example.org/gp"
TOKEN = "tok-7b1e"
TOKEN_BOB = "tok-b0b2"
LSID = "urn:lsid:broad.mit.edu:cancer.software.genepattern.module.analysis:00020:5"


def tag(name):
    return {"id": 1, "user_id": "alice", "date_added": "2026-01-01", "tag": name, "is_public": False}


MODULES = [
    {"lsid": LSID, "name": "PreprocessDataset", "version": "5", "description": "Preprocessing options on a dataset",
     "documentation": "/gp/getTaskDoc.jsp?name=" + LSID, "categories": ["preprocess & utilities"], "suites": [],
     "tags": [tag("normalize")]},
    {"lsid": "urn:lsid:x:m:00081:13", "name": "ComparativeMarkerSelection", "version": "13",
     "description": "Computes significance values for features", "categories": ["gene list selection"],
     "suites": [], "tags": []},
    {"lsid": "urn:lsid:x:m:00300:2", "name": "Preprocess.Pipeline", "version": "2",
     "description": "Preprocess, then select markers", "categories": ["pipeline"], "suites": [], "tags": []},
    {"lsid": "urn:lsid:x:m:00400:1", "name": "Licensed", "version": "1", "description": "Needs a license",
     "categories": ["clustering"], "suites": [], "tags": []},
]


def param(name, description, optional="", default="", ptype="java.lang.String", TYPE="TEXT", fmt="",
          num="", choice=None):
    attrs = {"name": name, "optional": optional, "default_value": default, "type": ptype, "TYPE": TYPE,
             "MODE": "IN" if TYPE == "FILE" else "", "fileFormat": fmt, "prefix_when_specified": ""}
    if num:
        attrs["numValues"] = num
    entry = {"attributes": attrs, "description": description}
    if choice:
        entry["choiceInfo"] = choice
    return {name: entry}


PREPROCESS = {
    "href": GP + "/rest/v1/tasks/" + LSID, "name": "PreprocessDataset", "version": "5", "lsid": LSID,
    "description": "Preprocessing options on a dataset", "documentation": "/gp/getTaskDoc.jsp?name=" + LSID,
    "author": "Joshua Gould", "quality": "production", "taskType": "Preprocess & Utilities",
    "categories": ["Preprocess & Utilities"], "file_formats": "gct;res",
    "eulaInfo": {"currentTaskName": "PreprocessDataset", "currentLsid": LSID, "pendingEulas": []},
    "params": [
        param("input.filename", "input data file", TYPE="FILE", ptype="java.io.File", fmt="gct;res;Dataset", num="1"),
        param("threshold.and.filter", "whether to threshold", default="1", choice={
            "status": {"flag": "OK", "message": ""}, "choiceAllowCustomValue": False,
            "choices": [{"value": "0", "label": "no"}, {"value": "1", "label": "yes"}]}),
        param("floor", "value for floor threshold", default="20", ptype="java.lang.Integer"),
        param("annotation", "a GTF file", optional="on", TYPE="FILE", ptype="java.io.File", choice={
            "choiceDir": "https://data.example.org/gtf/", "choiceAllowCustomValue": "true",
            "choices": [{"value": "", "label": ""}] + [
                {"value": f"https://data.example.org/gtf/g{i}.gtf", "label": f"g{i}.gtf"} for i in range(60)]}),
        param("extra", "more inputs", optional="on", TYPE="FILE", ptype="java.io.File", num="0+"),
        param("pair", "exactly two files", TYPE="FILE", ptype="java.io.File", num="2"),
    ],
    "config": {"job.memory.default": "2 Gb", "job.inputParams": [   # the server's job options
        param("job.memory", "memory for the job", optional="on", default="2 Gb", choice={
            "choiceAllowCustomValue": "false",
            "choices": [{"value": "2 Gb", "label": "2 Gb"}, {"value": "8 Gb", "label": "8 Gb"}]}),
        param("job.queue", "the queue", optional="on"),
    ]},
}
PIPELINE = {"name": "Preprocess.Pipeline", "version": "2", "lsid": "urn:lsid:x:m:00300:2", "description": "",
            "documentation": "", "taskType": "pipeline", "categories": ["pipeline"], "params": [],
            "eulaInfo": {"pendingEulas": []},
            "children": [{"name": "PreprocessDataset", "version": "5", "lsid": LSID, "params": []},
                         {"NOT_FOUND": True, "name": "Gone", "lsid": "urn:lsid:x:m:9:1", "version": "1"}]}
CMS = {"name": "ComparativeMarkerSelection", "version": "13", "lsid": "urn:lsid:x:m:00081:13", "params": [],
       "documentation": "", "eulaInfo": {"pendingEulas": []}}   # documentation is empty with only a documentationUrl
LICENSED = {"name": "Licensed", "version": "1", "lsid": "urn:lsid:x:m:00400:1", "params": [],
            "eulaInfo": {"pendingEulas": [{"content": "terms"}]}}


def outfile(job, path, size, kind):
    return {"link": {"href": f"http://internal-host:8080/gp/jobResults/{job}/{path}", "name": path},
            "fileLength": size, "lastModified": "2026-12-01T10:00:00Z", "path": path, "kind": [kind]}


GCT = "#1.2\n3\t2\nName\tDescription\tA\tB\ng1\tna\t1\t2\ng2\tna\t3\t4\ng3\tna\t5\t6\n"
BIG = "".join(f"line {i}\n" for i in range(1, 5001))


def image_bytes(img, fmt, **kw):
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def big_noisy_image():
    """1600x1200 of random pixels (so PNG can't compress it: about 5.8 MB), with a solid red block in the
    top-left corner and a solid blue block in the bottom-right, to show a scaled-down copy is the whole image."""
    img = Image.frombytes("RGB", (1600, 1200), os.urandom(1600 * 1200 * 3))
    img.paste((255, 0, 0), (0, 0, 400, 300))
    img.paste((0, 0, 255), (1200, 900, 1600, 1200))
    return img


def sixteen_bit_scan():
    """A 16-bit grayscale TIFF: left half 1000, right half 30000 (both over 255, so clipping would make
    the whole image white)."""
    img = Image.new("I;16", (64, 48), 1000)
    img.paste(30000, (32, 0, 64, 48))
    return img


SMALL_PNG = image_bytes(Image.new("RGB", (120, 80), (10, 200, 30)), "PNG")
BIG_IMAGE = big_noisy_image()
FILES = {
    "users/alice/data/all_aml.gct": "#1.2\n", "users/alice/data/all_aml.cls": "2 2 1\n",
    "101/out.gct": GCT, "101/stdout.txt": "done\n", "101/stderr.txt": "", "101/broken.png": "\x89PNG\x00",
    "101/big.txt": BIG, "101/sub dir/notes.txt": "in a folder\n", "101/data.zip": "PK\x03\x04",
    "101/plot.png": SMALL_PNG, "101/heatmap.png": image_bytes(BIG_IMAGE, "PNG"),
    "101/photo.jpg": image_bytes(BIG_IMAGE, "JPEG", quality=95),
    "101/scan.tif": image_bytes(sixteen_bit_scan(), "TIFF"),
    "102/stderr.txt": "".join(f"err {i}\n" for i in range(1, 81)) + "Error: input.filename not found\n",
}


def job(job_id, status, files=(), inputs=(), tags=(), children=None, module="PreprocessDataset", lsid=LSID,
        owner="alice"):
    j = {"jobId": str(job_id), "taskName": module, "taskLsid": lsid, "userId": owner,
         "dateSubmitted": "2026-12-01T09:00:00Z", "numOutputFiles": len(files),
         "outputFiles": [outfile(job_id, p, len(FILES.get(f"{job_id}/{p}", "")), k) for p, k in files],
         "logFiles": [outfile(job_id, "gp_execution_log.txt", 100, "txt")],
         "status": {"isFinished": status in ("finished", "failed"), "hasError": status == "failed",
                    "isPending": status == "pending", "statusFlag": "DONE", "statusMessage": status,
                    "cpuTime": "1 sec", "maxMemory": "100 MB"},
         "tags": [{"id": 3, "user_id": "alice", "date_tagged": "x", "tag": tag(t)} for t in tags],
         "inputParams": [{k: v} for k, v in inputs]}
    if status in ("finished", "failed"):
        j["dateCompleted"] = "2026-12-01T09:05:00Z"
    if children is not None:
        j["children"] = {"href": "x", "items": children}
    return j


JOBS = {
    101: job(101, "finished", [("out.gct", "gct"), ("stdout.txt", "txt"), ("stderr.txt", "txt"),
                               ("plot.png", "png"), ("big.txt", "txt"), ("sub dir/notes.txt", "txt"),
                               ("broken.png", "png"), ("data.zip", "zip"), ("heatmap.png", "png"),
                               ("photo.jpg", "jpg"), ("scan.tif", "tif")],
             inputs=[("input.filename", "https://x/all_aml.gct"), ("floor", "20"), ("extra", "a.gct"),
                     ("extra", "b.gct"), ("out.gct", "101/out.gct"), ("pair", "<GenePatternURL>users/alice/a.gct")],
             tags=["paper"]),   # b444 lists outputs too
    102: job(102, "failed", [("stderr.txt", "txt")]),
    103: job(103, "running"),
    104: job(104, "pending", module="Preprocess.Pipeline", lsid="urn:lsid:x:m:00300:2",
             children=[job(105, "finished"), job(106, "running")]),
}
JOBS[200] = job(200, "failed", [("stderr.txt", "txt")], owner="bob")
JOBS[201] = job(201, "finished", owner="bob", tags=["paper"])
FILES["200/stderr.txt"] = "bob's error\n"
TINY_WEBP = image_bytes(Image.new("RGB", (8, 8), (1, 2, 3)), "WEBP")
FILES.update({"50/a.webp": TINY_WEBP, "50/b.webp": TINY_WEBP, "50/c.webp": TINY_WEBP, "50/result.txt": "the result\n"})
JOBS[50] = job(50, "finished", [("a.webp", "webp"), ("b.webp", "webp"), ("c.webp", "webp"), ("result.txt", "txt")])
JOBS[51] = job(51, "finished", [(f"part{i:03}.txt", "txt") for i in range(250)] + [("stdout.txt", "txt")],
                children=[job(1000 + i, "finished") for i in range(120)])
for i in range(107, 140):
    JOBS[i] = job(i, "finished", module="ComparativeMarkerSelection")


class FakeGP:
    def __init__(self):
        self.seen = []           # (method, url, authorization)
        self.running = {103}     # jobs still running; finish_after makes them finish
        self.status_calls = 0
        self.finish_after = None
        self.admin = False
        self.tokens = {TOKEN: "alice", TOKEN_BOB: "bob"}   # the tokens GenePattern accepts, and whose they are
        self.status_delay = 0.0  # seconds status.json takes to answer
        self.submitted = []      # bodies of POST /v1/jobs
        self.submit_refusal = None   # a 403 message for POST /v1/jobs
        self.terminated = []
        self.submit_timeout = False  # the job starts, but the answer never arrives
        self.status_error = False    # status.json fails
        self.new_jobs = {}       # jobs started during the test
        self.uploaded = {}       # Files tab path -> bytes, from PUT /v1/data/upload/<path>
        self.upload_headers = []
        self.upload_error = None     # a 500 message for uploads
        self.expire_on_upload = None     # a token that expires when it's used for an upload

    async def async_handler(self, request: httpx.Request) -> httpx.Response:
        if self.status_delay and request.url.path.endswith("/status.json"):
            await asyncio.sleep(self.status_delay)
        return self.handler(request)

    def handler(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization")
        self.seen.append((request.method, str(request.url), auth))
        me = self.tokens.get((auth or "")[len("Bearer "):]) if (auth or "").startswith("Bearer ") else None
        if me is None:
            return httpx.Response(401, text="<html>401</html>", headers={"Content-Type": "text/html"})
        url = urlparse(str(request.url))
        path, q = unquote(url.path), parse_qs(url.query)
        if path == "/gp/rest/v1/config/user":
            return httpx.Response(200, json={"result": me})
        if request.method == "POST" and path == "/gp/rest/v1/jobs":
            if self.submit_refusal:
                return httpx.Response(403, text=self.submit_refusal)
            body = json.loads(request.content)
            self.submitted.append(body)
            job_id = 500 + len(self.submitted) - 1
            self.new_jobs[job_id] = job(job_id, "running", owner=me)
            if self.submit_timeout:
                raise httpx.ReadTimeout("no answer", request=request)
            return httpx.Response(201, json={"jobId": str(job_id), "jobUri": f"{GP}/rest/v1/jobs/{job_id}"})
        if request.method == "DELETE" and path.endswith("/terminate"):
            self.terminated.append(int(path.split("/")[5]))
            return httpx.Response(200, text="Terminated Job: " + path.split("/")[5])
        if request.method == "PUT" and path.startswith("/gp/rest/v1/data/upload/"):   # DataResource.putFile
            if "Content-Length" not in request.headers:
                return httpx.Response(411)
            self.upload_headers.append(dict(request.headers))
            if self.expire_on_upload and auth == f"Bearer {self.expire_on_upload}":
                del self.tokens[self.expire_on_upload]
                return httpx.Response(401, text="<html>401</html>", headers={"Content-Type": "text/html"})
            if self.upload_error:
                return httpx.Response(500, text=self.upload_error)
            name = path[len("/gp/rest/v1/data/upload/"):]
            self.uploaded[name] = request.content
            location = f"{GP}/users/{me}/{name}"
            return httpx.Response(201, text=location, headers={"Location": location})
        if path.startswith("/gp/users/"):
            key = path[len("/gp/"):]
            if key.startswith(f"users/{me}/") and key[len(f"users/{me}/"):] in self.uploaded:
                return httpx.Response(200, content=self.uploaded[key[len(f"users/{me}/"):]])
            if key not in FILES:
                return httpx.Response(404, text="<html>no such file</html>", headers={"Content-Type": "text/html"})
            return httpx.Response(200, content=FILES[key].encode(), headers={"Content-Type": "text/plain"})
        if path == "/gp/rest/v1/config/admin":
            return httpx.Response(200, json={"result": self.admin})
        if path == "/gp/rest/v1/tasks/all.json":
            return httpx.Response(200, json={"all_modules": MODULES, "all_categories": [], "all_suites": []})
        if path.startswith("/gp/rest/v1/tasks/"):
            name = path[len("/gp/rest/v1/tasks/"):]
            for d in (PREPROCESS, PIPELINE, LICENSED, CMS):
                if name in (d["name"], d["lsid"]):
                    return httpx.Response(200, json=d)
            return httpx.Response(404, text="No task with task id: " + name)
        if path == "/gp/rest/v1/jobs":
            if q.get("userId", [me])[0] != me and not self.admin:
                return httpx.Response(500, text="Error in job search")   # GenePattern refuses it
            if not q.get("userId") and not self.admin:
                q["userId"] = [me]
            items = sorted((j for j in JOBS.values()
                            if (not q.get("userId") or j["userId"] == q["userId"][0])
                            and (not q.get("module") or j["taskName"] == q["module"][0])
                            and (not q.get("tag") or any(t["tag"]["tag"] == q["tag"][0] for t in j["tags"]))),
                           key=lambda j: -int(j["jobId"]))
            page, size = int(q.get("page", ["1"])[0]), int(q.get("pageSize", ["20"])[0])
            pages = max(1, -(-len(items) // size))
            return httpx.Response(200, json={"items": items[(page - 1) * size:page * size],
                                             "nav": {"page": page, "numPages": pages, "numItems": len(items)}})
        parts = path.split("/")
        if path.startswith("/gp/rest/v1/jobs/") and parts[5].isdigit():
            j = JOBS.get(int(parts[5])) or self.new_jobs.get(int(parts[5]))
            if j is None:
                return httpx.Response(404, text="job not found")
            if j["userId"] != me and not self.admin:
                return httpx.Response(403, text="User does not have permission to view job")
            if path.endswith("/status.json"):
                if self.status_error:
                    return httpx.Response(500, text="database unavailable")
                self.status_calls += 1
                if self.finish_after and self.status_calls >= self.finish_after:
                    self.running.discard(int(parts[5]))
                return httpx.Response(200, json=self._job(j)["status"])
            return httpx.Response(200, json=self._job(j))
        if path.startswith("/gp/jobResults/"):
            key = path[len("/gp/jobResults/"):]
            if key not in FILES:
                return httpx.Response(404, text="<html>no such file</html>", headers={"Content-Type": "text/html"})
            data = FILES[key] if isinstance(FILES[key], bytes) else FILES[key].encode("latin-1")
            return httpx.Response(200, content=data, headers={"Content-Type": "text/plain",
                                                              "Content-Length": str(len(data))})
        if path.startswith("/gp/module/doc/"):    # ModuleDocServlet
            lsid = path[len("/gp/module/doc/"):]
            if lsid == LSID:        # a doc file installed with the module
                return httpx.Response(200, text="<html><head><title>t</title></head><body><h1>PreprocessDataset</h1>"
                                      "<p>Filters &amp; thresholds.</p><ul><li>one</li><li>two</li></ul></body></html>",
                                      headers={"Content-Type": "text/html"})
            if lsid == "urn:lsid:x:m:00081:13":   # documentationUrl in the manifest
                return httpx.Response(302, headers={"Location": "https://docs.example.org/cms/v13/"})
            if lsid == "urn:lsid:x:m:00300:2":    # a PDF
                return httpx.Response(200, content=b"%PDF-1.4", headers={"Content-Type": "application/pdf"})
            return httpx.Response(302, headers={       # no documentation
                "Location": "http://internal-host:8080/gp/getTaskDocError.jsp?e=No+documentation"})
        return httpx.Response(404, text="not found")

    def _job(self, j):
        j = json.loads(json.dumps(j))
        if int(j["jobId"]) == 103 and 103 not in self.running:
            j["status"].update(isFinished=True, hasError=False, statusMessage="finished")
        return j


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGP()
        jobs_module.POLL_SECONDS = 0.01

    def call(self, name, args=None, settings=None, full=False):
        settings = settings or Settings(genepattern_url=GP, token=TOKEN)
        client = GenePatternClient(settings, TokenAuth(settings),
                                   transport=httpx.MockTransport(self.fake.async_handler))
        server = create_server(settings, client=client)

        async def run():
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                return await session.call_tool(name, args or {})
        result = asyncio.run(run())
        if full:
            return result
        if result.isError:
            return result.content[0].text
        return result.structuredContent

    # ---- find_modules

    def test_find_by_words_ranks_name_matches_first(self):
        r = self.call("find_modules", {"query": "preprocess"})
        self.assertEqual(sorted(m["name"] for m in r["modules"]), ["Preprocess.Pipeline", "PreprocessDataset"])
        self.assertEqual(r["total_matches"], 2)
        r = self.call("find_modules", {"query": "PreprocessDataset"})   # the exact name comes first
        self.assertEqual(r["modules"][0]["name"], "PreprocessDataset")
        self.assertEqual(r["modules"][0]["version"], "5")
        r = self.call("find_modules", {"query": "markers"})            # a name match beats a description match
        self.assertEqual([m["name"] for m in r["modules"]], ["ComparativeMarkerSelection", "Preprocess.Pipeline"])

    def test_find_matches_tags_and_description_and_needs_every_word(self):
        self.assertEqual([m["name"] for m in self.call("find_modules", {"query": "normalize"})["modules"]],
                         ["PreprocessDataset"])
        self.assertEqual(self.call("find_modules", {"query": "significance features"})["modules"][0]["name"],
                         "ComparativeMarkerSelection")
        r = self.call("find_modules", {"query": "significance banana"})
        self.assertEqual(r["modules"], [])
        self.assertIn("clustering", r["note"])     # suggests categories

    def test_find_by_category_and_limit(self):
        r = self.call("find_modules", {"category": "Gene List Selection"})
        self.assertEqual([m["name"] for m in r["modules"]], ["ComparativeMarkerSelection"])
        r = self.call("find_modules", {"limit": 2})
        self.assertEqual(len(r["modules"]), 2)
        self.assertEqual(r["total_matches"], 4)

    def test_module_list_is_cached(self):
        settings = Settings(genepattern_url=GP, token=TOKEN)
        client = GenePatternClient(settings, TokenAuth(settings), transport=httpx.MockTransport(self.fake.handler))
        server = create_server(settings, client=client)

        async def run():
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                await session.call_tool("find_modules", {"query": "a"})
                await session.call_tool("find_modules", {"query": "b"})
                await session.call_tool("describe_module", {"name": "preprocessdataset"})
        asyncio.run(run())
        self.assertEqual(sum("all.json" in u for _, u, _ in self.fake.seen), 1)

    # ---- describe_module

    def test_describe_parameters(self):
        r = self.call("describe_module", {"name": "preprocessdataset"})   # any case
        self.assertEqual(r["name"], "PreprocessDataset")
        self.assertEqual(r["output_formats"], ["gct", "res"])
        self.assertFalse(r["license_required"])
        self.assertIn("pages/index.jsf?lsid=urn%3Alsid", r["web_link"])
        self.assertEqual(r["documentation_url"], GP + "/module/doc/" + LSID)
        p = {x["name"]: x for x in r["parameters"]}
        self.assertEqual(p["input.filename"]["type"], "file")
        self.assertTrue(p["input.filename"]["required"])
        self.assertEqual(p["input.filename"]["file_formats"], ["gct", "res", "Dataset"])
        self.assertFalse(p["input.filename"]["multiple"])
        self.assertTrue(p["extra"]["multiple"])
        self.assertTrue(p["pair"]["multiple"])         # numValues 2: a fixed count over one
        opts = {x["name"]: x for x in r["job_options"]}
        self.assertEqual(opts["job.memory"]["default"], "2 Gb")
        self.assertEqual([c["value"] for c in opts["job.memory"]["choices"]], ["2 Gb", "8 Gb"])
        self.assertFalse(opts["job.memory"]["required"])
        self.assertFalse(p["extra"]["required"])
        self.assertEqual(p["floor"]["type"], "integer")
        self.assertEqual(p["floor"]["default"], "20")
        self.assertTrue(p["threshold.and.filter"]["choices_fixed"])
        self.assertEqual(p["threshold.and.filter"]["choices"], [{"value": "0", "label": "no"},
                                                                {"value": "1", "label": "yes"}])
        self.assertFalse(p["annotation"]["choices_fixed"])
        self.assertEqual(len(p["annotation"]["choices"]), 50)
        self.assertEqual(p["annotation"]["more_choices"], 10)
        self.assertIsNone(r.get("documentation"))

    def test_describe_unknown_module_suggests(self):
        text = self.call("describe_module", {"name": "PreprocesDataset"})
        self.assertIn("no module PreprocesDataset", text)
        self.assertIn("Did you mean PreprocessDataset", text)

    def test_describe_pipeline_and_license(self):
        r = self.call("describe_module", {"name": "Preprocess.Pipeline"})
        self.assertEqual([(s["module"], s["installed"]) for s in r["pipeline_steps"]],
                         [("PreprocessDataset", True), ("Gone", False)])
        self.assertIn("aren't installed", r["notes"][0])
        self.assertTrue(self.call("describe_module", {"name": "Licensed"})["license_required"])

    def test_describe_with_docs_reads_only_from_the_server(self):
        r = self.call("describe_module", {"name": "PreprocessDataset", "include_docs": True})
        self.assertIn("PreprocessDataset\nFilters & thresholds.", r["documentation"])
        self.assertIn("- one\n- two", r["documentation"])
        self.assertTrue(all(u.startswith(GP + "/") for _, u, _ in self.fake.seen))

    def test_documentation_cut_by_the_download_cap_says_so(self):
        old = modules_module.DOC_MAX_BYTES
        modules_module.DOC_MAX_BYTES = 60
        try:
            r = self.call("describe_module", {"name": "PreprocessDataset", "include_docs": True})
        finally:
            modules_module.DOC_MAX_BYTES = old
        self.assertIn("only its start is here", " ".join(r["notes"]))

    def test_documentation_on_the_web_missing_or_pdf(self):
        # only a documentationUrl: REST's documentation field is empty, the doc servlet redirects to it
        r = self.call("describe_module", {"name": "ComparativeMarkerSelection", "include_docs": True})
        self.assertEqual(r["documentation_url"], "https://docs.example.org/cms/v13/")
        self.assertIsNone(r["documentation"])
        self.assertIn("outside GenePattern", r["notes"][0])
        self.assertFalse(any("docs.example.org" in u for _, u, _ in self.fake.seen))   # never fetched
        r = self.call("describe_module", {"name": "Licensed"})
        self.assertIsNone(r["documentation_url"])
        self.assertIn("no documentation", r["notes"][0])
        r = self.call("describe_module", {"name": "Preprocess.Pipeline", "include_docs": True})
        self.assertEqual(r["documentation_url"], GP + "/module/doc/urn:lsid:x:m:00300:2")
        self.assertIn("application/pdf", r["notes"][-1])

    # ---- list_jobs

    def test_list_jobs_newest_first_and_only_mine(self):
        r = self.call("list_jobs", {"limit": 3})
        self.assertEqual([j["job_id"] for j in r["jobs"]], [139, 138, 137])
        self.assertEqual(r["total_jobs"], sum(j["userId"] == "alice" for j in JOBS.values()))
        self.assertEqual(r["jobs"][0]["owner"], "alice")
        self.assertTrue(r["more"])
        searches = [parse_qs(urlparse(u).query) for _, u, _ in self.fake.seen if urlparse(u).path == "/gp/rest/v1/jobs"]
        self.assertTrue(searches and all(q["userId"] == ["alice"] for q in searches))  # never every user's jobs

    def test_list_jobs_filters(self):
        r = self.call("list_jobs", {"tag": "paper"})
        self.assertEqual([(j["job_id"], j["tags"], j["status"]) for j in r["jobs"]], [(101, ["paper"], "finished")])
        r = self.call("list_jobs", {"status": "active"})
        self.assertEqual([(j["job_id"], j["status"]) for j in r["jobs"]], [(104, "pending"), (103, "running")])
        r = self.call("list_jobs", {"status": "failed"})
        self.assertEqual([j["job_id"] for j in r["jobs"]], [102])
        r = self.call("list_jobs", {"module": "ComparativeMarkerSelection", "limit": 50})
        self.assertEqual(len(r["jobs"]), 33)

    def test_admins_can_list_other_users_jobs(self):
        text = self.call("list_jobs", {"user": "bob"})
        self.assertIn("Only GenePattern admins", text)
        self.assertFalse(any("userId=bob" in u for _, u, _ in self.fake.seen))   # not even asked
        self.assertEqual(len(self.call("list_jobs", {"user": "alice"})["jobs"]), 20)   # yourself: fine
        self.fake.admin = True
        r = self.call("list_jobs", {"user": "bob"})
        self.assertEqual([(j["job_id"], j["owner"]) for j in r["jobs"]], [(201, "bob"), (200, "bob")])
        r = self.call("list_jobs", {"user": "*", "limit": 3})
        self.assertEqual([(j["job_id"], j["owner"]) for j in r["jobs"]], [(201, "bob"), (200, "bob"), (139, "alice")])
        r = self.call("list_jobs", {"user": "bob", "status": "failed"})
        self.assertEqual([j["job_id"] for j in r["jobs"]], [200])
        r = self.call("list_jobs", {})          # an admin's default is still only their own jobs
        self.assertTrue(r["jobs"] and all(j["owner"] == "alice" for j in r["jobs"]))

    def test_admin_reads_another_users_job(self):
        self.assertIn("permission", self.call("get_job", {"job_id": 200}))
        self.fake.admin = True
        r = self.call("get_job", {"job_id": 200})
        self.assertEqual((r["owner"], r["status"], r["stderr_tail"]), ("bob", "failed", ["bob's error"]))

    # ---- get_job

    def test_finished_job(self):
        r = self.call("get_job", {"job_id": 101})
        self.assertEqual(r["status"], "finished")
        self.assertEqual(r["module_version"], "5")
        self.assertEqual(r["inputs"]["extra"], ["a.gct", "b.gct"])
        self.assertEqual(r["inputs"]["floor"], "20")
        self.assertNotIn("out.gct", r["inputs"])
        self.assertEqual(r["inputs"]["pair"], GP + "/users/alice/a.gct")   # GenePattern's placeholder expanded
        names = [o["name"] for o in r["outputs"]]
        self.assertIn("gp_execution_log.txt", names)
        out = {o["name"]: o for o in r["outputs"]}
        # links are built from the configured server, not the host GenePattern put in its answer
        self.assertEqual(out["sub dir/notes.txt"]["url"], GP + "/jobResults/101/sub%20dir/notes.txt")
        previews = {p["file"]: p for p in r["previews"]}
        self.assertEqual(previews["out.gct"]["table"], "GCT: 3 rows (features) x 2 columns (samples)")
        self.assertEqual(set(previews), {"out.gct", "big.txt", "sub dir/notes.txt"})   # no logs, no images
        self.assertEqual(len(previews["big.txt"]["lines"]), 10)
        self.assertTrue(previews["big.txt"]["more"])
        self.assertFalse(previews["out.gct"]["more"])
        self.assertIsNone(r["stderr_tail"])
        self.assertEqual(r["web_link"], GP + "/pages/index.jsf?jobid=101")
        self.assertTrue(all(u.startswith(GP + "/") for _, u, _ in self.fake.seen))

    def test_failed_job_shows_end_of_stderr(self):
        r = self.call("get_job", {"job_id": 102})
        self.assertEqual(r["status"], "failed")
        self.assertEqual(len(r["stderr_tail"]), 50)
        self.assertEqual(r["stderr_tail"][-1], "Error: input.filename not found")

    def test_pipeline_children(self):
        r = self.call("get_job", {"job_id": 104})
        self.assertEqual([(c["job_id"], c["status"]) for c in r["children"]], [(105, "finished"), (106, "running")])
        self.assertIn("hasn't finished", r["notes"][0])

    def test_wait_for_a_job(self):
        self.fake.finish_after = 3
        r = self.call("get_job", {"job_id": 103, "wait_seconds": 30})
        self.assertEqual(r["status"], "finished")
        self.assertEqual(self.fake.status_calls, 3)

    def test_wait_is_bounded_by_wait_seconds_even_when_status_is_slow(self):
        self.fake.status_delay = 5
        start = time.monotonic()
        r = self.call("get_job", {"job_id": 103, "wait_seconds": 1})
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(r["status"], "running")

    def test_big_jobs_list_a_capped_number_of_files_and_children(self):
        r = self.call("get_job", {"job_id": 51, "preview": False})
        names = [o["name"] for o in r["outputs"]]
        self.assertEqual((len(names), r["total_outputs"]), (200, 252))
        self.assertIn("stdout.txt", names)                    # logs are always listed
        self.assertIn("gp_execution_log.txt", names)
        self.assertEqual((len(r["children"]), r["total_children"]), (100, 120))
        self.assertIn("Listed 200 of the job's 252 files", " ".join(r["notes"]))
        self.assertIn("Listed 100 of the job's 120 child jobs", " ".join(r["notes"]))
        text = self.call("read_job_output", {"job_id": 51, "file": "nope.txt"})
        self.assertIn("and 202 more", text)

    def test_images_dont_use_up_preview_slots(self):
        r = self.call("get_job", {"job_id": 50})
        self.assertEqual([p["file"] for p in r["previews"]], ["result.txt"])
        self.assertFalse(any("webp" in u for _, u, _ in self.fake.seen))   # not even downloaded

    def test_wait_gives_up(self):
        r = self.call("get_job", {"job_id": 103, "wait_seconds": 1})
        self.assertEqual(r["status"], "running")
        self.assertGreater(self.fake.status_calls, 2)

    def test_unknown_job_and_bad_id(self):
        self.assertIn("no job 999", self.call("get_job", {"job_id": 999}))
        self.assertIn("is a whole number", self.call("get_job", {"job_id": -1}))
        self.assertIn("no job 0", self.call("get_job", {"job_id": 0}))   # 0 is a real ID on a new server
        self.assertEqual(self.call("get_job", {"job_id": "101"})["job_id"], 101)

    # ---- read_job_output

    def test_read_a_window(self):
        r = self.call("read_job_output", {"job_id": 101, "file": "big.txt", "start_line": 10, "max_lines": 5})
        self.assertEqual(r["lines"], [f"line {i}" for i in range(10, 15)])
        self.assertEqual(r["next_start_line"], 15)
        self.assertEqual(r["total_lines"], 5000)
        r = self.call("read_job_output", {"job_id": 101, "file": "big.txt", "start_line": 4999})
        self.assertEqual(r["lines"], ["line 4999", "line 5000"])
        self.assertIsNone(r.get("next_start_line"))

    def test_read_finds_files_loosely_and_reads_logs(self):
        r = self.call("read_job_output", {"job_id": 101, "file": "NOTES.TXT"})
        self.assertEqual((r["file"], r["lines"]), ("sub dir/notes.txt", ["in a folder"]))
        r = self.call("read_job_output", {"job_id": 101, "file": "out.gct"})
        self.assertEqual(r["table"], "GCT: 3 rows (features) x 2 columns (samples)")

    def test_read_refuses_binary_and_unknown_files(self):
        r = self.call("read_job_output", {"job_id": 101, "file": "data.zip"})
        self.assertEqual(r["lines"], [])
        self.assertIn("isn't a text file", r["notes"][0])
        self.assertFalse(any("data.zip" in u for _, u, _ in self.fake.seen))   # not even fetched
        r = self.call("read_job_output", {"job_id": 101, "file": "broken.png"})
        self.assertIsNone(r["image"])
        self.assertIn("Couldn't read this as an image", r["notes"][0])
        text = self.call("read_job_output", {"job_id": 101, "file": "nope.txt"})
        self.assertIn("has no file nope.txt", text)
        self.assertIn("out.gct", text)

    def image_result(self, file):
        result = self.call("read_job_output", {"job_id": 101, "file": file}, full=True)
        self.assertFalse(result.isError, result)
        images = [c for c in result.content if c.type == "image"]
        self.assertEqual(len(images), 1)
        data = base64.b64decode(images[0].data)
        return result.structuredContent, images[0].mimeType, data

    def test_small_image_is_returned_as_it_is(self):
        info, mime, data = self.image_result("plot.png")
        self.assertEqual(data, SMALL_PNG)
        self.assertEqual(mime, "image/png")
        self.assertEqual((info["image"]["width"], info["image"]["height"], info["image"]["downsampled"]),
                         (120, 80, False))
        self.assertEqual(json.loads(self.call("read_job_output", {"job_id": 101, "file": "plot.png"},
                                              full=True).content[0].text)["image"]["bytes"], len(SMALL_PNG))

    def check_whole_image(self, info, mime, data, want_mime):
        self.assertEqual(mime, want_mime)
        self.assertLessEqual(len(data), 1_000_000)
        self.assertTrue(info["image"]["downsampled"])
        self.assertEqual((info["image"]["original_width"], info["image"]["original_height"]), (1600, 1200))
        img = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = img.size
        self.assertEqual((w, h), (info["image"]["width"], info["image"]["height"]))
        self.assertLess(w, 1600)
        self.assertAlmostEqual(w / h, 1600 / 1200, delta=0.02)    # same shape: scaled, not cropped
        # the corner blocks are both there, in the corners: the whole picture, at lower resolution
        r, g, b = img.getpixel((int(w * 0.12), int(h * 0.12)))
        self.assertTrue(r > 200 and g < 60 and b < 60, (r, g, b))
        r, g, b = img.getpixel((int(w * 0.88), int(h * 0.88)))
        self.assertTrue(b > 200 and r < 60 and g < 60, (r, g, b))
        self.assertIn("Scaled down from 1600x1200", info["notes"][0])

    def test_large_png_is_scaled_down_whole(self):
        self.assertGreater(len(FILES["101/heatmap.png"]), 3_000_000)
        self.check_whole_image(*self.image_result("heatmap.png"), "image/png")

    def test_large_jpeg_is_scaled_down_whole(self):
        self.assertGreater(len(FILES["101/photo.jpg"]), 1_000_000)
        self.check_whole_image(*self.image_result("photo.jpg"), "image/jpeg")

    def test_too_many_pixels_is_link_only_and_not_decoded(self):
        old = jobs_module.IMAGE_MAX_PIXELS
        try:   # plot.png is 120x80 = 9600 pixels
            for limit, says in ((5000, "too large (120x80 pixels)"),      # Pillow would only warn: our check
                                (1000, "too large (over 1,000 pixels)")):  # Pillow refuses it itself
                jobs_module.IMAGE_MAX_PIXELS = limit
                result = self.call("read_job_output", {"job_id": 101, "file": "plot.png"}, full=True)
                self.assertEqual([c.type for c in result.content], ["text"])
                self.assertIn(says, result.structuredContent["notes"][0])
        finally:
            jobs_module.IMAGE_MAX_PIXELS = old

    def test_tiff_is_sent_as_png(self):
        info, mime, data = self.image_result("scan.tif")
        self.assertEqual(mime, "image/png")
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (64, 48))
        self.assertFalse(info["image"]["downsampled"])
        # 16-bit values 1000 and 30000 are stretched into 0-255, not both clipped to white
        left, right = img.convert("L").getpixel((5, 5)), img.convert("L").getpixel((60, 5))
        self.assertEqual((left, right), (0, 255))

    def test_a_cut_ending_at_a_line_break_keeps_the_last_line(self):
        self.assertEqual(jobs_module._lines(b"a\nb\n", complete=False), ["a", "b"])
        self.assertEqual(jobs_module._lines(b"a\nb\r\n", complete=False), ["a", "b"])
        self.assertEqual(jobs_module._lines(b"a\nbb", complete=False), ["a"])     # "bb" may go on
        self.assertEqual(jobs_module._lines(b"a\nbb", complete=True), ["a", "bb"])

    def test_read_large_file_is_capped(self):
        old = jobs_module.READ_MAX_BYTES
        jobs_module.READ_MAX_BYTES = 1000
        try:
            r = self.call("read_job_output", {"job_id": 101, "file": "big.txt", "max_lines": 1000})
            self.assertIsNone(r.get("total_lines"))
            self.assertTrue(r["lines"][-1].startswith("line "))
            self.assertIn("only the first", r["notes"][-1])
            r = self.call("read_job_output", {"job_id": 101, "file": "big.txt", "start_line": 4000})
            self.assertIn("past the first", r["notes"][0])
        finally:
            jobs_module.READ_MAX_BYTES = old

    # ---- a new login as another account, picked up after a 401

    def test_switching_accounts_searches_the_new_accounts_jobs(self):
        keychain = [TOKEN]
        settings = Settings(genepattern_url=GP, keychain_name="genepattern-x", keychain_account="me")
        auth = TokenAuth(settings, read_token=lambda service, account: keychain[0])
        client = GenePatternClient(settings, auth, transport=httpx.MockTransport(self.fake.async_handler))
        server = create_server(settings, client=client)

        async def run():
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                first = await session.call_tool("list_jobs", {"limit": 2})
                del self.fake.tokens[TOKEN]     # alice's token expires...
                keychain[0] = TOKEN_BOB         # ...and `genepattern-mcp login` signs in as bob
                second = await session.call_tool("list_jobs", {})
                return first.structuredContent, second.structuredContent
        first, second = asyncio.run(run())
        self.assertEqual({j["owner"] for j in first["jobs"]}, {"alice"})
        self.assertEqual([(j["job_id"], j["owner"]) for j in second["jobs"]], [(201, "bob"), (200, "bob")])
        last = [(parse_qs(urlparse(u).query), a) for _, u, a in self.fake.seen if urlparse(u).path == "/gp/rest/v1/jobs"][-1]
        self.assertEqual((last[0]["userId"], last[1]), (["bob"], f"Bearer {TOKEN_BOB}"))

    def test_an_explicit_user_stays_that_user_after_a_new_login(self):
        keychain = [TOKEN]
        settings = Settings(genepattern_url=GP, keychain_name="genepattern-x", keychain_account="me")
        auth = TokenAuth(settings, read_token=lambda service, account: keychain[0])
        client = GenePatternClient(settings, auth, transport=httpx.MockTransport(self.fake.async_handler))
        server = create_server(settings, client=client)

        async def run():
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                first = await session.call_tool("list_jobs", {"user": "alice", "limit": 2})
                del self.fake.tokens[TOKEN]
                keychain[0] = TOKEN_BOB
                second = await session.call_tool("list_jobs", {"user": "alice"})
                return first, second
        first, second = asyncio.run(run())
        self.assertEqual({j["owner"] for j in first.structuredContent["jobs"]}, {"alice"})
        # bob isn't an admin, so GenePattern refuses alice's jobs: an error, not bob's jobs presented as alice's
        self.assertTrue(second.isError, second.structuredContent)
        last = [parse_qs(urlparse(u).query) for _, u, _ in self.fake.seen if urlparse(u).path == "/gp/rest/v1/jobs"][-1]
        self.assertEqual(last["userId"], ["alice"])

    def test_nothing_is_cached_for_the_wrong_account(self):
        settings = Settings(genepattern_url=GP, keychain_name="genepattern-x", keychain_account="me")
        keychain = [TOKEN]
        auth = TokenAuth(settings, read_token=lambda service, account: keychain[0])
        client = GenePatternClient(settings, auth, transport=httpx.MockTransport(self.fake.async_handler))
        fetched = []

        async def fetch():
            fetched.append(keychain[0])
            if len(fetched) == 1:          # a new login lands while alice's value is being fetched
                keychain[0] = TOKEN_BOB
                await auth.refresh()
                return "alice's value"
            return "bob's value"

        async def run():
            try:
                first = await client._cached("k", fetch)
                again = await client._cached("k", fetch)
                return first, again
            finally:
                await client.aclose()
        self.assertEqual(asyncio.run(run()), ("bob's value", "bob's value"))
        self.assertEqual(fetched, [TOKEN, TOKEN_BOB])   # fetched again for bob, then cached for bob

    def test_read_only_mode_keeps_these_tools(self):
        server = create_server(Settings(genepattern_url=GP, token=TOKEN, read_only=True))
        self.assertEqual(set(server.tool_kinds), {"whoami", "find_modules", "describe_module", "list_jobs",
                                                  "get_job", "read_job_output"})   # no run_module, cancel_job



class UploadTests(unittest.TestCase):
    """upload_local_file, with --local-dir folders made in a temporary directory."""

    def setUp(self):
        self.fake = FakeGP()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = os.path.realpath(self.tmp.name)
        self.data = os.path.join(root, "data")
        self.other = os.path.join(root, "other")
        for d in (self.data, self.other, os.path.join(self.data, ".ssh"), os.path.join(self.data, "sub")):
            os.makedirs(d)
        self.write("testfile.txt", b"hello\n")
        self.write("sub/in sub.gct", b"#1.2\n")
        self.write(".secret", b"x")
        self.write(".ssh/id_rsa", b"key")
        with open(os.path.join(self.other, "elsewhere.txt"), "wb") as f:
            f.write(b"not allowed")
        os.symlink(os.path.join(self.other, "elsewhere.txt"), os.path.join(self.data, "link.txt"))
        self.saved = os.path.join(root, "config", "upload-folders")   # genepattern-mcp folders' file
        self.settings = Settings(genepattern_url=GP, token=TOKEN, local_dirs=[self.data], folders_file=self.saved)

    def write(self, name, data):
        with open(os.path.join(self.data, name), "wb") as f:
            f.write(data)

    def call(self, name, args=None, settings=None):
        settings = settings or self.settings
        client = GenePatternClient(settings, TokenAuth(settings), transport=httpx.MockTransport(self.fake.async_handler))
        server = create_server(settings, client=client)

        async def run():
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                return await session.call_tool(name, args or {})
        result = asyncio.run(run())
        return result.content[0].text if result.isError else result.structuredContent

    def tools(self, settings):
        server = create_server(settings)
        return {t.name for t in asyncio.run(server.list_tools())}, server.instructions

    def test_offered_unless_read_only(self):
        names, instructions = self.tools(self.settings)
        self.assertIn("upload_local_file", names)
        self.assertIn("upload_local_file", instructions)
        names, instructions = self.tools(Settings(genepattern_url=GP, token=TOKEN, local_dirs=[self.data], read_only=True))
        self.assertNotIn("upload_local_file", names)
        self.assertNotIn("upload_local_file", instructions)

    def test_without_folders_it_says_how_to_allow_one(self):
        r = self.call("upload_local_file", {"path": os.path.join(self.data, "testfile.txt")},
                      settings=Settings(genepattern_url=GP, token=TOKEN, folders_file=self.saved))
        self.assertIn("No folders on this computer are open for uploads", r)
        self.assertIn("genepattern-mcp folders add FOLDER", r)
        self.assertEqual(self.fake.uploaded, {})

    def test_whoami_lists_the_folders(self):
        self.assertEqual(self.call("whoami")["local_folders"], [self.data])
        none = Settings(genepattern_url=GP, token=TOKEN, folders_file=self.saved)
        self.assertEqual(self.call("whoami", settings=none)["local_folders"], [])
        folders_module.add([self.other], self.saved)
        with open(self.saved, "a") as f:
            f.write(os.path.join(self.other, "gone") + "\n")
        r = self.call("whoami")
        self.assertEqual(r["local_folders"], [self.data, self.other])
        self.assertIn(f"The upload folder {os.path.join(self.other, 'gone')} doesn't exist, so it's skipped.", r["notes"])
        ro = Settings(genepattern_url=GP, token=TOKEN, local_dirs=[self.data], folders_file=self.saved, read_only=True)
        self.assertEqual(self.call("whoami", settings=ro)["local_folders"], [])

    def test_folders_added_while_running_count_at_once(self):
        settings = Settings(genepattern_url=GP, token=TOKEN, folders_file=self.saved)
        client = GenePatternClient(settings, TokenAuth(settings), transport=httpx.MockTransport(self.fake.async_handler))
        server = create_server(settings, client=client)
        path = os.path.join(self.other, "elsewhere.txt")

        async def run():
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                before = await session.call_tool("upload_local_file", {"path": path})
                quiet = unittest.mock.patch("sys.stdout", io.StringIO())
                quiet.start()
                self.addCleanup(quiet.stop)
                self.assertEqual(folders_module.main(["add", self.other, "--file", self.saved]), 0)
                after = await session.call_tool("upload_local_file", {"path": path})
                self.assertEqual(folders_module.main(["remove", self.other, "--file", self.saved]), 0)
                again = await session.call_tool("upload_local_file", {"path": path, "dest": "second.txt"})
                return before, after, again
        before, after, again = asyncio.run(run())
        self.assertTrue(before.isError)
        self.assertFalse(after.isError, after.content[0].text)
        self.assertEqual(after.structuredContent["name"], "elsewhere.txt")
        self.assertTrue(again.isError)
        self.assertIn("open for uploads", again.content[0].text)
        self.assertEqual(self.fake.uploaded, {"elsewhere.txt": b"not allowed"})

    def test_uploads_the_file_to_the_files_tab(self):
        r = self.call("upload_local_file", {"path": os.path.join(self.data, "testfile.txt")})
        self.assertEqual(r, {"name": "testfile.txt", "url": f"{GP}/users/alice/testfile.txt", "size": 6,
                             "local_path": os.path.join(self.data, "testfile.txt")})
        self.assertEqual(self.fake.uploaded, {"testfile.txt": b"hello\n"})
        self.assertEqual(self.fake.upload_headers[0]["content-length"], "6")
        self.assertNotIn("transfer-encoding", self.fake.upload_headers[0])
        self.assertEqual(self.fake.upload_headers[0]["authorization"], f"Bearer {TOKEN}")

    def test_relative_paths_and_destinations(self):
        r = self.call("upload_local_file", {"path": "sub/in sub.gct", "dest": "projects/aml/"})
        self.assertEqual((r["name"], r["url"]), ("projects/aml/in sub.gct", f"{GP}/users/alice/projects/aml/in%20sub.gct"))
        r = self.call("upload_local_file", {"path": "testfile.txt", "dest": "/runs//./renamed.txt"})
        self.assertEqual(r["name"], "runs/renamed.txt")
        self.assertEqual(set(self.fake.uploaded), {"projects/aml/in sub.gct", "runs/renamed.txt"})
        put = [u for m, u, _ in self.fake.seen if m == "PUT"]
        self.assertEqual(put[0], f"{GP}/rest/v1/data/upload/projects/aml/in%20sub.gct")

    def test_home_folder_paths_are_expanded(self):
        with unittest.mock.patch.dict(os.environ, {"HOME": self.data}):
            r = self.call("upload_local_file", {"path": "~/testfile.txt"})
        self.assertEqual(r["name"], "testfile.txt")

    def test_refuses_files_outside_the_folders(self):
        for path in (os.path.join(self.other, "elsewhere.txt"), "../other/elsewhere.txt", "link.txt", "/etc/hosts"):
            r = self.call("upload_local_file", {"path": path})
            self.assertIn("isn't in a folder open for uploads", r, path)
            self.assertIn("genepattern-mcp folders add", r)
            self.assertIn(self.data, r)
        self.assertEqual(self.fake.uploaded, {})

    def test_refuses_hidden_files_folders_and_missing_files(self):
        for path, says in ((".secret", "hidden"), (".ssh/id_rsa", "hidden"), ("sub", "isn't a file"),
                           ("nope.txt", "There's no file"), ("", "Give the path")):
            self.assertIn(says, self.call("upload_local_file", {"path": path}), path)
        self.assertEqual(self.fake.uploaded, {})

    def test_never_replaces_a_files_tab_file(self):
        self.write("all_aml.gct", b"new")
        r = self.call("upload_local_file", {"path": "all_aml.gct", "dest": "data/"})
        self.assertIn("already has data/all_aml.gct", r)
        self.assertEqual([m for m, _, _ in self.fake.seen if m == "PUT"], [])

    def test_refuses_bad_destinations(self):
        for dest in ("../x.txt", "a/../../b", "a\x01b"):
            self.assertIn("Files tab path", self.call("upload_local_file", {"path": "testfile.txt", "dest": dest}), dest)
        self.assertEqual(self.fake.uploaded, {})

    def test_large_files_go_in_chunks(self):
        data = os.urandom(3 * 1024 + 17)
        self.write("big.bin", data)
        with unittest.mock.patch.object(files_module, "CHUNK", 1024):
            r = self.call("upload_local_file", {"path": "big.bin"})
        self.assertEqual(r["size"], len(data))
        self.assertEqual(self.fake.uploaded["big.bin"], data)

    def test_server_errors_are_reported(self):
        self.fake.upload_error = "Disk quota exceeded"
        r = self.call("upload_local_file", {"path": "testfile.txt"})
        self.assertIn("HTTP 500", r)
        self.assertIn("Disk quota exceeded", r)

    def test_the_file_is_sent_again_after_a_new_login(self):
        keychain = [TOKEN]
        settings = Settings(genepattern_url=GP, keychain_name="genepattern-x", keychain_account="me",
                            local_dirs=[self.data], folders_file=self.saved)
        auth = TokenAuth(settings, read_token=lambda service, account: keychain[0])
        client = GenePatternClient(settings, auth, transport=httpx.MockTransport(self.fake.async_handler))
        server = create_server(settings, client=client)

        async def run():
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                await session.call_tool("whoami", {})       # signed in with the first token
                self.fake.tokens[TOKEN_BOB] = "alice"       # a new login for the same account is in the keychain
                keychain[0] = TOKEN_BOB
                self.fake.expire_on_upload = TOKEN          # and the old token expires during the upload
                return await session.call_tool("upload_local_file", {"path": "testfile.txt"})
        r = asyncio.run(run())
        self.assertFalse(r.isError, r.content[0].text)
        self.assertEqual([h["authorization"] for h in self.fake.upload_headers], [f"Bearer {TOKEN}", f"Bearer {TOKEN_BOB}"])
        self.assertEqual(self.fake.uploaded, {"testfile.txt": b"hello\n"})   # the whole file, the second time

    def test_run_module_points_to_the_upload_tool(self):
        args = {"name": "PreprocessDataset", "inputs": {"input.filename": "missing.gct", "pair": ["a", "b"]},
                "check_only": True}
        with_upload = json.dumps(self.call("run_module", args))
        self.assertIn("upload it with upload_local_file", with_upload)
        ro = Settings(genepattern_url=GP, token=TOKEN, read_only=True)
        self.assertNotIn("run_module", self.tools(ro)[0])   # read-only has no run_module; the message for it:
        self.assertEqual(files_module.ADD_FOLDER.count("web UI"), 1)

    def test_folders_command(self):
        out = io.StringIO()
        with unittest.mock.patch("sys.stdout", out):
            folders_module.main(["add", self.data, os.path.join(self.data, "sub", ".."), self.other, "--file", self.saved])
            folders_module.main(["list", "--file", self.saved])
            folders_module.main(["remove", self.data, "--file", self.saved])
            folders_module.main(["remove", self.data, "--file", self.saved])
        self.assertEqual(out.getvalue().splitlines(), [
            f"Allowed: {self.data}", f"Already allowed: {self.data}", f"Allowed: {self.other}",
            self.data, self.other, "(--local-dir folders given to `genepattern-mcp serve` count too.)",
            f"Removed: {self.data}", f"Not in the list: {self.data}"])
        self.assertEqual(folders_module.read_saved(self.saved), [self.other])
        for bad in (os.path.join(self.data, "nope"), "/"):
            with self.assertRaises(SystemExit):
                folders_module.main(["add", bad, "--file", self.saved])
        self.assertEqual(folders_module.read_saved(self.saved), [self.other])

    def test_settings_check_the_folders(self):
        s = Settings(genepattern_url=GP, token=TOKEN, local_dirs=[self.data + "/", os.path.join(self.data, "sub", ".."),
                                                                  self.other])
        self.assertEqual(s.local_dirs, (self.data, self.other))
        for bad, says in ((os.path.join(self.data, "nope"), "doesn't exist"), ("/", "whole disk")):
            with self.assertRaises(ValueError) as e:
                Settings(genepattern_url=GP, token=TOKEN, local_dirs=[bad])
            self.assertIn(says, str(e.exception))


if __name__ == "__main__":
    unittest.main()
