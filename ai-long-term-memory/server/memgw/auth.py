import hashlib
import hmac
import time

import httpx
import jwt

SAVE = ("codex", "gemini", "local-model")
RW = ("claude-code-server", "claude-code-desktop", "ada", "vela", "opencode", "antigravity")
AGENTS = ("ada", "vela", "opencode", "antigravity")


def scope_of(client):
    # "save" = search + store only: no edit, delete, list, export or archive (owner dropped the review step 2026-12-20)
    return "owner" if client == "owner" else "save" if client in SAVE + ("claude-chat",) else "rw"


def trust_of(client, autonomous=False):
    if client == "owner":
        return "owner"
    return "agent" if autonomous or client in AGENTS else "client"


def _env(env, name):
    return (env.get(name) or "").strip()  # empty values are ignored: they must never match anything


class Auth:
    def __init__(self, env, cfg, jwks_fetch=None):
        d = lambda s: hashlib.sha256(s.encode()).digest()
        self.tokens = {}
        for c in RW + SAVE + ("owner",):
            t = _env(env, "MEMGW_TOKEN_" + c.upper().replace("-", "_"))
            if t:
                self.tokens[d(t)] = c
        self.cf_ids = {}
        for c in RW + SAVE:
            i = _env(env, "MEMGW_CF_ID_" + c.upper().replace("-", "_"))
            if i:
                self.cf_ids[i] = c
        self.owner_email = _env(env, "MEMGW_OWNER_EMAIL").lower()
        self.cf = cfg["cloudflare"]
        self.fetch = jwks_fetch or (lambda: httpx.get(self.cf["jwks_url"], timeout=5).json())
        self.keys, self.fetched = {}, 0.0
        self._d = d

    def bearer(self, token):
        if not token:
            return None
        h, found = self._d(token), None
        for dig, c in self.tokens.items():  # no early exit
            if hmac.compare_digest(h, dig):
                found = c
        return found

    def _key(self, kid):
        age = time.time() - self.fetched
        if (kid not in self.keys and age > 30) or age > 3600:
            try:
                self.keys = {k["kid"]: jwt.PyJWK(k).key for k in self.fetch()["keys"]}
                self.fetched = time.time()
            except Exception:
                self.fetched = time.time() - 3570  # back off ~30s
        return self.keys.get(kid)

    def claims(self, token):
        """Validated Cloudflare Access claims or None."""
        try:
            key = self._key(jwt.get_unverified_header(token).get("kid"))
            if key is None:
                return None
            return jwt.decode(token, key, algorithms=["RS256"], audience=self.cf["aud"], issuer=self.cf["issuer"],
                              leeway=60, options={"require": ["exp", "iss", "aud"]})
        except Exception:
            return None

    def public_client(self, claims):
        cn = claims.get("common_name")
        if cn and cn in self.cf_ids:
            return self.cf_ids[cn]
        em = str(claims.get("email") or "").strip().lower()
        if em and self.owner_email and hmac.compare_digest(em.encode(), self.owner_email.encode()):
            return "claude-chat"
        return None
