"""
Offline tests for the two-document demo index (PLAN.md M6 step 2): the
fictional Schedule of Benefits and src/multi_index.py. No API key: the
schedule's embeddings are faked; the policy's are copied.
"""

import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

chromadb = pytest.importorskip("chromadb")
pytest.importorskip("openai")

from src import multi_index as mi  # noqa: E402
from src import rag_pipeline as rp  # noqa: E402

MD = REPO_ROOT / "data" / "fictional" / "schedule_of_benefits.md"


def _fake_embed(text, dim=8):
    v = [float(text.lower().count(ch)) for ch in "aeioustrn"[:dim]]
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]


def test_schedule_pdf_is_labelled_fictional_on_every_page_and_matches_its_source():
    pages = rp.extract_pages(str(mi.SCHEDULE_PDF))
    assert pages and all("FICTIONAL TEST DOCUMENT" in p["text"] for p in pages)
    text = " ".join(" ".join(p["text"].split()) for p in pages)
    headings = [line.lstrip("#").strip() for line in MD.read_text(encoding="utf-8").splitlines()
                if line.startswith("#")]
    missing = [h for h in headings if h not in text]
    assert not missing, f"PDF is out of date with the Markdown (run the script): {missing}"
    assert not re.search(r"manulife|flexcare", MD.read_text(encoding="utf-8"), re.I)


def _single_index(path):
    client = chromadb.PersistentClient(path=str(path), settings=rp._chroma_settings())
    col = client.create_collection(rp.COLLECTION_NAME, metadata={"hnsw:space": "cosine"})
    texts = ["Physiotherapy is covered.", "See your Schedule of Benefits.", "Dental care."]
    col.add(ids=["doc_10", "doc_2", "doc_0"], documents=texts,
            metadatas=[{"page": 3, "source": "policy.pdf"}, {"page": 7, "source": "policy.pdf"},
                       {"page": 1, "source": "policy.pdf"}],
            embeddings=[_fake_embed(t) for t in texts])
    return col


def test_copy_keeps_text_and_embeddings_and_labels_the_policy(tmp_path):
    src = _single_index(tmp_path / "single")
    dst = mi.copy_collection(src, tmp_path / "multi")
    ids = ["doc_0", "doc_2", "doc_10"]
    got = dst.get(ids=ids, include=["documents", "metadatas", "embeddings"])
    before = src.get(ids=ids, include=["documents", "metadatas", "embeddings"])
    assert sorted(got["ids"]) == sorted(ids) and dst.count() == 3
    a = {i: (d, list(map(float, e))) for i, d, e in
         zip(got["ids"], got["documents"], got["embeddings"])}
    b = {i: (d, list(map(float, e))) for i, d, e in
         zip(before["ids"], before["documents"], before["embeddings"])}
    for i in ids:
        assert a[i][0] == b[i][0] and a[i][1] == pytest.approx(b[i][1])
    metas = dict(zip(got["ids"], got["metadatas"]))
    assert {m["doc_id"] for m in metas.values()} == {"policy"} and metas["doc_2"]["page"] == 7


def test_build_adds_only_the_schedule_as_a_second_document(monkeypatch, tmp_path):
    _single_index(tmp_path / "single")
    embedded = []

    def fake_embed_texts(texts, **_):
        embedded.extend(texts)
        return [_fake_embed(t) for t in texts]

    monkeypatch.setattr(rp, "embed_texts", fake_embed_texts)
    monkeypatch.setattr(rp, "embed_query", lambda text, client=None: _fake_embed(text))
    monkeypatch.setattr(rp, "chunk_pages", lambda pages, source_name, doc_id, id_prefix: [
        {"id": f"{id_prefix}_{i}", "text": p["text"], "page": p["page"],
         "source": source_name, "doc_id": doc_id} for i, p in enumerate(pages)])
    col, chunks = mi.build_multi_index(tmp_path / "single", tmp_path / "multi")
    assert rp.documents_in(col) == ["policy", "schedule"]
    assert [c["id"] for c in chunks] == ["sched_0", "sched_1"][:len(chunks)] and chunks
    assert embedded == [c["text"] for c in chunks]  # the policy was not re-embedded
    hits = rp.retrieve_top_k(col, "Schedule of Benefits", k=8, threshold=2.0,
                             doc_ids=["schedule"])
    assert hits and all(h["id"].startswith("sched_") for h in hits)
    assert all(h["metadata"]["source"] == mi.SCHEDULE_SOURCE_NAME for h in hits)


def test_cli_refuses_to_overwrite_without_force(tmp_path, capsys):
    out = tmp_path / "multi"
    out.mkdir()
    (out / "x").write_text("keep")
    assert mi.main(["--out", str(out)]) == 2 and (out / "x").exists()
    assert "--force" in capsys.readouterr().err


@pytest.mark.skipif(not mi.MULTI_INDEX.exists(), reason="two-document index not built yet")
def test_committed_multi_index_holds_the_policy_unchanged_plus_the_schedule():
    multi = rp.load_persistent_collection(persist_dir=str(mi.MULTI_INDEX))
    single = rp.load_persistent_collection(persist_dir=str(mi.SINGLE_INDEX))
    assert rp.documents_in(multi) == ["policy", "schedule"]
    pol = multi.get(where={"doc_id": "policy"}, include=["documents"])
    ref = single.get(ids=pol["ids"], include=["documents"])
    assert len(pol["ids"]) == single.count() and pol["documents"] == ref["documents"]
    sched = multi.get(where={"doc_id": "schedule"})
    assert sched["ids"] and all(i.startswith("sched_") for i in sched["ids"])
