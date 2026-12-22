"""
multi_index.py — build the two-document demo index (PLAN.md M6 step 2).

app/demo_index_multi/ holds the sample policy and the FICTIONAL Schedule of
Benefits (data/fictional/schedule_of_benefits.pdf). The single-document demo
index (app/demo_index/) is left exactly as it is.

The policy's chunks are COPIED from app/demo_index/ with their stored
embeddings, so they need no API calls and are identical to the ones every
committed report measured (ids doc_0..., same text, same vectors); they get
doc_id "policy". Only the schedule is embedded (a handful of calls), as
document "schedule" with chunk ids sched_0, sched_1, ...

CLI (from the repo root; needs GEMINI_API_KEY for the schedule's embeddings):
    python -m src.multi_index            # make build-multi-index
    python -m src.multi_index --force    # replace an existing multi index
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import rag_pipeline as rp  # noqa: E402

SINGLE_INDEX = REPO_ROOT / "app" / "demo_index"
MULTI_INDEX = REPO_ROOT / "app" / "demo_index_multi"
SCHEDULE_PDF = REPO_ROOT / "data" / "fictional" / "schedule_of_benefits.pdf"
SCHEDULE_DOC_ID = "schedule"
SCHEDULE_ID_PREFIX = "sched"
SCHEDULE_SOURCE_NAME = "fictional_schedule_of_benefits.pdf"


def _chunk_number(chunk_id: str) -> tuple[str, int]:
    prefix, _, n = chunk_id.rpartition("_")
    return prefix, int(n) if n.isdigit() else -1


def copy_collection(src, persist_dir: str | Path, collection_name: str = rp.COLLECTION_NAME,
                    doc_id: str = rp.DEFAULT_DOC_ID):
    """Copy every chunk of `src` (text, metadata, stored embedding) into a new
    on-disk collection, labelling chunks without a doc_id as `doc_id`. No
    embedding calls. Replaces a collection of the same name in persist_dir."""
    import chromadb

    got = src.get(include=["documents", "metadatas", "embeddings"])
    order = sorted(range(len(got["ids"])), key=lambda i: _chunk_number(got["ids"][i]))
    client = chromadb.PersistentClient(path=str(persist_dir), settings=rp._chroma_settings())
    try:
        client.delete_collection(collection_name)
    except Exception:
        pass
    dst = client.create_collection(name=collection_name, metadata={"hnsw:space": "cosine"})
    if order:
        dst.add(
            ids=[got["ids"][i] for i in order],
            documents=[got["documents"][i] for i in order],
            metadatas=[{**(got["metadatas"][i] or {}),
                        "doc_id": (got["metadatas"][i] or {}).get("doc_id") or doc_id}
                       for i in order],
            embeddings=[[float(x) for x in got["embeddings"][i]] for i in order],
        )
    return dst


def build_multi_index(single_dir: str | Path = SINGLE_INDEX,
                      out_dir: str | Path = MULTI_INDEX,
                      schedule_pdf: str | Path = SCHEDULE_PDF):
    """Copy the policy from the single-document index, then add the fictional
    schedule. Returns (collection, schedule_chunks)."""
    src = rp.load_persistent_collection(persist_dir=str(single_dir))
    dst = copy_collection(src, out_dir)
    chunks = rp.add_document(dst, str(schedule_pdf), doc_id=SCHEDULE_DOC_ID,
                             id_prefix=SCHEDULE_ID_PREFIX, source_name=SCHEDULE_SOURCE_NAME)
    return dst, chunks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the two-document demo index (M6).")
    ap.add_argument("--out", default=str(MULTI_INDEX))
    ap.add_argument("--force", action="store_true", help="replace an existing multi index")
    args = ap.parse_args(argv)

    out = Path(args.out)
    if out.exists() and any(out.iterdir()):
        if not args.force:
            print(f"error: {out} already exists; use --force to rebuild it.", file=sys.stderr)
            return 2
        shutil.rmtree(out)
    if not SCHEDULE_PDF.exists():
        print(f"error: {SCHEDULE_PDF} is missing; run "
              "python scripts/make_fictional_schedule_pdf.py", file=sys.stderr)
        return 2
    try:
        rp._read_api_key()
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    col, chunks = build_multi_index(out_dir=out)
    docs = rp.documents_in(col)
    print(f"Built {out}: {col.count()} chunks, documents {docs}; "
          f"schedule chunks: {', '.join(c['id'] for c in chunks)}.")
    print("Before committing, run `git restore app/demo_index/` (reading it can touch "
          "its files).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
