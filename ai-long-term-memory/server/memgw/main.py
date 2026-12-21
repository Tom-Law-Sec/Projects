import asyncio
import os
import signal

import uvicorn

from .api import build_app
from .auth import Auth
from .config import load_config
from .embed import Embedder, load_reranker
from .store import Store


def make_store(cfg):
    emb = Embedder(cfg["db"]["models"]).load()  # load once, before serving
    rr = load_reranker(cfg["db"]["models"]) if cfg["search"]["rerank"] else None
    return Store(cfg["db"]["path"], emb, rr)


async def serve():
    cfg = load_config()
    store, auth = make_store(cfg), Auth(os.environ, cfg)
    apps = {r: build_app(r, store, auth, cfg) for r in ("internal", "public")}
    servers = []
    for r, addrs in cfg["listen"].items():
        for a in addrs:
            h, p = a.rsplit(":", 1)
            if h in ("0.0.0.0", "::", ""):
                raise SystemExit("refusing wildcard bind")
            s = uvicorn.Server(uvicorn.Config(apps[r], host=h, port=int(p), log_level="warning", access_log=False, lifespan="off"))
            s.install_signal_handlers = lambda: None
            servers.append(s)

    def stop():
        for s in servers:
            s.should_exit = True

    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop)
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(serve())
