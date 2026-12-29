import os
from pathlib import Path
import numpy as np

from data.gemini_rest import embed_gemini


class FaqRetriever:
    def __init__(self, md_path: str = "data/faq_pricelist.md"):
        raw = Path(md_path).read_text(encoding="utf-8") if Path(md_path).exists() else ""
        self.chunks = [c.strip() for c in raw.split("\n\n") if c.strip()]
        self.embeddings: np.ndarray | None = None
        self._embed_model = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
        self._init_embeddings()

    def _embed_batch(self, texts: list[str]) -> np.ndarray | None:
        vecs: list[list[float]] = []
        for text in texts:
            vec = embed_gemini(text, model=self._embed_model)
            if not vec:
                return None
            vecs.append(vec)
        mat = np.asarray(vecs, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True) + 1e-10
        return mat / norms

    def _init_embeddings(self):
        if not self.chunks or not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
            return
        try:
            self.embeddings = self._embed_batch(self.chunks)
        except Exception:
            self.embeddings = None

    def query(self, question: str, k: int = 2) -> list[str]:
        if not self.chunks:
            return []
        if self.embeddings is not None:
            try:
                q_raw = embed_gemini(question, model=self._embed_model)
                if q_raw:
                    q_vec = np.asarray(q_raw, dtype=np.float32)
                    q_vec = q_vec / (np.linalg.norm(q_vec) + 1e-10)
                    scores = self.embeddings @ q_vec
                    top_idx = np.argsort(scores)[::-1][:k]
                    return [self.chunks[int(i)] for i in top_idx]
            except Exception:
                pass

        q_tokens = {w.lower().strip("?.,!") for w in question.split() if len(w) > 2}
        scored = []
        for chunk in self.chunks:
            c_tokens = {w.lower().strip("?.,!") for w in chunk.split()}
            scored.append((len(q_tokens & c_tokens), chunk))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [c for _, c in scored[:k]]