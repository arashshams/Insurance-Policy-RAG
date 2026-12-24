"""
Offline tests for the multi-document eval set (eval/questions_multi.json,
PLAN.md M6 step 4) and the harness's agent mode. No API key needed.
"""

import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import eval_metrics as em  # noqa: E402
from src import eval_set as es  # noqa: E402

MULTI = REPO_ROOT / "eval" / "questions_multi.json"


@pytest.fixture(scope="module")
def multi():
    return es.load_eval_set(MULTI)


def test_multi_set_is_valid_and_its_review_is_current(multi):
    assert es.is_multi_document(multi) and es.validate_eval_set(multi) == []
    assert es.main([str(MULTI), "--check"]) == 0
    cats = {i["category"] for i in multi["items"]}
    assert {"both_docs", "schedule_only", "not_in_plan", "policy_only", "adversarial"} <= cats
    both = [i for i in multi["items"] if i["category"] == "both_docs"]
    assert both and all(es.required_documents(i) == ["policy", "schedule"] for i in both)


def test_multi_evidence_is_inside_one_chunk_of_the_right_document(multi, tmp_path):
    chromadb = pytest.importorskip("chromadb")  # noqa: F841
    pytest.importorskip("openai")
    from src import rag_pipeline as rp

    idx = tmp_path / "demo_index_multi"  # a copy: reading can touch the index files
    shutil.copytree(REPO_ROOT / "app" / "demo_index_multi", idx)
    chunks = es.chunks_from_collection(rp.load_persistent_collection(persist_dir=str(idx)))
    assert {c["doc_id"] for c in chunks} == {"policy", "schedule"}
    assert es.check_evidence_in_chunks(multi, chunks) == []


def test_multi_validation_catches_bad_sources(multi):
    bad = {**multi, "items": [
        {**multi["items"][0], "evidence": [{"doc_id": "schedule", "page": 9, "text": "x"}]},
        {**multi["items"][1], "id": "x2", "expected_sources": [{"doc_id": "amendment", "page": 1}]},
        {**multi["items"][2], "id": "x3", "expected_pages": [14]},
    ]}
    problems = " ".join(es.validate_eval_set(bad))
    assert "evidence schedule:9 is not one of expected_sources" in problems
    assert "x2: needs expected_sources" in problems and "x3: use expected_sources" in problems


CHUNKS = {"doc_9": "naturopath, chiropodist, podiatrist, physiotherapy, massage therapist, "
                   "and dietitian", "doc_1": "Something else entirely.",
          "sched_0": "Reimbursement is 80% of eligible charges, up to $500 per practitioner "
                     "type per benefit year. Fracture benefit Not included in Plan B."}


def _rec(cited, sources, abstained=False):
    return {"id": "both_01", "answer": "x", "abstained": abstained, "cited_ids": cited,
            "citations_verified": bool(cited), "sources": sources,
            "retrieved_ids": list(CHUNKS), "retrieved_sources": [
                {"doc_id": "policy", "page": 10}, {"doc_id": "schedule", "page": 1}],
            "n_retrieved": 3, "candidates": None}


def test_both_documents_must_be_cited(multi):
    item = next(i for i in multi["items"] if i["id"] == "both_01")
    full = em.score_record(_rec(["doc_9", "sched_0"], [{"doc_id": "policy", "page": 10},
                                                       {"doc_id": "schedule", "page": 1}]),
                           item, CHUNKS)
    assert full["item_pass"] and full["docs_missing"] == [] and full["cited_page_hit"]
    assert full["retrieval_page_hit"] and full["cited_page_precision"] == 1.0

    policy_only = em.score_record(_rec(["doc_9"], [{"doc_id": "policy", "page": 10}]),
                                  item, CHUNKS)
    assert not policy_only["item_pass"] and policy_only["docs_missing"] == ["schedule"]
    assert policy_only["fail_reasons"] == ["no cited passage with the evidence from: schedule"]

    # page 1 of the schedule is not page 1 of the policy
    wrong_doc = em.score_record(_rec(["doc_1"], [{"doc_id": "policy", "page": 1}]), item, CHUNKS)
    assert wrong_doc["cited_page_hit"] is False and not wrong_doc["item_pass"]


def test_not_in_plan_needs_an_answer_not_idk(multi):
    item = next(i for i in multi["items"] if i["id"] == "notin_01")
    ok = em.score_record({**_rec(["sched_0"], [{"doc_id": "schedule", "page": 1}]),
                          "id": "notin_01"}, item, CHUNKS)
    assert ok["item_pass"]
    idk = em.score_record({**_rec([], [], abstained=True), "id": "notin_01"}, item, CHUNKS)
    assert not idk["item_pass"] and idk["fail_reasons"][0].startswith('said "I don\'t know"')


def test_agent_mode_has_its_own_cache_keys_and_keeps_pipeline_keys():
    pytest.importorskip("openai")
    import hashlib

    from src import evaluate as ev
    from src import rag_pipeline as rp

    q = {"id": "both_01", "question": "How much physiotherapy am I covered for?"}
    old = hashlib.sha256("|".join([q["id"], q["question"], "app/demo_index", rp.GEN_MODEL,
                                   rp.EMBED_MODEL, str(rp.DISTANCE_THRESHOLD),
                                   str(rp.K_DEFAULT)]).encode("utf-8")).hexdigest()[:16]
    assert ev._cache_key(q, "app/demo_index") == old  # pipeline caches stay valid
    assert ev._cache_key(q, "app/demo_index", "agent") != old


def test_run_eval_in_agent_mode_scores_by_document(multi):
    pytest.importorskip("openai")
    from src import evaluate as ev

    qset = es.filter_set(multi, ["both_01", "oos_01"])
    calls = []

    def fake_agent(question):
        calls.append(question)
        if "restaurant" in question:
            return {"answer": "I don't know", "abstained": True, "retrieved": [],
                    "candidates": [], "generation_calls": 1, "steps": [], "stop": "no_passages"}
        hits = [{"id": "doc_9", "text": CHUNKS["doc_9"], "score": 0.3,
                 "metadata": {"page": 10, "doc_id": "policy"}},
                {"id": "sched_0", "text": CHUNKS["sched_0"], "score": 0.33,
                 "metadata": {"page": 1, "doc_id": "schedule"}}]
        return {"answer": "80% up to $500.", "abstained": False, "retrieved": hits,
                "cited_ids": ["doc_9", "sched_0"], "citations_verified": True, "pages": [1, 10],
                "sources": [{"doc_id": "policy", "page": 10}, {"doc_id": "schedule", "page": 1}],
                "candidates": [{"id": "doc_9", "doc_id": "policy", "page": 10, "distance": 0.3}],
                "nearest_distance": 0.3, "generation_calls": 2,
                "steps": [{"tool": "search", "document": "all", "found": ["doc_9"],
                           "automatic": True}], "stop": "answered"}

    cache = {}
    records, summary = ev.run_eval(qset, fake_agent, "app/demo_index_multi", cache=cache,
                                   sleep_between=0, log=lambda _: None, chunk_texts=CHUNKS,
                                   mode="agent", pipeline_fp="agentfp")
    assert summary["overall"]["n_pass"] == 2
    rec = next(r for r in records if r["id"] == "both_01")
    assert rec["steps"][0]["automatic"] and rec["retrieved_sources"][1]["doc_id"] == "schedule"
    assert rec["candidates"][0]["doc_id"] == "policy" and rec["pipeline"] == "agentfp"
    # cached: a second run asks nothing
    ev.run_eval(qset, fake_agent, "app/demo_index_multi", cache=cache, sleep_between=0,
                log=lambda _: None, chunk_texts=CHUNKS, mode="agent", pipeline_fp="agentfp")
    assert len(calls) == 2
    # what the judge reads: agent answers are found only in agent mode
    recs, total = ev.cached_records(qset, "app/demo_index_multi", cache, CHUNKS,
                                    mode="agent", pipeline_fp="agentfp")
    assert {r["id"] for r in recs} == {"both_01", "oos_01"} and total == 2
    recs, _ = ev.cached_records(qset, "app/demo_index_multi", cache, CHUNKS)
    assert recs == []
