# Shared AI memory · memgw

Save a decision in Claude Code and recall it tomorrow in Codex, Gemini CLI, Google Antigravity, Claude Desktop or a local model host. Each client launches a small [MCP](https://modelcontextprotocol.io/) server over standard input and output. All clients under the same OS account share one SQLite database.

**Local by default.** No account, API key, GPU, background daemon or open port is required for the memory service. Installation downloads Python packages. The local server makes no network requests. Your AI client can still send retrieved text to its model provider.

## Install in five minutes

[Download the repository ZIP](https://github.com/Tom-Law-Sec/Projects/archive/refs/heads/main.zip), extract it somewhere permanent and open a terminal in `Projects-main/ai-long-term-memory`. Or fetch just this folder with Git.

```sh
git clone --depth 1 --filter=blob:none --sparse https://github.com/Tom-Law-Sec/Projects.git
cd Projects
git sparse-checkout set ai-long-term-memory
cd ai-long-term-memory
```

Install [Python 3.11 or newer](https://www.python.org/downloads/) with pip and venv. Run one command. Replace `codex` with the label below for your first app.

**Windows PowerShell**

```powershell
py -3 local/install.py codex --check
```

**macOS or Linux**

```sh
python3 local/install.py codex --check
```

The installer creates `local/.venv`, runs a temporary cross-client MCP test and prints a configuration block. It leaves existing settings alone. Run it again for each additional client, omitting `--check`. The output contains your local paths. Keep it private.

## Connect your clients

Merge the printed entry into existing settings. Keep other servers and avoid duplicate top-level keys. Restart the client and allow the tools you want. If a sandbox cannot access the database, grant only the needed local paths.

| Installer label | Where to put the output |
| --- | --- |
| `codex` | [Codex](https://developers.openai.com/codex/mcp/) user file `~/.codex/config.toml`. Merge the TOML section. |
| `claude-code` | [Claude Code](https://code.claude.com/docs/en/mcp) user scope. Run `claude mcp add --transport stdio --scope user memgw -- "PYTHON" "SCRIPT" --client claude-code` using the printed command and first argument for PYTHON and SCRIPT. Use actual paths, with single backslashes on Windows. Alternatively merge the JSON into an untracked project `.mcp.json`. |
| `claude-desktop` | [Claude Desktop chat](https://modelcontextprotocol.io/quickstart/user) → Settings → Developer → Edit Config. Merge into `claude_desktop_config.json` and fully quit and reopen. |
| `gemini` | [Gemini CLI](https://geminicli.com/docs/tools/mcp-server/) user file `~/.gemini/settings.json`. |
| `antigravity` | [Google Antigravity](https://antigravity.google/docs/mcp/) → MCP Servers → Copy Config File Path. Merge into the active `mcp_config.json`, typically `~/.gemini/config/mcp_config.json`. |
| `opencode` | [OpenCode](https://opencode.ai/docs/mcp-servers/) → merge the generated `mcp` section into `opencode.json`. Select your own tool-capable local model. |
| `local` | Any local host accepting stdio MCP. Use the JSON or copy the executable and argument list into its UI. A model file alone cannot launch tools. |

**Claude in a browser** requires a reachable remote connector. Desktop settings do not give the website access to local files. The [advanced HTTP gateway](server/README.md) provides a separate `/mcp` endpoint. A browser deployment needs your own HTTPS service and compatible authentication. The sample Access JWT check alone does not implement a connector OAuth flow. Never expose the internal bearer listener. Browser sign-in was not tested.

## Give the assistant a memory routine

Copy [these instructions](local/RULES.md) into your assistant's persistent instructions, such as AGENTS.md, CLAUDE.md or GEMINI.md. The client decides whether to invoke tools. A client without persistent instructions may need an explicit request each time. This local setup does not record transcripts or install hooks.

Try it with two different clients.

1. In the first, ask “Use memory_store in project orchard to save a decision titled Label colour with body Use saffron. Show the verification result.”
2. In a fresh session in another client, ask “Use memory_search with namespace orchard and q saffron. What colour was chosen and which client saved it?”
3. Repeat with namespace meadow. On a fresh database it should return no results.

The included check starts real MCP processes using each generated configuration and verifies identity, persistence, invalid input handling and project separation. It does not launch the branded apps or test provider accounts.

## Data and maintenance

- The local file is `~/.memgw/local.sqlite3`. Set `MEMGW_HOME` to the same absolute private directory in every client to relocate it. Use a local disk. Avoid syncing a live SQLite database.
- Text is stored unencrypted. Use a protected OS account and disk encryption. All connected clients can read all projects. Namespaces organize results and are not access controls. Use separate directories for separate trust boundaries.
- Search matches all supplied words within one namespace, newest first. Each body fits 580 characters. This lightweight mode has no embeddings or raw archive.
- To back up, close all connected clients and copy the whole data directory. To uninstall, remove the client entries and the downloaded folder. Delete the data directory separately only if you intend to erase your memories.
- After an update, rerun the installer with `--upgrade --check`. If you moved the folder, recreate the virtual environment and regenerate the entries.

## Multiple machines and advanced integrations

[Server deployment](server/README.md) · [Client adapters](clients/README.md) · [Original architecture](SPEC.md)

The optional HTTP gateway supports bearer identities, vector and keyword search, and optional transcript archival and distillation. It has a separate database and broader search rules. For one shared history across devices, point every compatible host at the same self-hosted HTTP gateway. There is no automatic sync between modes. Review the older hooks and replace all example settings before enabling them.

[MIT license](../LICENSE)
