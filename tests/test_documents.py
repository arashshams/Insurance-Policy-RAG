"""
Offline tests for multi-document indexes (PLAN.md M6 step 1): document ids in
chunk metadata, adding a document, searching some documents only, and
citations from several documents. No API key: embeddings are faked.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

chromadb = pytest.importorskip("chromadb")
pytest.importorskip("openai")

from src import rag_pipeline as rp  # noqa: E402


def _fake_embed(text: str) -> list[float]:
    v = [0.0] * 26
    for ch in text.lower():
        if "a" <= ch <= "z":
            v[ord(ch) - 97] += 1.0
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]


class _OneChunkPerLine:
    """Stand-in for the tiktoken splitter (which downloads its vocabulary)."""

    def split_text(self, text):
        return [line for line in text.splitlines() if line.strip()]


@pytest.fixture
def offline(monkeypatch):
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    monkeypatch.setattr(RecursiveCharacterTextSplitter, "from_tiktoken_encoder",
                        classmethod(lambda cls, **_: _OneChunkPerLine()))
    monkeypatch.setattr(rp, "embed_texts", lambda texts, **_: [_fake_embed(t) for t in texts])
    monkeypatch.setattr(rp, "embed_query", lambda text, client=None: _fake_embed(text))


def _pages(*texts):
    return lambda source, max_pages=None: [{"page": i + 1, "text": t}
                                           for i, t in enumerate(texts)]


POLICY = ("Physiotherapy is covered under paramedical services.\n"
          "Dental care is excluded.", "Claims must be sent within 90 days.")
AMENDMENT = ("Amendment: physiotherapy is limited to 20 visits a year.",)


def _two_documents(monkeypatch):
    monkeypatch.setattr(rp, "extract_pages", _pages(*POLICY))
    col, policy = rp.build_index_from_pdf(b"p", persist_dir=None)
    monkeypatch.setattr(rp, "extract_pages", _pages(*AMENDMENT))
    amend = rp.add_document(col, b"a", doc_id="amendment", id_prefix="amend")
    return col, policy, amend


def test_default_chunk_ids_and_metadata_are_unchanged(offline):
    chunks = rp.chunk_pages([{"page": 3, "text": "Physio is covered.\nDental is not."}])
    assert [c["id"] for c in chunks] == ["doc_0", "doc_1"]  # the shipped index's ids
    assert {c["doc_id"] for c in chunks} == {"policy"} and chunks[0]["page"] == 3
    other = rp.chunk_pages([{"page": 1, "text": "Limit is 20 visits."}],
                           source_name="a.pdf", doc_id="amendment", id_prefix="amend")
    assert other[0]["id"] == "amend_0" and other[0]["doc_id"] == "amendment"
    with pytest.raises(ValueError):
        rp.chunk_pages([], doc_id="Bad Id")
    with pytest.raises(ValueError):
        rp.chunk_pages([], id_prefix="doc_2")


def test_add_document_and_search_one_document(monkeypatch, offline):
    col, policy, amend = _two_documents(monkeypatch)
    assert [c["id"] for c in policy] == ["doc_0", "doc_1", "doc_2"]
    assert [c["id"] for c in amend] == ["amend_0"]
    assert rp.documents_in(col) == ["amendment", "policy"]

    q = "How many physiotherapy visits are covered?"
    both = rp.retrieve_top_k(col, q, k=4, threshold=2.0)
    assert {rp.doc_id_of(h["metadata"]) for h in both} == {"policy", "amendment"}
    only = rp.retrieve_top_k(col, q, k=4, threshold=2.0, doc_ids=["amendment"])
    assert [h["id"] for h in only] == ["amend_0"]  # fewer than k: still fine
    pol = rp.retrieve_top_k(col, q, k=4, threshold=2.0, doc_ids=["policy"])
    assert {h["id"] for h in pol} == {"doc_0", "doc_1", "doc_2"}
    with pytest.raises(ValueError, match="unknown document"):
        rp.retrieve_top_k(col, q, doc_ids=["schedule"])


def test_add_document_refuses_duplicates(monkeypatch, offline):
    col, _, _ = _two_documents(monkeypatch)
    monkeypatch.setattr(rp, "embed_texts", lambda *a, **k: pytest.fail("embedded anyway"))
    with pytest.raises(ValueError, match="already in this index"):
        rp.add_document(col, b"a", doc_id="amendment", id_prefix="other")
    with pytest.raises(ValueError, match="prefix"):
        rp.add_document(col, b"a", doc_id="schedule", id_prefix="amend")


def test_pre_m6_index_is_one_policy_document(monkeypatch, offline):
    # An index built before M6: chunks without doc_id (like app/demo_index).
    client = chromadb.EphemeralClient(settings=rp._chroma_settings())
    col = client.create_collection("legacy_test", metadata={"hnsw:space": "cosine"})
    texts = list(POLICY)
    col.add(ids=["doc_0", "doc_1"], documents=texts,
            metadatas=[{"page": 1, "source": "policy.pdf"}, {"page": 2, "source": "policy.pdf"}],
            embeddings=[_fake_embed(t) for t in texts])
    q = "Is physiotherapy covered?"
    assert rp.documents_in(col) == ["policy"]
    assert rp._doc_filter(col, ["policy"]) is None  # no filter: same search as before
    assert ([h["id"] for h in rp.retrieve_top_k(col, q, k=2, threshold=2.0, doc_ids=["policy"])]
            == [h["id"] for h in rp.retrieve_top_k(col, q, k=2, threshold=2.0)])

    # Adding a document labels the old chunks in place (no re-embedding of them).
    embedded = []
    monkeypatch.setattr(rp, "embed_texts", lambda t, **_: embedded.extend(t) or
                        [_fake_embed(x) for x in t])
    monkeypatch.setattr(rp, "extract_pages", _pages(*AMENDMENT))
    rp.add_document(col, b"a", doc_id="amendment", id_prefix="amend")
    assert embedded == [AMENDMENT[0]]
    got = col.get(ids=["doc_0", "doc_1"], include=["metadatas", "embeddings"])
    assert {m["doc_id"] for m in got["metadatas"]} == {"policy"}
    assert got["metadatas"][0]["page"] == 1
    pol = rp.retrieve_top_k(col, q, k=4, threshold=2.0, doc_ids=["policy"])
    assert {h["id"] for h in pol} == {"doc_0", "doc_1"}
    client.delete_collection("legacy_test")


def test_shipped_demo_index_is_a_single_policy_document():
    col = rp.load_persistent_collection(persist_dir=str(REPO_ROOT / "app" / "demo_index"))
    assert rp.documents_in(col) == ["policy"]
    assert rp._doc_filter(col, ["policy"]) is None


def test_citations_from_two_documents():
    clean, ids = rp.extract_citations(
        "Physio is covered [doc_0], up to 20 visits [amend_0, doc_9].",
        ["doc_0", "amend_0"])
    assert clean == "Physio is covered, up to 20 visits." and ids == ["doc_0", "amend_0"]
    # without another document in the context, other prefixes are left alone
    clean, ids = rp.extract_citations("See [amend_0]. Covered [doc_0].", ["doc_0"])
    assert clean == "See [amend_0]. Covered." and ids == ["doc_0"]


def test_answer_reports_sources_by_document(monkeypatch, offline):
    col, _, _ = _two_documents(monkeypatch)
    resp = SimpleNamespace(model=None, choices=[SimpleNamespace(
        finish_reason="stop",
        message=SimpleNamespace(content="Covered [doc_0], 20 visits a year [amend_0]."))])
    monkeypatch.setattr(rp, "get_client", lambda: SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=lambda **_: resp))))
    r = rp.answer_question_detailed(col, "physiotherapy visits", k=4, threshold=2.0)
    assert r["cited_ids"] == ["doc_0", "amend_0"] and r["pages"] == [1]
    assert r["sources"] == [{"doc_id": "amendment", "page": 1}, {"doc_id": "policy", "page": 1}]
    only = rp.answer_question_detailed(col, "physiotherapy visits", k=4, threshold=2.0,
                                       doc_ids=["policy"])
    assert {h["id"] for h in only["retrieved"]} <= {"doc_0", "doc_1", "doc_2"}
