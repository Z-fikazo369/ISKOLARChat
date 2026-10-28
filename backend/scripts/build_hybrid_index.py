"""Build (or resynchronize) the Qdrant hybrid collection from the legacy one.

Copies every chunk's payload and dense vector from QDRANT_COLLECTION into
QDRANT_HYBRID_COLLECTION and adds its sparse BM25 vector. No embedding
provider calls are made, and the legacy collection is only read, so the
current system keeps working and remains the rollback path.

Run from the backend dir:
    python -m scripts.build_hybrid_index             # create/update in place
    python -m scripts.build_hybrid_index --recreate  # drop and rebuild

Then set RETRIEVAL_MODE=qdrant_hybrid and restart the backend. Re-run after
changing services/sparse.py (with --recreate).
"""

import sys

from app.config import get_settings
from app.services import vectorstore


def main() -> None:
    recreate = "--recreate" in sys.argv
    s = get_settings()

    print(f"Reading chunks from legacy collection '{s.qdrant_collection}'...")
    chunks = vectorstore.scroll_all_chunks(with_vectors=True)
    print(f"  {len(chunks)} chunk(s) found.")

    action = "Recreating" if recreate else "Ensuring"
    print(f"{action} hybrid collection '{s.qdrant_hybrid_collection}'...")
    vectorstore.ensure_hybrid_collection(recreate=recreate)

    points = []
    skipped = 0
    for chunk in chunks:
        vector = chunk.pop("_vector", None)
        point_id = chunk.pop("id")
        if not isinstance(vector, list) or not vector:
            skipped += 1
            continue
        points.append(vectorstore.hybrid_point(point_id, vector, chunk))
    vectorstore.upsert_hybrid_points(points)
    print(f"  Upserted {len(points)} chunk(s) with dense + sparse vectors.")
    if skipped:
        print(f"  WARNING: skipped {skipped} chunk(s) without a dense vector.")

    hybrid_count = vectorstore.count_points(s.qdrant_hybrid_collection)
    legacy_count = vectorstore.count_points(s.qdrant_collection)
    print(f"\nLegacy: {legacy_count} chunk(s) | Hybrid: {hybrid_count} chunk(s)")
    if hybrid_count < legacy_count:
        print("NOT READY: the hybrid collection has fewer chunks than the legacy one.")
        raise SystemExit(1)
    if hybrid_count > legacy_count and not recreate:
        print(
            "Note: the hybrid collection has extra chunks (deleted while it was not "
            "being kept in sync). Run with --recreate for an exact copy."
        )
    print("READY: set RETRIEVAL_MODE=qdrant_hybrid and restart the backend.")


if __name__ == "__main__":
    main()
