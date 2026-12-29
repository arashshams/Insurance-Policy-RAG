"""
multi_index.py — build the two-document demo index (PLAN.md M6 step 2).

app/demo_index_multi/ holds the sample policy and the FICTIONAL Schedule of
Benefits (data/fictional/schedule_of_benefits.pdf). The single-document demo
index (app/demo_index/) is left exactly as it is.

The policy's chunks are COPIED from app/demo_index/ with their stored
embeddings, so they need no API calls and are identical to the ones every
committed report measured (ids doc_0..., same text, same vectors); they get
doc_id "policy". Only the schedule is embedded (about 14 calls), as document
"schedule" with chunk ids sched_0, sched_1, ...

The schedule is split into ONE CHUNK PER SECTION, at its own headings (from
data/fictional/schedule_of_benefits.md), each starting with its heading path
("Schedule of Benefits > 1. Health care benefits > Paramedical services").
Page-sized chunks mixed every benefit together: the first agent evaluation
(2026-12-29) found nothing close enough for "Which plan am I on?" (0.402)
and the model refused "most per massage visit?" although the page was
retrieved.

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
SCHEDULE_MD = SCHEDULE_PDF.with_suffix(".md")
# The PDF's running header/footer (scripts/make_fictional_schedule_pdf.py).
LABEL_PREFIX = "FICTIONAL TEST DOCUMENT - not issued by any insurer"
SCHEDULE_DOC_ID = "schedule"
SCHEDULE_ID_PREFIX = "sched"
SCHEDULE_SOURCE_NAME = "fictional_schedule_of_benefits.pdf"


def headings_of(markdown: str) -> list[tuple[int, str]]:
    """(level, text) of every #/##/### heading of the Markdown source."""
    out = []
    for line in markdown.splitlines():
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            out.append((level, line.lstrip("#").strip()))
    return out


def section_chunks(pages: list[dict], headings: list[tuple[int, str]],
                   source_name: str = SCHEDULE_SOURCE_NAME, doc_id: str = SCHEDULE_DOC_ID,
                   id_prefix: str = SCHEDULE_ID_PREFIX) -> list[dict]:
    """One chunk per section of the extracted PDF pages: a new chunk starts at
    every line that is exactly a heading of the source; the running label
    lines are dropped. Each chunk's text starts with its heading path, e.g.
    "Schedule of Benefits > 2. Dental benefit", so a short question about a
    section still lands near it. No tokenizer needed."""
    by_text = {text: level for level, text in headings}
    path: list[tuple[int, str]] = []
    chunks: list[dict] = []
    current: dict | None = None

    def close():
        if current and current["body"]:
            crumbs = " > ".join(["Schedule of Benefits"] + [t for lvl, t in path if lvl > 1])
            chunks.append({"id": f"{id_prefix}_{len(chunks)}",
                           "text": crumbs + "\n" + "\n".join(current["body"]),
                           "page": current["page"], "source": source_name, "doc_id": doc_id})

    for pg in pages:
        for raw in (pg.get("text") or "").splitlines():
            line = raw.strip()
            if not line or line.startswith(LABEL_PREFIX):
                continue
            if line in by_text:
                close()
                level = by_text[line]
                path = [(lvl, t) for lvl, t in path if lvl < level] + [(level, line)]
                current = {"page": pg["page"], "body": []}
            elif current is not None:
                current["body"].append(line)
    close()
    return chunks


def schedule_chunks(pdf: str | Path = SCHEDULE_PDF, md: str | Path = SCHEDULE_MD) -> list[dict]:
    pages = rp.extract_pages(str(pdf))
    return section_chunks(pages, headings_of(Path(md).read_text(encoding="utf-8")))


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
                             id_prefix=SCHEDULE_ID_PREFIX, source_name=SCHEDULE_SOURCE_NAME,
                             chunks=schedule_chunks(schedule_pdf))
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
