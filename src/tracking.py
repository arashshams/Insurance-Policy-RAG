"""
tracking.py — log evaluation runs to MLflow (PLAN.md M3c; decision D5).

MLflow records what the harness already computes; it is not a second
evaluation path. Every report `make eval` writes for the full eval set is
logged as one run in the "evaluation" experiment:

  params    eval set version, generator / judge / embedding models, threshold,
            k, chunking, pipeline fingerprint, judge prompt version, commit
  metrics   pass rate, guardrail precision / recall, retrieval and citation
            checks, LLM-judge scores, judge-vs-human agreement (if scored)
  artifacts the report (.md) and its metrics (.json)

Logging is optional and best-effort: without MLflow installed (CI, the API
image) it is skipped quietly, and a logging error never fails an evaluation.
Runs on a subset (CI smoke checks) or on an uploaded PDF (private documents)
are never logged.

The committed reports can be loaded into MLflow without any API call:
    python -m src.tracking            # make mlflow-backfill: every eval/reports/v*.json
    python -m src.tracking FILE.json  # specific reports
Re-running it skips reports already logged.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MLRUNS_DIR = REPO_ROOT / "mlruns"
REPORTS_DIR = REPO_ROOT / "eval" / "reports"
EXPERIMENT = "evaluation"

PARAM_KEYS = ("eval_set_version", "n_items", "index", "n_chunks", "gen_model", "embed_model",
              "k", "threshold", "chunk_size", "chunk_overlap", "pipeline", "prompt",
              "git_commit", "date")
OVERALL_METRICS = ("pass_rate", "n_pass", "behavior_accuracy", "wrongful_abstentions",
                   "wrongful_answers", "retrieval_hit_rate", "page_hit_at_k", "recall_at_k",
                   "recall_at_k_pre_threshold", "cited_page_hit", "cited_page_precision",
                   "evidence_hit", "evidence_coverage", "keyword_rate")
JUDGE_METRICS = ("coverage", "mean_faithfulness", "mean_correctness", "fully_faithful",
                 "fully_correct", "hallucination_rate", "strict_pass_rate")


def tracking_uri() -> str:
    """MLFLOW_TRACKING_URI if set, else the local SQLite store in mlruns/
    (git-ignored; the same store as the sweep, opened by `make mlflow-ui`)."""
    return os.environ.get("MLFLOW_TRACKING_URI") or \
        f"sqlite:///{(MLRUNS_DIR / 'mlflow.db').as_posix()}"


def run_fields(report: dict, report_name: str) -> tuple[dict, dict, dict]:
    """(params, metrics, tags) for one report's metrics JSON. Missing fields
    (older reports, no judge, no hand scores) are simply left out."""
    meta = report.get("meta") or {}
    params = {k: meta[k] for k in PARAM_KEYS if meta.get(k) is not None}
    metrics = {}
    overall = report.get("overall") or {}
    for k in OVERALL_METRICS:
        if isinstance(overall.get(k), (int, float)):
            metrics[k] = float(overall[k])
    ab = report.get("abstention") or {}
    for src, dst in (("precision", "abstention_precision"), ("recall", "abstention_recall"),
                     ("tp_by_threshold", "abstain_by_threshold"),
                     ("tp_by_model", "abstain_by_model")):
        if isinstance(ab.get(src), (int, float)):
            metrics[dst] = float(ab[src])
    judge = report.get("judge") or {}
    if judge:
        params.update({"judge_model": judge.get("model"), "judge_prompt": judge.get("prompt"),
                       "judge_prompt_sha": judge.get("prompt_sha")})
        for k in JUDGE_METRICS:
            v = (judge.get("overall") or {}).get(k)
            if isinstance(v, (int, float)):
                metrics[f"judge_{k}"] = float(v)
        dims = ((judge.get("agreement") or {}).get("dims")) or {}
        for dim, vals in dims.items():
            for k in ("exact", "within_one", "weighted_kappa"):
                if isinstance(vals.get(k), (int, float)):
                    metrics[f"human_{dim}_{k}"] = float(vals[k])
    params = {k: v for k, v in params.items() if v is not None}
    tags = {"report_file": report_name, "stage": "M3c",
            "failed_ids": " ".join(report.get("failed_ids") or [])}
    return params, metrics, tags


def _client(uri: str | None):
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow

    MLRUNS_DIR.mkdir(exist_ok=True)
    mlflow.set_tracking_uri(uri or tracking_uri())
    return mlflow


def _experiment(mlflow, name: str) -> None:
    if mlflow.get_experiment_by_name(name) is None:
        mlflow.create_experiment(name, artifact_location=(MLRUNS_DIR / "artifacts").as_uri())
    mlflow.set_experiment(name)


def already_logged(mlflow, report_name: str, experiment: str = EXPERIMENT) -> bool:
    runs = mlflow.search_runs(experiment_names=[experiment],
                              filter_string=f"tags.report_file = '{report_name}'")
    return len(runs) > 0


def log_report(json_path: str | Path, source: str = "make eval", uri: str | None = None,
               experiment: str = EXPERIMENT, skip_existing: bool = False) -> str | None:
    """Log one report (its metrics JSON, plus the .md next to it) as an MLflow
    run. Returns the run id, or None when skipped as already logged."""
    json_path = Path(json_path)
    report = json.loads(json_path.read_text(encoding="utf-8"))
    params, metrics, tags = run_fields(report, json_path.name)
    mlflow = _client(uri)
    _experiment(mlflow, experiment)
    if skip_existing and already_logged(mlflow, json_path.name, experiment):
        return None
    meta = report.get("meta") or {}
    name = (f"{meta.get('eval_set_version', '?')} {meta.get('date', '?')} "
            f"t={meta.get('threshold', '?')} k={meta.get('k', '?')} {meta.get('gen_model', '?')}")
    with mlflow.start_run(run_name=name) as run:
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        mlflow.set_tags({**tags, "source": source})
        mlflow.log_artifact(str(json_path))
        md = json_path.with_suffix(".md")
        if md.exists():
            mlflow.log_artifact(str(md))
        return run.info.run_id


def maybe_log_eval(json_path: str | Path, *, subset: bool, pdf: bool,
                   enabled: bool = True, log=print) -> str | None:
    """Called by `make eval` after it writes a report. Logs only full-set runs
    on the bundled index; never fails the evaluation."""
    if not enabled or subset or pdf:
        return None
    try:
        import mlflow  # noqa: F401
    except ImportError:
        return None  # MLflow is a dev dependency only (CI, API image)
    try:
        run_id = log_report(json_path)
    except Exception as exc:  # noqa: BLE001 - tracking must never break an evaluation
        log(f"note: MLflow logging skipped ({type(exc).__name__}: {exc})")
        return None
    log(f"Logged to MLflow (experiment '{EXPERIMENT}', run {run_id}); `make mlflow-ui`.")
    return run_id


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Load committed evaluation reports into MLflow.")
    ap.add_argument("reports", nargs="*",
                    help="report metrics JSON files (default: every eval/reports/v*.json)")
    args = ap.parse_args(argv)
    paths = [Path(p) for p in args.reports] or sorted(REPORTS_DIR.glob("v*.json"))
    if not paths:
        print("No reports found.", file=sys.stderr)
        return 2
    try:
        import mlflow  # noqa: F401
    except ImportError:
        print("error: MLflow isn't installed (pip install -r requirements-dev.txt)",
              file=sys.stderr)
        return 2
    for p in paths:
        run_id = log_report(p, source="backfill", skip_existing=True)
        print(f"{p.name}: " + (f"logged (run {run_id})" if run_id else "already logged, skipped"))
    print(f"\nOpen them with `make mlflow-ui` (experiment '{EXPERIMENT}').")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
