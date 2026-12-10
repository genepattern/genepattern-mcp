# Guidance for agents working on genepattern-mcp

genepattern-mcp is an MCP server that lets AI assistants use a GenePattern server through its REST
API. Read this first, then `README.md` (what users see). Planning notes, such as a 2.0 plan in
`docs/`, are kept locally by the maintainers and aren't committed; read one if it's present.

## Where things stand

- Branches: `main` is the current release (1.x tools plus the browser login); `1.x` keeps the 1.x
  server for GenePattern Copilot; **`2.0` is where 2.0 is built**. Work on a feature branch from
  `2.0` and open PRs into `2.0`; it's merged into `main` once, at the 2.0 release, so users who
  `git pull` `main` never get half-built 2.0 code.
- 2.0 (on `2.0`): task-level tools (find, describe, run, check and read the results of a module), a
  GenePattern skill, and the browser login. The 1.x tool modules are gone from this branch. Feature-
  complete for 2.0; in beta as 2.0.0b2 (installed from the `v2.0.0b2` tag), then 2.0.0.
- Branches `GP-10005` and `memleak_reduction` are old open PRs (#2, #3), unrelated to 2.0.

## 2.0 code layout (`genepattern_mcp/`)

- `cli.py`: the `genepattern-mcp` command (`serve`, `login`, `folders`); parses options and environment into
  `Settings` once, and sets up logging. `__main__.py` makes `python -m genepattern_mcp` the same.
- `settings.py`: `Settings` (frozen Pydantic model). Nothing else reads environment variables.
- `app.py`: `create_server(settings, auth=None, client=None)` builds the FastMCP server; `TOOL_KINDS`
  and `ToolRegistry` (annotations per kind; `--read-only` keeps only read tools).
- `tools/`: one module per area, each with `register(registry, gp)`; tools return Pydantic models
  (structured output) and reach GenePattern only through the client. `account.py` (`whoami`),
  `modules.py` (`find_modules`, `describe_module`), `jobs.py` (`list_jobs`, `get_job`,
  `read_job_output`), `run.py` (`run_module`, kind write; `cancel_job`, kind destructive), `files.py`
  (`upload_local_file`, kind write: real paths must stay inside the allowed folders, which are
  `--local-dir` plus `~/.genepattern/upload-folders`, kept by `genepattern-mcp folders` (`folders.py`)
  and re-read on every call, so only the user changes them, in a terminal; no hidden files or folders, never replaces a Files tab file, streams from disk with a
  Content-Length, since GenePattern's PUT upload requires one and overwrites without asking).
  `run_module` refuses only what would certainly fail (unknown parameter, missing required value,
  value outside a fixed list, several values for a one-value parameter, a file on this server that
  doesn't exist, a pending license, a pipeline with a missing step); everything else is a warning. Results are capped (list sizes, preview and window lengths, bytes read) and
  say when they were cut; binary files are never read, except images: `read_job_output` returns a
  PNG, JPEG, GIF or WebP as MCP image content (with the JSON), and one over 1 MB, or a TIFF or BMP,
  is re-encoded with Pillow and scaled down as a whole until it fits (never cropped).
- `client.py`: `GenePatternClient`, the only code that calls the REST API (async `httpx`, timeouts,
  `--ca-bundle`), with typed methods and `GenePatternError` messages that say what to do.
- `auth.py`: `AuthHandler` and `TokenAuth` (GENEPATTERN_KEY, else the keychain entry; re-read after a
  401, so a new login works without restarting the server).
- `keychain.py`: reading and writing the token (macOS `security`, token on stdin; else optional
  `keyring`). `login.py`: the browser login (`genepattern-mcp login`).
- `server.py` (repo root): wrapper so 1.x start scripts (`python server.py --transport stdio ...`) keep
  working for one release; it refuses HTTP transports, `--install-module` and other auth handlers.
- Only stdio in 2.0; an HTTP transport comes back with Okta-based auth later.

## The skill (`skills/genepattern/`)

- `SKILL.md` teaches the assistant the workflow (whoami, find, describe, agree the inputs with the user
  and check_only, run, follow, explain results and failures); `references/` holds detail it reads when
  needed (file formats, module families, pipelines and batches). Tool descriptions and the server's
  `instructions` carry the essentials for clients without the skill; the skill adds depth.
- `tests/test_skill.py` keeps it in step with the tools: it must mention every tool, and every tool,
  argument or result field it names in backticks must exist. Update the skill with any tool change.
- Keep it general: lab-specific facts go in the lab's own skill in `genepattern_sbp_pines`.
- Packaging: the repo root is also a Claude Code plugin (`.claude-plugin/plugin.json`) and its own
  marketplace (`.claude-plugin/marketplace.json`, source `./`); keep their versions equal. Claude Desktop
  users upload a ZIP with the skill folder at its top (`cd skills && zip -r ../genepattern-skill.zip
  genepattern`), attached to each release. `claude plugin validate .` checks the manifests.
- Versions: `pyproject.toml`, `genepattern_mcp/__init__.py`, `.claude-plugin/plugin.json` and its
  marketplace entry carry the same version (PEP 440, e.g. `2.0.0b1`); `tests/test_skill.py` checks.
  Tags are `v<version>`. A release: set the version, merge, tag the merge commit, and publish a GitHub
  release (marked pre-release for a beta) with `genepattern-skill.zip` attached. Users install with
  `uv tool install "git+https://github.com/genepattern/genepattern-mcp@v<version>"`.
- Evals: `evals/` runs cases with and without the skill against mocked tools (`evals/README.md`); they
  cost Claude usage, so they aren't part of the unit tests. Run them after changing the skill.

## Working rules

- Don't commit or push unless the person you're working for says to; prepare the change, run the
  tests, and give them the git commands. Keep commit messages to one or two sentences.
- Python 3.11 to 3.14. Pin the MCP SDK below 2 (`mcp>=1.30,<2`); moving to a 2.x SDK is a separate,
  deliberate step.
- Tests need no GenePattern server: `python -m unittest discover -s tests -v`. They start the real
  server over stdio against a small fake GenePattern (`tests/test_server.py`, which mimics b444's
  responses, including Tomcat HTML error pages), and the keychain stand-ins are in `tests/fakes.py`.
  `tests/test_tools.py` runs the tools in-process through an MCP client session against an
  `httpx.MockTransport` fake whose JSON follows b444's module and job responses.
  Add tests with every change, and keep the existing ones passing. Install the package with
  `pip install -e .` to get the `genepattern-mcp` command.
- Never log or print tokens, passwords, request bodies or tool results. Logs go to stderr only (in
  stdio mode stdout carries the protocol). `--log-level` applies only to the `genepattern_mcp`
  logger; keep library loggers (`mcp`, `httpx`, `httpcore`, `urllib3`) at WARNING, because at DEBUG
  they log headers or whole messages.
- Every tool is registered with `registry.add(kind, fn)` (`read`, `read_web`, `write` or
  `destructive`); the kind sets the MCP annotations, and `--read-only` registers only `read` and
  `read_web` tools. The tests check each tool's annotations: update them when adding tools.
- Tools never take a `user` argument that changes who they act as; the server acts as the user the
  token belongs to. The one exception is `list_jobs(user=...)`, an admin-only filter (another user's
  ID, or `*` for everyone) that GenePattern itself allows admins; the tool checks admin status first.
- Tokens: never store one in a file the user didn't ask for; the browser login stores it in the
  system keychain. Never put a real token in tests or docs.

## GenePattern facts the code relies on

- REST API under `<server>/gp/rest/v1/...`; bearer tokens work on `/rest`, `/jobResults` and the data
  servlet. `GET /rest/v1/config/user` returns the signed-in user's ID.
- OAuth endpoints (GenePattern b442 and later): `GET /rest/v1/oauth2/auth` (authorization code with
  PKCE S256; loopback redirect URIs `http://127.0.0.1:<any port>/...` allowed by default; sends a
  signed-out browser to the login page and back), and `POST /rest/v1/oauth2/token`
  (`authorization_code` and `password` grants, form-encoded body). Tokens last one day, and until
  GenePattern keeps them in its database (2.0 plan, phase b), all tokens end when the server
  restarts.
- Checked against b444: `/rest/v1/config/{user,admin,gp-version}` answer `{"result": ...}`;
  `/rest/v1/disk` answers numProcessingJobs, maxSimultaneousJobs, diskUsageTotal {displayValue,
  numBytes}, diskQuota (null without a quota) and aboveQuota; `/rest/v1/config/system-message` needs
  `Accept: text/html` (406 otherwise). Errors such as 401 come back as Tomcat HTML pages, not JSON.
- Modules: `GET /rest/v1/tasks/all.json` lists the latest version of each module the user can run
  (`all_modules`: lsid, name, version, description, documentation, categories, suites, tags);
  `GET /rest/v1/tasks/{name or lsid}` gives `params` as `[{name: {attributes, description,
  choiceInfo?}}]` (attributes: optional "on" or "", default_value, type such as java.lang.Integer,
  TYPE FILE or TEXT, fileFormat `a;b`, numValues such as `0+`); `choiceInfo.choiceAllowCustomValue`
  says whether other values work; `eulaInfo.pendingEulas` non-empty means a license must be accepted;
  `children` lists a pipeline's steps. The REST `documentation` field (`/gp/getTaskDoc.jsp?name=<lsid>`,
  which redirects to `/gp/module/doc/<lsid>`) is empty unless a doc file is installed with the module,
  even when the manifest has a `documentationUrl`; so `describe_module` asks `/gp/module/doc/<lsid>`
  itself, which serves the doc file, redirects to the `documentationUrl`, or redirects to
  `/gp/getTaskDocError.jsp` when there is none.
- Jobs: `GET /rest/v1/jobs` (search) returns every user's jobs to an admin unless `userId` is given,
  so the client always sends a user ID unless an admin asked for everyone's jobs; a non-admin may
  only search their own. Admins can read any user's job. Job IDs start at 0 on a new server. A job's
  `status` has isPending, isFinished and hasError; `outputFiles` and `logFiles` have path, fileLength,
  kind and a link whose host is whatever GenePattern thinks it is, so file URLs are built from the
  configured server instead; `inputParams` also lists each output file as `{name: "<job>/<name>"}`.
  Another user's job answers 403. `inputParams` stores files on the server as
  `<GenePatternURL>users/...`; `get_job` expands that placeholder.
- Running jobs: `POST /rest/v1/jobs` takes `{lsid, params: [{name, values: [str]}], tags}`, fills
  defaults itself, and answers 201 `{jobId, jobUri}`, or 403 ("Disk usage exceeded.", "Max simultaneous
  jobs exceeded."). File inputs are URLs: a Files-tab file is `<server>/gp/users/<user>/<path>`, a job
  output `<server>/gp/jobResults/<job>/<file>`; bearer tokens work on both. Job options (job.memory,
  job.cpuCount, job.queue, ...) come from `GET /rest/v1/tasks/{name}` with includeMemorySettings as
  `config["job.inputParams"]` and are sent like parameters; GenePattern checks them for non-admins.
  `DELETE /rest/v1/jobs/{id}/terminate` cancels (status CANCELLED). `POST /rest/v1/upload/whole?path=`
  wants the full URL of the target (`<server>/gp/users/<user>/<file>`) and an existing folder.
- Servers older than b442 read the token request's parameters only from the query string;
  `get-token.py` falls back to that.
- Lab-specific material (the SBP server, its Slurm cluster, setup guides, lab skill references)
  lives in the separate `genepattern_sbp_pines` repo, not here: this repo is public.
