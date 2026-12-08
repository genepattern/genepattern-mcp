# Guidance for agents working on genepattern-mcp

genepattern-mcp is an MCP server that lets AI assistants use a GenePattern server through its REST
API. Read this first, then `README.md` (what users see). Planning notes, such as a 2.0 plan in
`docs/`, are kept locally by the maintainers and aren't committed; read one if it's present.

## Where things stand

- `main` is the 1.x server: about 50 tools, roughly one per GenePattern REST call
  (`genepattern_mcp/*.py`), with the safety work from PR #4 (tool kinds and annotations,
  `--read-only`, opt-in `install_module`, stderr-only logging without tokens).
- 2.0 is planned: task-level tools (find, describe, run, check and read the results of a module), a
  GenePattern skill, and a browser login. Branch `1.x` keeps the 1.x server; GenePattern Copilot
  stays on it (it uses `HeaderAuthHandler` and the 1.x tools) until it moves to 2.x.
- The first 2.0 piece is the browser login, `python -m genepattern_mcp.login` (`genepattern_mcp/login.py`,
  tests in `tests/test_login.py`), so users whose GenePattern accounts come from Okta, and have no
  GenePattern password, can still get a token. It works with the 1.x server too. On macOS it stores
  the token with the `security` tool (token on stdin, never on a command line); elsewhere it needs the
  optional `keyring` package, which isn't in `requirements.txt`. 2.0's packaging step turns it into
  the `genepattern-mcp login` command.
- Branches `GP-10005` and `memleak_reduction` are old open PRs (#2, #3), unrelated to 2.0.

## Working rules

- Don't commit or push unless the person you're working for says to; prepare the change, run the
  tests, and give them the git commands. Keep commit messages to one or two sentences.
- Python 3.11 to 3.14. Pin the MCP SDK below 2 (`mcp>=1.30,<2`); moving to a 2.x SDK is a separate,
  deliberate step.
- Tests need no GenePattern server: `python -m unittest discover -s tests -v`. They start the real
  server over stdio and HTTP against a small fake GenePattern in `tests/test_server.py`. Add tests
  with every change, and keep the existing ones passing.
- Never log or print tokens, passwords, request bodies or tool results. Logs go to stderr only (in
  stdio mode stdout carries the protocol). `--log-level` applies only to the `genepattern_mcp`
  logger; keep library loggers (`mcp`, `httpx`, `httpcore`, `urllib3`) at WARNING, because at DEBUG
  they log headers or whole messages.
- Every tool is registered with `gp_tool(kind)` (`read`, `read_web`, `write` or `destructive`); the
  kind sets the MCP annotations, and `--read-only` registers only `read` and `read_web` tools. The
  tests check each tool's annotations: update them when adding or changing tools.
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
- Servers older than b442 read the token request's parameters only from the query string;
  `get-token.py` falls back to that.
- Lab-specific material (the SBP server, its Slurm cluster, setup guides, lab skill references)
  lives in the separate `genepattern_sbp_pines` repo, not here: this repo is public.
