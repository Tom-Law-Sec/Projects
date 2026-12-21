import numpy as np


class Embedder:
    """Lazy fastembed wrapper; vectors are L2-normalised float32."""

    def __init__(self, cache_dir="/var/lib/memgw/models"):
        self.cache_dir, self.m = cache_dir, None

    def load(self):
        if self.m is None:
            from fastembed import TextEmbedding
            self.m = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=self.cache_dir)
        return self

    def __call__(self, texts):
        v = np.array(list(self.load().m.embed(list(texts))), dtype=np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)


def load_reranker(cache_dir):
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    ce = TextCrossEncoder("Xenova/ms-marco-MiniLM-L-6-v2", cache_dir=cache_dir)
    return lambda q, docs: list(ce.rerank(q, docs))
