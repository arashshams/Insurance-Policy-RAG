"""
Offline tests for the retrieval sweep (src/sweep.py, PLAN.md M3a). No API key:
rankings come from a fake query function; MLflow logs to a temporary store.
"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

pytest.importorskip("openai")

from src import sweep as sw  # noqa: E402

CHUNKS = {
    "c1": {"id": "c1", "page": 10, "text": "Physiotherapy is covered under paramedical services."},
    "c2": {"id": "c2", "page": 14, "text": "Physiotherapist after an accident: 100% coverage."},
    "c3": {"id": "c3", "page": 13, "text": "Refer to your Schedule of Benefits for amounts."},
    "c4": {"id": "c4", "page": 2, "text": "Unrelated preamble."},
}
ITEMS = [
    {"id": "a1", "behavior": "answer", "question": "Is physio covered?",
     "expected_pages": [10], "evidence": [{"page": 10, "text": "Physiotherapy is covered"}]},
    {"id": "a2", "behavior": "answer", "question": "Physio after an accident?",
     "expected_pages": [14], "evidence": [{"page": 14, "text": "100% coverage"}]},
    {"id": "d1", "behavior": "defer", "question": "Drug maximum?",
     "expected_pages": [13], "evidence": [{"page": 13, "text": "Schedule of Benefits"}]},
    {"id": "x1", "behavior": "abstain", "question": "Pet insurance?"},
    {"id": "x2", "behavior": "abstain", "question": "Capital of France?"},
]
# nearest first; a2's best passage sits just past 0.37, x1 is a near-miss
RANKINGS = {
    "a1": {"ids": ["c1", "c2", "c4"], "distances": [0.30, 0.36, 0.45]},
    "a2": {"ids": ["c4", "c2", "c1"], "distances": [0.375, 0.38, 0.40]},
    "d1": {"ids": ["c3", "c1", "c4"], "distances": [0.33, 0.39, 0.50]},
    "x1": {"ids": ["c4", "c1", "c2"], "distances": [0.385, 0.41, 0.42]},
    "x2": {"ids": ["c4", "c1", "c2"], "distances": [0.50, 0.52, 0.53]},
}
BASE = (0.37, 2)


def test_retrieved_applies_k_then_threshold():
    r = RANKINGS["a1"]
    assert sw.retrieved(r, 0.37, 1) == ["c1"]
    assert sw.retrieved(r, 0.37, 3) == ["c1", "c2"]  # c4 is past the threshold
    assert sw.retrieved(r, 0.35, 3) == ["c1"]


def test_setting_metrics_and_cost_against_the_baseline():
    base = sw.evaluate_setting(ITEMS, RANKINGS, CHUNKS, 0.37, 2, BASE)
    assert base["is_baseline"] and base["new_generation_calls"] == 0
    assert base["answerable_blocked_ids"] == ["a2"] and base["abstain_reaching_model"] == 0

    looser = sw.evaluate_setting(ITEMS, RANKINGS, CHUNKS, 0.39, 2, BASE)
    assert looser["answerable_blocked"] == 0
    assert looser["abstain_reaching_model_ids"] == ["x1"]  # the near-miss now needs the model
    assert looser["abstain_newly_reaching_model_ids"] == ["x1"]
    # a2 and x1 now reach the model; d1 gains a second passage
    assert set(looser["changed_ids"]) == {"a2", "x1", "d1"}
    assert looser["new_generation_calls"] == 3
    assert looser["recall_at_k"] == 1.0 and looser["page_hit_at_k"] == 1.0

    tighter = sw.evaluate_setting(ITEMS, RANKINGS, CHUNKS, 0.34, 2, BASE)
    # a1 loses c2 (changed) but blocking costs no calls
    assert tighter["answerable_blocked_ids"] == ["a2"] and tighter["changed_ids"] == ["a1"]


def test_shortlist_prefers_safety_then_cost():
    results = sw.sweep(ITEMS, RANKINGS, CHUNKS, [0.36, 0.37, 0.38, 0.39], [1, 2, 3], BASE)
    short = sw.candidates(results)
    assert short and all(r["answerable_blocked"] < 1 for r in short)
    keys = [(r["abstain_reaching_model"], r["new_generation_calls"]) for r in short]
    assert keys == sorted(keys)


def test_rankings_are_cached_and_reused():
    calls, saved = [], []

    def query(q):
        calls.append(q)
        return RANKINGS[next(i["id"] for i in ITEMS if i["question"] == q)]
    cache = {}
    out = sw.collect_rankings(ITEMS, query, cache, "idx", save=saved.append, log=lambda _: None)
    assert len(calls) == 5 and len(saved) == 5 and out["a2"] == RANKINGS["a2"]
    sw.collect_rankings(ITEMS, query, cache, "idx", log=lambda _: None)
    assert len(calls) == 5  # nothing re-embedded
    sw.collect_rankings(ITEMS, query, cache, "other-index", log=lambda _: None)
    assert len(calls) == 10  # a different index is a different ranking


def test_report_csv_and_chart(tmp_path):
    thresholds, ks = [0.36, 0.37, 0.38, 0.39], [1, 2, 3]
    results = sw.sweep(ITEMS, RANKINGS, CHUNKS, thresholds, ks, BASE)
    meta = {"date": "2026-11-30", "eval_set": "eval/x.json", "eval_set_version": "v2.1",
            "n_items": 5, "index": "app/demo_index", "n_chunks": 4,
            "embed_model": "emb", "git_commit": "abc"}
    md = sw.render_report(results, meta, thresholds, ks)
    assert "| 0.37 | 1 | **1** | 1 |" in md  # baseline cell is bold
    assert "Shortlist" in md and "x1" in md
    sw.write_csv(tmp_path / "s.csv", results)
    rows = (tmp_path / "s.csv").read_text(encoding="utf-8").splitlines()
    assert rows[0].startswith("threshold,k,is_baseline") and len(rows) == 1 + len(results)
    if sw.write_chart(tmp_path / "s.png", results, ks):
        assert (tmp_path / "s.png").stat().st_size > 1000


def test_mlflow_logs_one_parent_and_a_run_per_setting(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.setattr(sw, "MLRUNS_DIR", tmp_path / "mlruns")
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    results = sw.sweep(ITEMS, RANKINGS, CHUNKS, [0.37, 0.39], [2], BASE)
    meta = {"date": "2026-11-30", "eval_set_version": "v2.1", "index": "app/demo_index",
            "n_chunks": 4, "embed_model": "emb", "thresholds": [0.37, 0.39], "ks": [2],
            "baseline": BASE}
    report = tmp_path / "r.md"
    report.write_text("# r", encoding="utf-8")
    run_id = sw.log_to_mlflow(results, meta, [report], uri=uri, experiment="t")
    mlflow.set_tracking_uri(uri)
    runs = mlflow.search_runs(experiment_names=["t"])
    children = runs[runs["tags.mlflow.parentRunId"] == run_id]
    assert len(runs) == 3 and len(children) == 2
    base = children[children["params.threshold"] == "0.37"].iloc[0]
    assert base["tags.baseline"] == "true" and base["metrics.answerable_blocked"] == 1.0
    assert "r.md" in [a.path for a in mlflow.MlflowClient().list_artifacts(run_id)]


def test_main_runs_on_the_demo_index_without_an_api_key(tmp_path, monkeypatch):
    pytest.importorskip("chromadb")
    from src import evaluate as ev
    from src import rag_pipeline as rp

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cache = {}
    qset = json.loads((REPO_ROOT / "eval" / "questions_v2.json").read_text(encoding="utf-8"))
    ids = [c["id"] for c in sw.es.chunks_from_collection(
        rp.load_persistent_collection(persist_dir=str(ev.DEFAULT_INDEX)))]
    for n, item in enumerate(qset["items"]):  # pre-filled cache: no embedding needed
        cache[sw.ranking_key(item["question"], "app/demo_index")] = {
            "id": item["id"], "ids": ids[:sw.K_MAX],
            "distances": [0.30 + 0.01 * (n % 12) + 0.01 * j for j in range(sw.K_MAX)]}
    rpath = tmp_path / "ranks.json"
    rpath.write_text(json.dumps(cache), encoding="utf-8")
    monkeypatch.setattr(sw, "retrieval_path_for", lambda q: rpath)
    monkeypatch.setattr(ev, "results_path_for", lambda q: tmp_path / "no_answers.json")
    assert sw.main(["--no-mlflow", "--out-dir", str(tmp_path), "--thresholds", "0.36,0.38",
                    "--ks", "3,4"]) == 0
    report = next(tmp_path.glob("sweep_v2.1_*.md")).read_text(encoding="utf-8")
    assert "| 0.38 |" in report  # the baseline row (the shipped setting) is always included
    assert "`eval/questions_v2.json`" in report  # repo-relative path
