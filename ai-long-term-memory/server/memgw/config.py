import os
import tomllib

DEFAULTS = {
    "db": {"path": "/var/lib/memgw/memgw.sqlite3", "models": "/var/lib/memgw/models"},
    "namespaces": {"allowed": ["project-a", "vela", "project-b", "project-c", "project-d", "homelab", "general"]},
    "hive_scope_path": "/etc/memgw/hive-scope.toml",
    "listen": {"internal": ["127.0.0.1:8821", "100.64.0.10:8821"], "public": ["127.0.0.1:8822"]},
    "cloudflare": {
        "issuer": "https://your-team.cloudflareaccess.com",
        "jwks_url": "https://your-team.cloudflareaccess.com/cdn-cgi/access/certs",
        "aud": "<your-access-app-aud-tag>",
    },
    "search": {"rerank": False},
    # model name is UNVERIFIED: check the router's model list before relying on distillation
    "distill": {"url": "http://127.0.0.1:18890/v1/chat/completions", "model": "qwen"},
}


def load_config(path=None):
    path = path or os.environ.get("MEMGW_CONF", "/etc/memgw/memgw.conf")
    cfg = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    if os.path.exists(path):
        with open(path, "rb") as f:
            for k, v in tomllib.load(f).items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
    return cfg


def hive_targets(path, _c={}):
    """Owner-only file; re-read on mtime change. Memory content can never add a target."""
    try:
        m = os.stat(path).st_mtime
    except OSError:
        return []
    if _c.get(path, (None,))[0] != m:
        with open(path, "rb") as f:
            _c[path] = (m, [str(t) for t in tomllib.load(f).get("targets", [])])
    return _c[path][1]
