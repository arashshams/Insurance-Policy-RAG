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
    col, chunks = mi.build_multi_index(tmp_path / "single", tmp_path / "multi")
    assert rp.documents_in(col) == ["policy", "schedule"]
    assert [c["id"] for c in chunks] == [f"sched_{i}" for i in range(len(chunks))]
    assert len(chunks) == len(mi.schedule_chunks()) > 2  # one per section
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


def test_schedule_is_split_into_one_chunk_per_section():
    chunks = mi.schedule_chunks()
    heads = [text for _, text in mi.headings_of(mi.SCHEDULE_MD.read_text(encoding="utf-8"))]
    first = [c["text"].splitlines()[0] for c in chunks]
    # every chunk starts with its heading path; sections with a body each get one chunk
    assert all(f.startswith("Schedule of Benefits") for f in first)
    assert "Schedule of Benefits > 1. Health care benefits > Paramedical services" in first
    assert "Schedule of Benefits > 2. Dental benefit" in first
    assert len(chunks) == len(heads) - 1  # "1. Health care benefits" has no body of its own
    assert all(mi.LABEL_PREFIX not in c["text"] for c in chunks)  # running label dropped
    dental = next(c for c in chunks if "Dental benefit" in c["text"].splitlines()[0])
    assert dental["page"] == 2 and "$750" in dental["text"]
    para = next(c for c in chunks if "Paramedical services" in c["text"].splitlines()[0])
    assert "$40" in para["text"] and "Hearing aids" not in para["text"]


def test_multi_set_evidence_fits_the_section_chunks(tmp_path):
    # Before the owner rebuilds the committed index: the schedule's evidence
    # phrases must each sit inside one section chunk.
    from src import eval_set as es

    qset = es.load_eval_set(REPO_ROOT / "eval" / "questions_multi.json")
    sched_only = {**qset, "items": [
        {**i, "evidence": [e for e in i.get("evidence") or [] if e["doc_id"] == "schedule"]}
        for i in qset["items"]]}
    chunks = [{"id": c["id"], "page": c["page"], "doc_id": "schedule", "text": c["text"]}
              for c in mi.schedule_chunks()]
    assert es.check_evidence_in_chunks(sched_only, chunks) == []


def test_agent_cache_follows_the_index_content(tmp_path):
    from src import agent as ag

    a = _single_index(tmp_path / "a")
    before = ag.agent_fingerprint(a)
    assert before == ag.agent_fingerprint(a) and before != ag.agent_fingerprint()
    a.update(ids=["doc_2"], documents=["Re-chunked text."],
             embeddings=[_fake_embed("Re-chunked text.")])
    assert ag.agent_fingerprint(a) != before  # same ids, new text: answers re-asked
