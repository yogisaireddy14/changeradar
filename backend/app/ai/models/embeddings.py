"""Configurable real embeddings through LangChain integrations."""
from functools import lru_cache

from app.core.config import settings


@lru_cache(maxsize=4)
def get_embedding_model():
    provider = settings.embedding_provider.lower()

    if provider == "ollama":
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(
            model=settings.embedding_model,
            base_url=settings.embedding_base_url or settings.llm_base_url,
        )

    if provider in {"huggingface", "sentence_transformers"}:
        try:
            from langchain_huggingface import HuggingFaceEmbeddings
        except ImportError as exc:
            raise RuntimeError(
                "Hugging Face embeddings require langchain-huggingface and sentence-transformers. "
                "Install the optional dependency with: python -m pip install sentence-transformers"
            ) from exc

        return HuggingFaceEmbeddings(
            model_name=settings.embedding_model,
            model_kwargs={"device": settings.embedding_device},
            encode_kwargs={"normalize_embeddings": True},
        )

    if provider == "hashing":
        # Offline, dependency-free lexical/sub-word embeddings for networks that block model
        # downloads. Lower semantic quality than a neural model; select it explicitly.
        return HashingEmbeddings()

    raise ValueError(
        f"Unsupported EMBEDDING_PROVIDER '{provider}'. "
        "Use 'ollama', 'huggingface' or 'hashing'."
    )


class HashingEmbeddings:
    """Feature-hashing embeddings (identifier-aware word + character trigram features, 768 dims)."""

    dim = 768

    @staticmethod
    def _tokens(text: str) -> list[str]:
        import re
        out = []
        for raw in re.findall(r"[A-Za-z0-9_]+", text):
            parts = [p.lower() for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", raw)] or [raw.lower()]
            out += parts + ([raw.lower()] if len(parts) > 1 else [])
        return [t for t in out if len(t) > 1]

    def _vector(self, text: str) -> list[float]:
        import hashlib
        import math
        vec = [0.0] * self.dim
        tokens = self._tokens(text)
        feats: dict[str, float] = {}
        for t in tokens:
            feats["w:" + t] = feats.get("w:" + t, 0.0) + 1.0
            padded = f"#{t}#"
            for i in range(len(padded) - 2):
                feats["c:" + padded[i:i + 3]] = feats.get("c:" + padded[i:i + 3], 0.0) + 0.35
        for a, b in zip(tokens, tokens[1:]):
            feats[f"b:{a}_{b}"] = feats.get(f"b:{a}_{b}", 0.0) + 0.5
        for feat, weight in feats.items():
            h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
            vec[h % self.dim] += (1.0 if (h >> 63) & 1 else -1.0) * math.sqrt(weight)
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)
