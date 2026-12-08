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
  GenePattern skill, and the browser login. The 1.x tool modules are gone from this branch.
- Branches `GP-10005` and `memleak_reduction` are old open PRs (#2, #3), unrelated to 2.0.

## 2.0 code layout (`genepattern_mcp/`)

- `cli.py`: the `genepattern-mcp` command (`serve`, `login`); parses options and environment into
  `Settings` once, and sets up logging. `__main__.py` makes `python -m genepattern_mcp` the same.
- `settings.py`: `Settings` (frozen Pydantic model). Nothing else reads environment variables.
- `app.py`: `create_server(settings, auth=None, client=None)` builds the FastMCP server; `TOOL_KINDS`
  and `ToolRegistry` (annotations per kind; `--read-only` keeps only read tools).
- `tools/`: one module per area, each with `register(registry, gp)`; tools return Pydantic models
  (structured output) and reach GenePattern only through the client.
- `client.py`: `GenePatternClient`, the only code that calls the REST API (async `httpx`, timeouts,
  `--ca-bundle`), with typed methods and `GenePatternError` messages that say what to do.
- `auth.py`: `AuthHandler` and `TokenAuth` (GENEPATTERN_KEY, else the keychain entry; re-read after a
  401, so a new login works without restarting the server).
- `keychain.py`: reading and writing the token (macOS `security`, token on stdin; else optional
  `keyring`). `login.py`: the browser login (`genepattern-mcp login`).
- `server.py` (repo root): wrapper so 1.x start scripts (`python server.py --transport stdio ...`) keep
  working for one release; it refuses HTTP transports, `--install-module` and other auth handlers.
- Only stdio in 2.0; an HTTP transport comes back with Okta-based auth later.

## Working rules

- Don't commit or push unless the person you're working for says to; prepare the change, run the
  tests, and give them the git commands. Keep commit messages to one or two sentences.
- Python 3.11 to 3.14. Pin the MCP SDK below 2 (`mcp>=1.30,<2`); moving to a 2.x SDK is a separate,
  deliberate step.
- Tests need no GenePattern server: `python -m unittest discover -s tests -v`. They start the real
  server over stdio against a small fake GenePattern (`tests/test_server.py`, which mimics b444's
  responses, including Tomcat HTML error pages), and the keychain stand-ins are in `tests/fakes.py`.
  Add tests with every change, and keep the existing ones passing. Install the package with
  `pip install -e .` to get the `genepattern-mcp` command.
- Never log or print tokens, passwords, request bodies or tool results. Logs go to stderr only (in
  stdio mode stdout carries the protocol). `--log-level` applies only to the `genepattern_mcp`
  logger; keep library loggers (`mcp`, `httpx`, `httpcore`, `urllib3`) at WARNING, because at DEBUG
  they log headers or whole messages.
- Every tool is registered with `registry.add(kind, fn)` (`read`, `read_web`, `write` or
  `destructive`); the kind sets the MCP annotations, and `--read-only` registers only `read` and
  `read_web` tools. The tests check each tool's annotations: update them when adding tools.
- Tools never take a `user` argument; the server acts as the user the token belongs to.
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
- Servers older than b442 read the token request's parameters only from the query string;
  `get-token.py` falls back to that.
- Lab-specific material (the SBP server, its Slurm cluster, setup guides, lab skill references)
  lives in the separate `genepattern_sbp_pines` repo, not here: this repo is public.
