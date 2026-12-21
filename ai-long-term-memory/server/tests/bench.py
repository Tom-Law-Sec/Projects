"""Latency micro-benchmark: temp DB, real embedder. Run as user memgw: python tests/bench.py"""
import random
import statistics
import sys
import tempfile
import time

from memgw.embed import Embedder
from memgw.store import Store

random.seed(1)
V = ["router", "docker", "sqlite", "token", "backup", "nginx", "python", "tunnel", "gpu", "model", "cache", "latency", "config",
     "secret", "deploy", "kernel", "disk", "ssl", "dns", "queue", "worker", "timeout", "retry", "index", "schema", "login", "proxy"]
text = lambda n: " ".join(random.choice(V) + str(random.randint(0, 40)) for _ in range(n))
emb = Embedder(sys.argv[1] if len(sys.argv) > 1 else "/var/lib/memgw/models").load()
with tempfile.TemporaryDirectory() as d:
    s = Store(d + "/b.db", emb)
    docs = [(text(6), text(60)) for _ in range(2000)]
    t = time.time()
    vecs = emb([a + "\n" + b for a, b in docs])
    for (a, b), v in zip(docs, vecs):
        s.add("general", "note", a, b, "", "bench", "client", vec=v)
    print("insert 2000: %.1fs" % (time.time() - t))
    qs = [text(5) for _ in range(500)]  # distinct -> no query-cache hits
    pct = lambda xs: "p50=%.1fms p95=%.1fms" % (statistics.median(xs), statistics.quantiles(xs, n=20)[18])
    for label in ("cold-query (embed+search)", "warm-query (cached embedding)"):
        lat = []
        for q in qs:
            t = time.perf_counter()
            s.search(q, ["general"], 5)
            lat.append((time.perf_counter() - t) * 1000)
        print(label, pct(lat))
