"""BM25-style sparse vectors for Qdrant's native keyword search.

Documents store BM25 term-frequency weights; Qdrant multiplies them by IDF at
query time (sparse vector modifier=IDF), so this process keeps no corpus
statistics and no in-memory index. Tokenization matches the legacy in-memory
BM25 index (lowercase [a-z0-9]+, no stemming), so English and Filipino/Taglish
terms are matched the same way as before.

Changing anything here (tokenizer, hashing, constants) requires rebuilding the
hybrid collection: python -m scripts.build_hybrid_index --recreate
"""

import re
import zlib
from collections import Counter

from qdrant_client.models import SparseVector

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_K1 = 1.2
_B = 0.75
# Typical chunk length in tokens (CHUNK_SIZE_WORDS defaults to 350 words).
_AVG_DOC_TOKENS = 350.0


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


def _token_index(token: str) -> int:
    # Stable across processes and restarts (unlike hash()), so query and
    # document vectors always agree on a token's dimension.
    return zlib.crc32(token.encode("utf-8"))


def document_vector(text: str) -> SparseVector:
    counts = Counter(_token_index(token) for token in tokenize(text))
    length = sum(counts.values())
    norm = _K1 * (1 - _B + _B * length / _AVG_DOC_TOKENS)
    indices = list(counts)
    values = [tf * (_K1 + 1) / (tf + norm) for tf in counts.values()]
    return SparseVector(indices=indices, values=values)


def query_vector(text: str) -> SparseVector:
    indices = sorted({_token_index(token) for token in tokenize(text)})
    return SparseVector(indices=indices, values=[1.0] * len(indices))
