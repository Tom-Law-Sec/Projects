# memgw

Shared long-term memory gateway for the owner's agents. Standalone (not part of project-a).

- Code `/opt/memgw/app/memgw`, venv `/opt/memgw/venv`, data `/var/lib/memgw/memgw.sqlite3`, models `/var/lib/memgw/models`
- Config `/etc/memgw/memgw.conf`, `/etc/memgw/hive-scope.toml` (owner-edited; deploy never overwrites). Secrets `/etc/memgw/secrets.env` (root:memgw 640, optional: service starts without it and answers 401).
- Listeners: internal `127.0.0.1:8821` + `100.64.0.10:8821` (Bearer), public `127.0.0.1:8822` (Cloudflare Access JWT).
- Units: `memgw.service`, `memgw-distill.timer` (03:30) -> `memgw-distill.service`.
- MCP: hand-rolled minimal JSON-RPC at `POST /mcp` (the `mcp` SDK is not used).

## Deploy

## Secrets
`sudo memgw-set-secrets [--rotate]` generates the 7 internal tokens, prompts silently for owner email, the six
Cloudflare service-token Client IDs, a test token (Client ID + Secret), and a router-key file path; writes
secrets.env atomically and restarts only memgw.service.
Router key source (path only): the project-a model router key used by `paperless-ai-relay.service` is loaded via
`LoadCredential=router-key:/etc/project-a-router/key`. Enter `d` at the router-key prompt to import it.
(`hybrid-qwen-proxy.service` uses `/etc/hybrid-qwen/proxy.json`, not inspected.)
Per-client token files: `/etc/memgw/clients/<name>.token` (mode 600; owner `server` for claude-code-server, `ada`/`vela`
if such local users exist, otherwise root: copy by hand). Clients use `MEMGW_URL` + `MEMGW_TOKEN`.

## Operate
- `MEMGW_TOKEN=... memgw search "query" -n homelab` (owner CLI, `/usr/local/bin/memgw`)
- Tests: `cd /opt/memgw/app && sudo -u memgw /opt/memgw/venv/bin/python -m unittest tests.test_memgw -v`
- Benchmark: `sudo -u memgw env PYTHONPATH=/opt/memgw/app /opt/memgw/venv/bin/python /opt/memgw/app/tests/bench.py`
- Distillation model name in memgw.conf is unverified; set it to a model the router serves.
- Never VACUUM the DB (FTS content table is keyed by implicit rowid).
