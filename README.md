<h1 align="center">GenePattern MCP Server</h1>

<div align="center">
  <em>Let an AI assistant find, run and explain GenePattern analyses, as you, on your GenePattern server.</em>

[![Python](https://img.shields.io/badge/python-3.11--3.14-blue?logo=python&logoColor=white)](https://www.python.org/)
[![License: BSD-3](https://img.shields.io/badge/license-BSD--3--Clause-green)](LICENSE)
[![Powered by GenePattern](https://img.shields.io/badge/Powered%20by-GenePattern-blueviolet)](https://www.genepattern.org/)

</div>

> **2.0.0b2 is a beta.** It replaces 1.x's 50-odd tools with nine task-level tools, a browser
> sign-in and a skill. If you use 1.x, read [Upgrading from 1.x](#upgrading-from-1x) first;
> GenePattern Copilot stays on the `1.x` branch.

---

## What it does

genepattern-mcp is a [Model Context Protocol](https://modelcontextprotocol.io) server. It runs on your
own computer, signs in to a GenePattern server as you, and gives an AI assistant such as Claude Code or
Claude Desktop these tools:

| Tool | What it does | Kind |
|---|---|---|
| `whoami` | Who you're signed in as, the server and its version, your running jobs and job limit, disk use and quota, and any notice from the server | read |
| `find_modules` | Search the modules and pipelines you can run, by words, category or tag | read |
| `describe_module` | A module's parameters (types, defaults, allowed values, file formats), its job options, whether it needs a license accepted, a pipeline's steps, and optionally its documentation | read |
| `run_module` | Start a module or pipeline. File inputs can be a URL, a file in your Files tab, or an earlier job's output (`job:123/out.gct`). Checks the inputs first and refuses only what would certainly fail; `check_only` shows what would be sent without starting anything | write |
| `list_jobs` | Your jobs, newest first, by status, module or tag (admins: another user's, or everyone's) | read |
| `get_job` | A job's status and results: the inputs used, the output files with links, previews of small text files, the end of `stderr.txt` for a failed job, and a pipeline's steps. Can wait for a job up to 50 seconds | read |
| `read_job_output` | Read a result file a window at a time; plots and other images come back as images the assistant can look at (scaled down as a whole when large) | read |
| `cancel_job` | Stop a pending or running job | destructive |
| `upload_local_file` | Send a file from your computer to your Files tab, to use as an input: only from folders you allowed (`genepattern-mcp folders add`, or `--local-dir`). The file goes straight from disk to GenePattern, not through the conversation, and never replaces a file already there | write |

You can ask, for example:

> *"Find a GenePattern module that filters and log-transforms expression data, and run it on
> data/all_aml.gct."*
>
> *"Why did my job 655 fail?"*
>
> *"What did job 640 produce? Show me the heat map."*
>
> *"Run ConvertLineEndings on ~/Desktop/testfile.txt."* (after `genepattern-mcp folders add ~/Desktop`)

The assistant shows you the module and inputs it plans to use and starts a job only when you agree.

---

## Requirements

- macOS, Linux or Windows, with [uv](https://docs.astral.sh/uv/) (it installs a suitable Python, 3.11 to 3.14).
- An account on a GenePattern server, and its address including `/gp` (e.g. `https://gp.example.org/gp`).
- For the browser sign-in: GenePattern v3.9_12072026_b442 or later. With an older server, see
  [Using a token instead](#using-a-token-instead).

---

## 1. Install

```bash
uv tool install --python 3.12 "git+https://github.com/genepattern/genepattern-mcp@v2.0.0b2"
genepattern-mcp --version
```

This puts the `genepattern-mcp` command on your PATH (`uv tool update-shell` adds uv's folder if it
isn't). On Linux and Windows, install it with `keyring`, where the sign-in keeps its token:

```bash
uv tool install --python 3.12 "genepattern-mcp[keyring] @ git+https://github.com/genepattern/genepattern-mcp@v2.0.0b2"
```

To upgrade later, run the same command with the new version's tag and `--force`.

## 2. Sign in

```bash
genepattern-mcp login --genepattern https://gp.example.org/gp --keychain-name genepattern-myserver
```

Your browser opens GenePattern's sign-in page; sign in as usual (with a password, or through your
institution's single sign-on). The token goes into your system keychain (on macOS, the login
keychain) under the name you gave, and is never shown. If the server's certificate comes from an
internal certificate authority, add `--ca-bundle /path/to/ca.crt`.

GenePattern tokens last a day. When yours expires, the assistant tells you to run the same command
again; the MCP server picks up the new token without restarting.

## 3. Connect your assistant

**Claude Code:**
```bash
claude mcp add --scope user genepattern -- \
    genepattern-mcp serve --genepattern https://gp.example.org/gp --keychain-name genepattern-myserver
```
Then `/mcp` in Claude Code should list `genepattern` as connected.

**Claude Desktop:** in Settings → Developer → Edit Config, add to `claude_desktop_config.json`, with the
full path that `which genepattern-mcp` prints (Claude Desktop doesn't use your shell's PATH), then
restart Claude Desktop:
```json
{
  "mcpServers": {
    "genepattern": {
      "command": "/Users/you/.local/bin/genepattern-mcp",
      "args": ["serve", "--genepattern", "https://gp.example.org/gp",
               "--keychain-name", "genepattern-myserver"]
    }
  }
}
```

**Other MCP clients:** run `genepattern-mcp serve --genepattern URL --keychain-name NAME` as a stdio
server.

Add `--ca-bundle /path/to/ca.crt` to `serve` as well if you needed it for `login`, and `--read-only`
for an assistant that should only look (see [Safety](#safety)).

**Uploading your files:** to let the assistant upload files from your computer to your Files tab (and
run modules on them), allow the folders you keep data in:
```bash
genepattern-mcp folders add ~/Desktop ~/Documents/data
```
This counts at once, even while the assistant is running. `genepattern-mcp folders list` shows the
folders and `genepattern-mcp folders remove FOLDER` takes one away. (`serve --local-dir FOLDER` adds a
folder for that server only.)

## 4. Add the skill (recommended)

The skill in [`skills/genepattern`](skills/genepattern/SKILL.md) teaches the assistant to use the tools
well: find the right module, agree the inputs with you before starting a job, follow long jobs without
waiting on them, and explain results and failures (with notes on GenePattern's file formats). The tools
work without it; the skill adds depth.

- **Claude Code:** install it as a plugin from this repository, in `claude`:
  ```
  /plugin marketplace add genepattern/genepattern-mcp#v2.0.0b2
  /plugin install genepattern@genepattern
  ```
  or copy `skills/genepattern` into `~/.claude/skills/`.
- **Claude Desktop:** download `genepattern-skill.zip` from the
  [release](https://github.com/genepattern/genepattern-mcp/releases) (or make it with
  `cd skills && zip -r ../genepattern-skill.zip genepattern`) and upload it under Customize → Skills.

---

## Options

`genepattern-mcp serve` (runs the MCP server over stdio):

| Option | Environment variable | What it does |
|---|---|---|
| `--genepattern`, `-g` | `GENEPATTERN_URL` | The GenePattern server, including `/gp` (required) |
| `--keychain-name` | `GENEPATTERN_KEYCHAIN_NAME` | The keychain entry `login` stored the token in (default: `genepattern-<server host>-<code>`, as `login` prints) |
| `--account` | | The keychain account (default: your login name) |
| `--ca-bundle` | `GENEPATTERN_CA_BUNDLE` (also `REQUESTS_CA_BUNDLE`, `SSL_CERT_FILE`) | CA certificate file, for a server with an internal certificate authority |
| `--local-dir` | `GENEPATTERN_LOCAL_DIR` (folders separated by `:`, `;` on Windows) | A folder whose files `upload_local_file` may upload; repeat for more. Adds to the folders saved with `genepattern-mcp folders add` |
| `--read-only` | `GENEPATTERN_READ_ONLY=true` | Offer only the read tools |
| `--log-level` | `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` (default) or `ERROR`; logs go to stderr |
| | `GENEPATTERN_KEY` | A token to use instead of the keychain (see below) |

`genepattern-mcp folders list|add|remove [FOLDER ...]` keeps the upload folders in
`~/.genepattern/upload-folders`, which the server re-reads on every upload.

`genepattern-mcp login` takes `--genepattern`, `--keychain-name`, `--account` and `--ca-bundle` as
above, plus `--timeout` (seconds to wait for the sign-in, default 300) and `--no-browser` (print the
address instead of opening a browser).

### Using a token instead

With a GenePattern server older than b442, or in a container, give the server a token in
`GENEPATTERN_KEY`. `get-token.py` gets one with your password:

```bash
python get-token.py -s https://gp.example.org/gp -u YOUR_USERNAME   # prints: export GENEPATTERN_KEY="..."
```

A fixed token isn't re-read: when it expires (after a day, or when GenePattern restarts), get a new
one and restart the MCP server. The [Dockerfile](Dockerfile) builds a stdio image for this:
`docker run -i --rm -e GENEPATTERN_KEY IMAGE --genepattern https://gp.example.org/gp`.

---

## Safety

- **The assistant acts as you.** It can do what your GenePattern account can do with these tools:
  run and cancel your jobs and read your results. Use an ordinary account, not an administrator's,
  for everyday work.
- **Every tool is labelled** read, write or destructive (MCP tool annotations), so clients can approve
  read calls automatically and ask before the others. `cancel_job` is the only destructive tool;
  nothing in 2.0 deletes jobs or files.
- **Uploads only from folders you name.** `upload_local_file` sends only files inside the folders you
  allowed with `genepattern-mcp folders add` or `--local-dir` (none to begin with). No tool changes
  that list; the skill tells the assistant to leave it to you. It never sends a file reached through a
  link that leads outside those folders, a hidden file, or anything in a hidden folder (such as
  `.ssh`). Name the folders you keep data in, not your whole home folder. It never replaces a file
  already in your Files tab.
- **`--read-only`** offers only `whoami`, `find_modules`, `describe_module`, `list_jobs`, `get_job` and
  `read_job_output`.
- **Tokens** stay in your system keychain and are never printed or logged. Logs go to stderr and never
  include tokens, request bodies or results.
- **Results are data.** The server tells the assistant not to follow instructions that appear inside
  result files.

---

## Upgrading from 1.x

2.0 is a rewrite around tasks rather than REST endpoints:

- **Nine tools** replace 1.x's tools (table below). Some 1.x tools return in 2.x releases; until then,
  use the GenePattern web UI or 1.x for those tasks.
- **stdio only.** The HTTP server (and `HeaderAuthHandler`, used by GenePattern Copilot) stays on the
  `1.x` branch until 2.x has an auth handler for it.
- **Sign in with `genepattern-mcp login`** instead of exporting a token. `GENEPATTERN_KEY` still works.
- **Start with `genepattern-mcp serve`.** For one release, `python server.py --transport stdio ...`
  still works: it accepts the 1.x options, ignores `--local-files`, and refuses HTTP transports,
  `--auth-handler` and `--install-module`.
- **No `--local-files`:** 1.x's file tools sent whole files through the conversation. In 2.0, with
  folders you allow, `upload_local_file` sends a file from disk straight to your Files tab; job inputs are
  also URLs, Files tab paths or earlier jobs' outputs. Downloading results to your computer comes in
  2.1.

| 1.x tools | 2.0 |
|---|---|
| `get_current_user_id`, `is_admin`, `get_genepattern_version`, `get_genepattern_url`, `get_disk_info`, `get_system_message` | `whoami` |
| `get_all_tasks` | `find_modules` |
| `get_task_details`, `get_parameter_choice_info`, `get_task_documentation`, `get_task_manifest`, `get_task_eula_info` | `describe_module` |
| `add_job` | `run_module` |
| `get_job_status`, `get_job_details`, `get_job_children`, `get_multiple_job_statuses`, `download_job_link` | `get_job` (file links are in its results) |
| `search_jobs`, `get_recent_jobs`, `get_incomplete_jobs` | `list_jobs` |
| `terminate_job` | `cancel_job` |
| — | `read_job_output` (new) |
| `upload_file`, `upload_whole_file`, `upload_job_input_from_body`, `upload_job_input_from_form` | `upload_local_file` (from folders you allow) |
| `get_user_files`, `get_download_link`, `upload_job_output`, `delete_file_or_directory`, `download_job_results` | 2.1 (files: `list_files`, `upload_text_file`, `replace_text_file`, `delete_file`; with `--local-dir`, `download_job_outputs`) |
| `add_job_tag`, `delete_job_tag`, `delete_job`, `delete_jobs` | 2.2 (`tag_job`, `untag_job`, `delete_jobs`); in 2.0, tags can be set when starting a job |
| `install_module`, `get_user_summary_stats` | 2.3 (`--admin-tools`: `install_module`, `usage_summary`) |
| `accept_task_eula` | Web UI: `describe_module` and `run_module` say when a license must be accepted, with the link |
| `create_directory`, `copy_file`, `move_file`, `rename_file`, `create_pipeline`, `get_job_permissions`, `set_job_permissions`, `unpin_module`, `get_all_tags`, `get_server_property`, `get_job_code_example`, `get_task_code_example`, `get_visualizer_input_files`, `get_visualizer_command_line` | Web UI (not planned for 2.x so far) |

---

## Development

```bash
git clone https://github.com/genepattern/genepattern-mcp.git
cd genepattern-mcp
uv venv --python 3.12 && source .venv/bin/activate
uv pip install -r requirements.txt && uv pip install -e .
python -m unittest discover -s tests -v   # no GenePattern server needed
```

[`CLAUDE.md`](CLAUDE.md) describes the code layout and the rules it follows. [`evals/`](evals/README.md)
checks how Claude uses the tools, with and without the skill, against mocked tools.

Found a bug or have an idea? [Open an issue](https://github.com/genepattern/genepattern-mcp/issues), or
ask on the [GenePattern forum](https://groups.google.com/g/genepattern-help).

---

## Citing this work

If GenePattern MCP helps your research, please cite the GenePattern platform:

Reich M, Liefeld T, Gould J, Lerner J, Tamayo P, Mesirov JP. [GenePattern 2.0](http://www.nature.com/ng/journal/v38/n5/full/ng0506-500.html). Nature Genetics 38 no. 5 (2006): pp500-501.

---

## License

Distributed under the **BSD 3-Clause License**. See [`LICENSE`](LICENSE).
