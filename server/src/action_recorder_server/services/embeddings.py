from __future__ import annotations

import re

from ..config import get_settings
from .openai_client import get_openai

_SECRET = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
_BATCH_SIZE = 64


def redact_secrets(text: str) -> str:
    return _SECRET.sub("sk-redacted", text)


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed texts with the configured OpenAI embedding model.

    Inputs are sent in batches. The returned vectors follow the input order.
    The API key is never logged.
    """
    if not texts:
        return []
    settings = get_settings()
    client = get_openai()
    model = settings.openai_embedding_model
    ordered: list[list[float] | None] = [None] * len(texts)
    for start in range(0, len(texts), _BATCH_SIZE):
        batch = texts[start : start + _BATCH_SIZE]
        response = client.embeddings.create(model=model, input=batch)
        for item in response.data:
            ordered[start + item.index] = list(item.embedding)
    if any(vector is None for vector in ordered):
        raise RuntimeError("Embedding response did not include every input")
    return [vector for vector in ordered if vector is not None]
