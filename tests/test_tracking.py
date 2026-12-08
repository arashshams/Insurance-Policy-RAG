"""
Offline tests for MLflow tracking of evaluation runs (src/tracking.py,
PLAN.md M3c). Uses the committed reports; MLflow logs to a temporary store.
"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import tracking as tr  # noqa: E402

REPORTS = REPO_ROOT / "eval" / "reports"
R038 = REPORTS / "v2.1_2026-12-06_t0.38_k4.json"
R037 = REPORTS / "v2.1_2026-11-24.json"


def test_fields_from_the_committed_reports():
    params, metrics, tags = tr.run_fields(json.loads(R038.read_text(encoding="utf-8")), R038.name)
    assert params["threshold"] == 0.38 and params["k"] == 4
    assert params["gen_model"] == "gemini-3.6-flash" and params["judge_model"] == "gemma-4-31b-it"
    assert metrics["n_pass"] == 58 and metrics["judge_hallucination_rate"] == 0.0
    assert 0.87 < metrics["judge_fully_correct"] < 0.89
    assert metrics["abstain_by_threshold"] == 11 and metrics["abstain_by_model"] == 6
    assert "adv_06" in tags["failed_ids"] and tags["report_file"] == R038.name

    _, m37, _ = tr.run_fields(json.loads(R037.read_text(encoding="utf-8")), R037.name)
    assert m37["n_pass"] == 57 and m37["human_correctness_exact"] == 0.85  # hand scores


def test_older_or_partial_reports_are_fine():
    params, metrics, _ = tr.run_fields({"meta": {"threshold": 0.37}, "overall": {"n_pass": 3}},
                                       "x.json")
    assert params == {"threshold": 0.37} and metrics == {"n_pass": 3.0}


def test_eval_logging_is_skipped_for_subsets_pdfs_or_when_disabled(monkeypatch):
    called = []
    monkeypatch.setattr(tr, "log_report", lambda p, **k: called.append(p) or "rid")
    assert tr.maybe_log_eval(R038, subset=True, pdf=False) is None  # CI smoke subsets
    assert tr.maybe_log_eval(R038, subset=False, pdf=True) is None  # private documents
    assert tr.maybe_log_eval(R038, subset=False, pdf=False, enabled=False) is None
    assert called == []


def test_logging_errors_never_fail_the_evaluation(monkeypatch):
    pytest.importorskip("mlflow")

    def broken(p, **k):
        raise RuntimeError("store unavailable")
    monkeypatch.setattr(tr, "log_report", broken)
    notes = []
    assert tr.maybe_log_eval(R038, subset=False, pdf=False, log=notes.append) is None
    assert "MLflow logging skipped" in notes[0]


def test_backfill_logs_each_report_once(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.setattr(tr, "MLRUNS_DIR", tmp_path / "mlruns")
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    assert tr.main([str(R037), str(R038)]) == 0
    mlflow.set_tracking_uri(uri)
    runs = mlflow.search_runs(experiment_names=["evaluation"])
    assert len(runs) == 2
    row = runs[runs["tags.report_file"] == R038.name].iloc[0]
    assert row["params.threshold"] == "0.38" and row["metrics.n_pass"] == 58.0
    assert row["tags.source"] == "backfill"
    arts = [a.path for a in mlflow.MlflowClient().list_artifacts(row["run_id"])]
    assert R038.name in arts and R038.with_suffix(".md").name in arts
    assert tr.main([str(R037), str(R038)]) == 0  # second time: skipped
    assert len(mlflow.search_runs(experiment_names=["evaluation"])) == 2
