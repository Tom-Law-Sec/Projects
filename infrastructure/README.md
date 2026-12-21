# Private service infrastructure

I put Caddy in front of Vaultwarden, Nextcloud and Uptime Kuma so that only one HTTPS port needs to be reachable from the host. Docker publishes it on loopback. Nextcloud connects to PostgreSQL and Redis on a separate network.

[Service diagram](diagrams/architecture.mmd) · [Compose definition](labs/core/compose.yaml) · [Caddy routes](labs/core/Caddyfile)

## Run a local instance

Use a fresh Linux environment with Python 3.11+, Docker and the Compose plugin. Run from this directory. The generator creates private credentials once and refuses to overwrite an existing file.

```bash
python3 scripts/init_env.py
cd labs/core
docker compose config -q
docker compose config --lock-image-digests -o compose.images.yaml
chmod +x lab.sh
bash lab.sh up -d caddy vaultwarden uptime-kuma
bash lab.sh ps
```

Check the private HTTPS route from the same host after Caddy starts. The command trusts the generated **public** root certificate only for this request.

```bash
curl --resolve check.lab.test:8443:127.0.0.1 \
  --cacert data/caddy/caddy/pki/authorities/local/root.crt \
  https://check.lab.test:8443/healthz
```

For browser use, map the desired hostnames from the Caddyfile to loopback in an isolated environment and trust the local CA there. Protect its private key. Vaultwarden registration starts disabled. Run `bash lab.sh up -d` to include Nextcloud and its dependencies. Use `bash lab.sh down` to stop the stack. Persistent files stay under `data/`.

## Verification and operations

From the infrastructure directory, run `python3 -m unittest discover -s tests -v`. The tests cover configuration constraints, secret generation and publication checks. They do not deploy containers.

The [backup script](scripts/backup_core.sh) stops services for a cold backup and needs a separately initialized restic repository. Review paths and plan downtime before use. The [SSH guard](labs/hardening/) and [routing templates](labs/proxy/) are independent reference configurations. Keep recovery access available when changing network policy.
