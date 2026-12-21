# memgw

Shared long-term memory gateway for the owner's agents. Standalone (not part of project-a).

- Code `/opt/memgw/app/memgw`, venv `/opt/memgw/venv`, data `/var/lib/memgw/memgw.sqlite3`, models `/var/lib/memgw/models`
- Config `/etc/memgw/memgw.conf`, `/etc/memgw/hive-scope.toml` (owner-edited; deploy never overwrites). Secrets `/etc/memgw/secrets.env` (root:memgw 640, optional: service starts without it and answers 401).
- Listeners: internal `127.0.0.1:8821` (Bearer), public `127.0.0.1:8822` (Cloudflare Access JWT).
- Units: `memgw.service`, `memgw-distill.timer` (03:30) -> `memgw-distill.service`.
- MCP: hand-rolled minimal JSON-RPC at `POST /mcp` (the `mcp` SDK is not used).

## Deploy

For a single machine, use the [local installer](../README.md). For a fresh Debian host with systemd, Python 3.11+ and venv, review the files first. Run from this server folder on a new installation only. The first launch downloads an embedding model.

```sh
sudo useradd --system --home-dir /var/lib/memgw --shell /usr/sbin/nologin memgw
sudo install -d /opt/memgw/app /etc/memgw
sudo install -d -o memgw -g memgw -m 700 /var/lib/memgw
sudo cp -R memgw /opt/memgw/app/
sudo python3 -m venv /opt/memgw/venv
sudo /opt/memgw/venv/bin/python -m pip install -r requirements.txt
sudo install -m 644 etc/memgw.conf etc/hive-scope.toml /etc/memgw/
sudo install -m 755 bin/memgw bin/memgw-set-secrets /usr/local/bin/
sudo install -m 644 systemd/memgw.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo /usr/local/bin/memgw-set-secrets
sudo systemctl enable --now memgw.service
sudo systemctl status memgw.service
```

Connect a Streamable HTTP MCP host to `http://127.0.0.1:8821/mcp` with its own Authorization bearer header. For remote machines use a private SSH forward to that loopback port. Check `memory_whoami` before storing data. Do not copy token files into a repository. The optional distillation timer is excluded from this setup.

## Secrets
Use `sudo memgw-set-secrets` on a fresh installation. It generates per-client tokens, writes the environment file and restarts the service. Token files under `/etc/memgw/clients` default to root-only. Provision only the matching token to each client through a private secret store. Re-provision after regeneration. Existing deployments should review ownership changes before running the script.

Codex, Gemini and local-model tokens allow search and save without archive or edit access. The optional Cloudflare listener must sit behind a correctly configured Access policy. Keep the bearer listener on loopback. Never publish its port directly.

## Operate
- `MEMGW_TOKEN=... memgw search "query" -n homelab` (owner CLI, `/usr/local/bin/memgw`)
- Tests: `cd /opt/memgw/app && sudo -u memgw /opt/memgw/venv/bin/python -m unittest tests.test_memgw -v`
- Benchmark: `sudo -u memgw env PYTHONPATH=/opt/memgw/app /opt/memgw/venv/bin/python /opt/memgw/app/tests/bench.py`
- Distillation model name in memgw.conf is unverified; set it to a model the router serves.
- Never VACUUM the DB (FTS content table is keyed by implicit rowid).
