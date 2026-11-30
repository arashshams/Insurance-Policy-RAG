"""
sweep.py — retrieval-only sweep over the distance threshold and k
(PLAN.md M3a; decisions D5, D6).

What it answers: for each (threshold, k), which questions would reach the
model, which would get "I don't know" from the threshold alone, how much of
each answerable question's evidence would be retrieved, and how many new
generation calls a real evaluation of that setting would need.

How it stays inside the free tier (D6): each question is embedded once and
its nearest K_MAX passages (ids + cosine distances) are cached in
eval/<set>_retrieval.json (git-ignored). Every (threshold, k) is then just a
filter over that ranking, with no API calls. Generation is not called at all:
this sweep chooses which settings deserve a real evaluation (M3b).

Every setting is logged as a nested MLflow run under one parent run
(experiment "retrieval-sweep"), with the report, CSV and chart attached as
artifacts (D5: MLflow records what this harness computes; it is not a second
evaluation path). The report and CSV are also written to eval/reports/.

Usage:
    python -m src.sweep                 # make sweep
    python -m src.sweep --no-mlflow     # report and CSV only
    mlflow ui --backend-store-uri sqlite:///mlruns/mlflow.db   # make mlflow-ui
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import eval_metrics as em  # noqa: E402
from src import eval_set as es  # noqa: E402
from src import rag_pipeline as rp  # noqa: E402

K_MAX = 8  # passages cached per question: covers every k in the grid
DEFAULT_THRESHOLDS = [round(0.34 + 0.01 * i, 2) for i in range(9)]  # 0.34 .. 0.42
DEFAULT_KS = [2, 3, 4, 5, 6]
MLRUNS_DIR = REPO_ROOT / "mlruns"
EXPERIMENT = "retrieval-sweep"


# --- rankings (the only API calls: one embedding per question) ----------------------------
def retrieval_path_for(questions_path: str | Path) -> Path:
    q = Path(questions_path)
    return q.with_name(q.stem + "_retrieval.json")


def ranking_key(question: str, index_label: str, k_max: int = K_MAX) -> str:
    raw = "|".join([question, index_label, rp.EMBED_MODEL, str(k_max)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def collect_rankings(items: list[dict], query_fn: Callable[[str], dict], cache: dict,
                     index_label: str, k_max: int = K_MAX,
                     save: Callable[[dict], None] | None = None,
                     log: Callable[[str], None] = print) -> dict[str, dict]:
    """item id -> {"ids": [...], "distances": [...]} (nearest first, k_max long).

    query_fn(question) returns that dict (embedding + Chroma query). Cached
    rankings are reused; new ones are saved after each question, so a quota
    stop loses nothing."""
    out, new = {}, 0
    for item in items:
        key = ranking_key(item["question"], index_label, k_max)
        if key not in cache:
            cache[key] = {"id": item["id"], **query_fn(item["question"])}
            new += 1
            if save:
                save(cache)
        out[item["id"]] = {"ids": cache[key]["ids"], "distances": cache[key]["distances"]}
    log(f"Rankings: {len(out)} questions ({new} embedded now, {len(out) - new} cached).")
    return out


def make_query_fn(collection, k_max: int = K_MAX) -> Callable[[str], dict]:
    def query(question: str) -> dict:
        emb = rp.embed_query(question)
        res = collection.query(query_embeddings=[emb], n_results=k_max,
                               include=["distances"])
        return {"ids": list(res["ids"][0]),
                "distances": [float(d) for d in res["distances"][0]]}
    return query


# --- one setting --------------------------------------------------------------------------
def retrieved(ranking: dict, threshold: float, k: int) -> list[str]:
    """What the pipeline would pass to the model: the top k, minus anything
    farther than the threshold (rag_pipeline.retrieve_top_k)."""
    return [i for i, d in zip(ranking["ids"][:k], ranking["distances"][:k]) if d <= threshold]


def evaluate_setting(items: list[dict], rankings: dict[str, dict],
                     chunks: dict[str, dict], threshold: float, k: int,
                     baseline: tuple[float, int]) -> dict:
    """Retrieval metrics for one (threshold, k), plus what changes against the
    baseline setting (the one the committed report measured)."""
    t0, k0 = baseline
    answerable = [i for i in items if i["behavior"] in em.SHOULD_ANSWER]
    abstain = [i for i in items if i["behavior"] == "abstain"]
    got = {i["id"]: retrieved(rankings[i["id"]], threshold, k) for i in items}
    base = {i["id"]: retrieved(rankings[i["id"]], t0, k0) for i in items}

    recalls, page_hits = [], []
    for item in answerable:
        ids = got[item["id"]]
        texts = [chunks[c]["text"] for c in ids if c in chunks]
        if item.get("evidence"):
            found = em.evidence_found(item["evidence"], texts)
            recalls.append(sum(found) / len(found))
        if item.get("expected_pages"):
            pages = {chunks[c]["page"] for c in ids if c in chunks}
            page_hits.append(bool(pages & set(item["expected_pages"])))

    blocked = [i["id"] for i in answerable if not got[i["id"]]]
    leaking = [i["id"] for i in abstain if got[i["id"]]]
    changed = [i["id"] for i in items if got[i["id"]] and got[i["id"]] != base[i["id"]]]
    return {
        "threshold": threshold, "k": k, "is_baseline": (threshold, k) == (t0, k0),
        "n_answerable": len(answerable), "n_should_abstain": len(abstain),
        "answerable_blocked": len(blocked), "answerable_blocked_ids": blocked,
        "abstain_stopped_by_threshold": len(abstain) - len(leaking),
        "abstain_reaching_model": len(leaking), "abstain_reaching_model_ids": leaking,
        "abstain_newly_reaching_model_ids": [i for i in leaking if not base[i]],
        "recall_at_k": em.mean(recalls), "page_hit_at_k": em.mean(page_hits),
        "mean_passages": em.mean(len(got[i["id"]]) for i in answerable),
        "new_generation_calls": len(changed), "changed_ids": changed,
    }


def sweep(items, rankings, chunks, thresholds, ks, baseline) -> list[dict]:
    return [evaluate_setting(items, rankings, chunks, t, k, baseline)
            for t in thresholds for k in ks]


def candidates(results: list[dict], top: int = 5) -> list[dict]:
    """Settings that let more answerable questions through than the baseline,
    ranked by fewest out-of-scope questions reaching the model, then fewest
    new generation calls, then highest recall. A shortlist for M3b, not a
    decision: the model's refusal still has to be measured."""
    base = next(r for r in results if r["is_baseline"])
    better = [r for r in results if r["answerable_blocked"] < base["answerable_blocked"]]
    better.sort(key=lambda r: (r["abstain_reaching_model"], r["new_generation_calls"],
                               -(r["recall_at_k"] or 0), r["answerable_blocked"]))
    return better[:top]


# --- outputs ------------------------------------------------------------------------------
def _pct(x) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def _matrix(results, thresholds, ks, cell: Callable[[dict], str], title: str) -> list[str]:
    by = {(r["threshold"], r["k"]): r for r in results}
    lines = [f"**{title}**", "", "| threshold | " + " | ".join(f"k={k}" for k in ks) + " |",
             "|---|" + "---|" * len(ks)]
    for t in thresholds:
        cells = []
        for k in ks:
            r = by[(t, k)]
            cells.append(f"**{cell(r)}**" if r["is_baseline"] else cell(r))
        lines.append(f"| {t:.2f} | " + " | ".join(cells) + " |")
    return lines + [""]


def render_report(results, meta, thresholds, ks) -> str:
    base = next(r for r in results if r["is_baseline"])
    na, ns = base["n_answerable"], base["n_should_abstain"]
    out = [
        f"# Retrieval sweep — eval set {meta['eval_set_version']}, {meta['date']}", "",
        "Generated by `python -m src.sweep` (`make sweep`): no generation calls. Each "
        "question's nearest passages were retrieved once; every setting below filters "
        "that ranking (PLAN.md M3a, D6).", "",
        "| Setting | Value |", "|---|---|",
        f"| Eval set | `{meta['eval_set']}` ({meta['n_items']} items: {na} answerable or "
        f"defer, {ns} should abstain) |",
        f"| Index | `{meta['index']}` ({meta['n_chunks']} chunks) |",
        f"| Embedding model | `{meta['embed_model']}` |",
        f"| Baseline (bold below) | threshold {base['threshold']:.2f}, k = {base['k']} |",
        f"| Code | {meta.get('git_commit') or 'unknown'} |", "",
        "How to read it: a question reaches the model only if at least one of its top-k "
        "passages is closer than the threshold. *Answerable blocked* get \"I don't know\" "
        "without the model being asked (a wrongful abstention). *Should-abstain reaching "
        "the model* are out-of-scope questions that the threshold no longer stops, so the "
        "model's own refusal must handle them. *New generation calls* is what evaluating "
        "that setting for real would cost (questions whose passages differ from the "
        "baseline).", "",
    ]
    out += _matrix(results, thresholds, ks, lambda r: f"{r['answerable_blocked']}",
                   f"Answerable questions blocked by the threshold (of {na}; lower is better)")
    out += _matrix(results, thresholds, ks, lambda r: f"{r['abstain_reaching_model']}",
                   f"Should-abstain questions reaching the model (of {ns}; lower is safer)")
    out += _matrix(results, thresholds, ks, lambda r: _pct(r["recall_at_k"]),
                   "Evidence recall@k, answerable questions (higher is better)")
    out += _matrix(results, thresholds, ks, lambda r: f"{r['new_generation_calls']}",
                   "New generation calls to evaluate the setting (cost)")
    out += ["## Shortlist for a real evaluation (M3b)", "",
            "Settings that block fewer answerable questions than the baseline, safest "
            "first. Whether the model refuses the extra out-of-scope questions has to be "
            "measured: this sweep doesn't ask it.", "",
            "| threshold | k | Answerable blocked | Should-abstain reaching model | "
            "Newly reaching (vs baseline) | Recall@k | New calls |",
            "|---|---|---|---|---|---|---|"]
    for r in candidates(results):
        out.append(f"| {r['threshold']:.2f} | {r['k']} | {r['answerable_blocked']} "
                   f"({', '.join(r['answerable_blocked_ids']) or 'none'}) | "
                   f"{r['abstain_reaching_model']} | "
                   f"{', '.join(r['abstain_newly_reaching_model_ids']) or 'none'} | "
                   f"{_pct(r['recall_at_k'])} | {r['new_generation_calls']} |")
    out += ["", f"Baseline: answerable blocked {base['answerable_blocked']} "
            f"({', '.join(base['answerable_blocked_ids']) or 'none'}); should-abstain "
            f"reaching the model {base['abstain_reaching_model']} "
            f"({', '.join(base['abstain_reaching_model_ids']) or 'none'}).", ""]
    if meta.get("baseline_check"):
        out += [f"Baseline check against the cached answers: {meta['baseline_check']}.", ""]
    return "\n".join(out)


CSV_FIELDS = ["threshold", "k", "is_baseline", "answerable_blocked",
              "abstain_reaching_model", "abstain_stopped_by_threshold", "recall_at_k",
              "page_hit_at_k", "mean_passages", "new_generation_calls",
              "answerable_blocked_ids", "abstain_reaching_model_ids",
              "abstain_newly_reaching_model_ids", "changed_ids"]


def write_csv(path: Path, results: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in results:
            w.writerow({f: (" ".join(r[f]) if isinstance(r[f], list) else r[f])
                        for f in CSV_FIELDS})


def write_chart(path: Path, results: list[dict], ks: list[int]) -> bool:
    """Trade-off chart: answerable blocked vs out-of-scope reaching the model,
    one line per k. Skipped (False) without matplotlib."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharex=True)
    for k in ks:
        rs = sorted((r for r in results if r["k"] == k), key=lambda r: r["threshold"])
        xs = [r["threshold"] for r in rs]
        axes[0].plot(xs, [r["answerable_blocked"] for r in rs], marker="o", label=f"k={k}")
        axes[1].plot(xs, [r["abstain_reaching_model"] for r in rs], marker="o", label=f"k={k}")
    axes[0].set_title("Answerable questions blocked (lower is better)")
    axes[1].set_title("Out-of-scope questions reaching the model")
    for ax in axes:
        ax.set_xlabel("distance threshold")
        ax.grid(alpha=0.3)
    axes[1].legend()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return True


def tracking_uri() -> str:
    """MLFLOW_TRACKING_URI if set, else a local SQLite store in mlruns/
    (git-ignored); `make mlflow-ui` opens it."""
    return os.environ.get("MLFLOW_TRACKING_URI") or \
        f"sqlite:///{(MLRUNS_DIR / 'mlflow.db').as_posix()}"


def log_to_mlflow(results: list[dict], meta: dict, files: list[Path],
                  uri: str | None = None, experiment: str = EXPERIMENT) -> str:
    """One parent run for the sweep, one nested run per setting. Returns the
    parent run id."""
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow

    MLRUNS_DIR.mkdir(exist_ok=True)
    mlflow.set_tracking_uri(uri or tracking_uri())
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(experiment,
                                 artifact_location=(MLRUNS_DIR / "artifacts").as_uri())
    mlflow.set_experiment(experiment)
    common = {k: meta[k] for k in ("eval_set_version", "index", "n_chunks", "embed_model",
                                   "chunk_size", "chunk_overlap") if k in meta}
    with mlflow.start_run(run_name=f"sweep {meta['eval_set_version']} {meta['date']}") as parent:
        mlflow.log_params({**common, "thresholds": " ".join(f"{t:.2f}" for t in meta["thresholds"]),
                           "ks": " ".join(map(str, meta["ks"])),
                           "baseline": f"{meta['baseline'][0]:.2f}/{meta['baseline'][1]}"})
        mlflow.set_tags({"stage": "M3a", "git_commit": meta.get("git_commit") or "unknown"})
        for r in results:
            with mlflow.start_run(run_name=f"t={r['threshold']:.2f} k={r['k']}", nested=True):
                mlflow.log_params({**common, "threshold": r["threshold"], "k": r["k"]})
                mlflow.log_metrics({m: float(r[m]) for m in (
                    "answerable_blocked", "abstain_reaching_model",
                    "abstain_stopped_by_threshold", "recall_at_k", "page_hit_at_k",
                    "mean_passages", "new_generation_calls") if r[m] is not None})
                mlflow.set_tags({"baseline": str(r["is_baseline"]).lower(), "stage": "M3a"})
        for f in files:
            if f.exists():
                mlflow.log_artifact(str(f))
        return parent.info.run_id


# --- CLI ----------------------------------------------------------------------------------
def _floats(text: str) -> list[float]:
    return [round(float(x), 4) for x in text.split(",") if x.strip()]


def _ints(text: str) -> list[int]:
    return [int(x) for x in text.split(",") if x.strip()]


def main(argv: list[str] | None = None) -> int:
    from src import evaluate as ev

    ap = argparse.ArgumentParser(description="Retrieval-only sweep over threshold and k.")
    ap.add_argument("--questions", default=str(ev.DEFAULT_QUESTIONS))
    ap.add_argument("--index", default=str(ev.DEFAULT_INDEX))
    ap.add_argument("--thresholds", type=_floats, default=DEFAULT_THRESHOLDS,
                    help="comma-separated, e.g. 0.36,0.37,0.38")
    ap.add_argument("--ks", type=_ints, default=DEFAULT_KS, help="comma-separated, e.g. 3,4,5")
    ap.add_argument("--no-mlflow", action="store_true", help="skip MLflow logging")
    ap.add_argument("--out-dir", default=str(ev.REPORTS_DIR))
    args = ap.parse_args(argv)
    if max(args.ks) > K_MAX:
        print(f"error: k up to {K_MAX} (passages cached per question)", file=sys.stderr)
        return 2
    baseline = (round(rp.DISTANCE_THRESHOLD, 4), rp.K_DEFAULT)
    thresholds = sorted(set(args.thresholds) | {baseline[0]})
    ks = sorted(set(args.ks) | {baseline[1]})

    questions_path = Path(args.questions)
    qset = es.load_eval_set(questions_path)
    if es.is_v1(qset):
        print("error: the sweep needs a v2 eval set (behaviours and evidence)", file=sys.stderr)
        return 2
    items = es.items_of(qset)
    collection = rp.load_persistent_collection(persist_dir=args.index)
    index_label = ev.index_label_for(args.index)
    chunk_list = es.chunks_from_collection(collection)
    chunks = {c["id"]: c for c in chunk_list}

    cache_path = retrieval_path_for(questions_path)
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}

    def _save(c):
        cache_path.write_text(json.dumps(c, indent=1), encoding="utf-8")

    need = [i for i in items if ranking_key(i["question"], index_label) not in cache]
    if need:
        try:
            rp._read_api_key()
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"Embedding {len(need)} question(s) (embedding calls only, no generation).")
    try:
        rankings = collect_rankings(items, make_query_fn(collection), cache, index_label,
                                    save=_save)
    except rp.GeminiUnavailableError as exc:
        print(f"\nStopped: {exc}\nRankings so far are cached; run again later.",
              file=sys.stderr)
        return 3

    results = sweep(items, rankings, chunks, thresholds, ks, baseline)
    today = _dt.date.today().isoformat()
    meta = {
        "date": today, "eval_set": ev.index_label_for(questions_path),
        "eval_set_version": es.set_version(qset), "n_items": len(items),
        "index": index_label, "n_chunks": len(chunk_list), "embed_model": rp.EMBED_MODEL,
        "chunk_size": rp.CHUNK_SIZE, "chunk_overlap": rp.CHUNK_OVERLAP,
        "thresholds": thresholds, "ks": ks, "baseline": baseline,
        "git_commit": ev._git_commit(),
    }

    # Sanity check: the baseline setting must reproduce what the cached
    # answers retrieved (same index, embeddings and threshold).
    answers_path = ev.results_path_for(questions_path)
    if answers_path.exists():
        recs, _ = ev.cached_records(qset, index_label,
                                    json.loads(answers_path.read_text(encoding="utf-8")),
                                    {c["id"]: c["text"] for c in chunk_list}, max_age_days=None)
        diff = [r["id"] for r in recs
                if r.get("retrieved_ids") is not None
                and r["retrieved_ids"] != retrieved(rankings[r["id"]], *baseline)]
        meta["baseline_check"] = (
            f"{len(recs) - len(diff)}/{len(recs)} cached answers retrieved the same passages"
            + (f"; differs: {', '.join(diff)}" if diff else ""))

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"sweep_{meta['eval_set_version']}_{today}"
    report = out_dir / f"{stem}.md"
    csv_path = out_dir / f"{stem}.csv"
    chart = out_dir / f"{stem}.png"
    report.write_text(render_report(results, meta, thresholds, ks), encoding="utf-8")
    write_csv(csv_path, results)
    has_chart = write_chart(chart, results, ks)
    print(f"Wrote {report}, {csv_path}" + (f", {chart}" if has_chart else ""))
    if meta.get("baseline_check"):
        print(f"Baseline check: {meta['baseline_check']}")

    base = next(r for r in results if r["is_baseline"])
    print(f"\nBaseline {baseline[0]:.2f}/k={baseline[1]}: answerable blocked "
          f"{base['answerable_blocked']}, should-abstain reaching the model "
          f"{base['abstain_reaching_model']}.")
    print("Shortlist (see the report):")
    for r in candidates(results):
        print(f"  threshold {r['threshold']:.2f}, k={r['k']}: answerable blocked "
              f"{r['answerable_blocked']}, should-abstain reaching the model "
              f"{r['abstain_reaching_model']}, new calls {r['new_generation_calls']}")

    if not args.no_mlflow:
        try:
            import mlflow  # noqa: F401
        except ImportError:
            print("\nMLflow isn't installed (pip install -r requirements-dev.txt); "
                  "skipped logging.")
            return 0
        try:
            run_id = log_to_mlflow(results, meta, [report, csv_path, chart])
        except Exception as exc:  # noqa: BLE001 - the report is written; say why logging failed
            print(f"\nMLflow logging failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            if "Application Control" in str(exc) or "DLL load failed" in str(exc):
                print("Windows blocked a compiled file (see README, \"Tuning the threshold "
                      "and k\", for the fix).", file=sys.stderr)
            return 1
        print(f"\nLogged to MLflow (experiment '{EXPERIMENT}', run {run_id}). "
              "Open it with `make mlflow-ui`.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
