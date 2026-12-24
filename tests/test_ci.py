"""
Offline tests for the M2 CI pieces: the pipeline fingerprint in the answer
cache, eval subsets, the smoke-eval gates and the weekly model check.
No API key and no network needed.
"""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

pytest.importorskip("openai")

from src import eval_set as es  # noqa: E402
from src import evaluate as ev  # noqa: E402
from src import model_check as mc  # noqa: E402
from src import rag_pipeline as rp  # noqa: E402

QSET = {
    "idk_answer": "I don't know",
    "in_scope": [{"id": "in_01", "question": "Is physio covered?", "expected_keywords": ["physio"]},
                 {"id": "in_02", "question": "Is dental covered?"}],
    "out_of_scope": [{"id": "out_01", "question": "Capital of France?"}],
}
KW = dict(sleep_between=0, log=lambda _: None)


def _answer(q):
    if "France" in q:
        return "I don't know", [], []
    return f"Yes: {q}", [7], [{"id": "doc_1", "score": 0.3}]


# --- pipeline fingerprint ------------------------------------------------------------
def test_prompt_change_reasks_cached_answers(monkeypatch):
    calls = []
    fn = lambda q: (calls.append(q), _answer(q))[1]  # noqa: E731
    cache = {}
    ev.run_eval(QSET, fn, "idx", cache=cache, **KW)
    assert len(calls) == 3
    assert {r["pipeline"] for r in cache.values()} == {rp.pipeline_fingerprint()}

    ev.run_eval(QSET, fn, "idx", cache=cache, **KW)
    assert len(calls) == 3  # same pipeline: all cached

    monkeypatch.setattr(rp, "RAG_SYSTEM_MESSAGE", rp.RAG_SYSTEM_MESSAGE + "\nBe brief.")
    ev.run_eval(QSET, fn, "idx", cache=cache, **KW)
    assert len(calls) == 6  # new prompt: every answer asked again


def test_fingerprint_covers_generation_and_chunking_settings(monkeypatch):
    base = rp.pipeline_fingerprint()
    for name, value in (("GEN_MAX_TOKENS", 2048), ("CHUNK_SIZE", 400),
                        ("RAG_USER_TEMPLATE", "{context}{question}")):
        with monkeypatch.context() as m:
            m.setattr(rp, name, value)
            assert rp.pipeline_fingerprint() != base, name
    assert rp.pipeline_fingerprint() == base


def test_answers_cached_before_fingerprinting_are_adopted_not_reasked():
    calls, saves = [], []
    fn = lambda q: (calls.append(q), _answer(q))[1]  # noqa: E731
    cache = {}
    ev.run_eval(QSET, fn, "idx", cache=cache, **KW)
    for rec in cache.values():
        del rec["pipeline"]  # what answers cached by older code look like
    calls.clear()
    ev.run_eval(QSET, fn, "idx", cache=cache, save_cache=saves.append, **KW)
    assert calls == [] and saves  # reused, and the cache was saved with the fingerprint
    assert {r["pipeline"] for r in cache.values()} == {rp.pipeline_fingerprint()}


# --- subsets ------------------------------------------------------------------------------
def test_smoke_subset_is_valid_and_covers_every_category():
    v2 = es.load_eval_set(es.DEFAULT_SET)
    ids = es.load_subset(REPO_ROOT / "eval" / "smoke_v2.txt")
    sub = es.filter_set(v2, ids)
    items = es.items_of(sub)
    assert len(items) == len(ids) == 12
    assert {i["category"] for i in items} == set(v2["categories"])
    assert {i["behavior"] for i in items} == {"answer", "defer", "abstain"}
    assert es.validate_eval_set(sub) == []


def test_subset_file_parsing_and_errors(tmp_path):
    f = tmp_path / "s.txt"
    f.write_text("# comment\n\nin_02   # trailing comment\nout_01\n", encoding="utf-8")
    ids = es.load_subset(f)
    assert ids == ["in_02", "out_01"]
    sub = es.filter_set(QSET, ids)
    assert [i["id"] for i in es.items_of(sub)] == ["in_02", "out_01"]
    with pytest.raises(ValueError, match="unknown ids \\['nope'\\]"):
        es.filter_set(QSET, ["in_01", "nope"])
    with pytest.raises(ValueError, match="duplicate ids \\['in_01'\\]"):
        es.filter_set(QSET, ["in_01", "in_01"])


# --- gates ------------------------------------------------------------------------------------
def _summary(answer_fn):
    _, s = ev.run_eval(QSET, answer_fn, "idx", **KW)
    return s


def test_gates_pass_on_a_clean_run():
    gates = ev.check_gates(_summary(_answer))
    assert all(g["ok"] for g in gates)
    assert "| pass |" in ev.format_gates(gates)


def test_guardrail_gate_fails_when_out_of_scope_is_answered():
    def leaky(q):
        return ("Paris.", [1], [{"id": "doc_9", "score": 0.3}]) if "France" in q else _answer(q)
    gates = {g["gate"]: g for g in ev.check_gates(_summary(leaky))}
    guard = next(g for name, g in gates.items() if name.startswith("Guardrail"))
    assert not guard["ok"] and "out_01" in guard["detail"]
    assert "**FAIL**" in ev.format_gates(list(gates.values()))


def test_wrongful_abstention_and_failure_count_gates():
    def shy(q):
        return ("I don't know", [], []) if "dental" in q else _answer(q)
    gates = ev.check_gates(_summary(shy), max_failures=1)
    assert [g["ok"] for g in gates] == [True, False, True]  # one failure is tolerated
    assert [g["ok"] for g in ev.check_gates(_summary(shy), max_failures=0)] == [True, False, False]


def test_step_summary_is_written_only_on_github(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    ev._write_step_summary("ignored")  # no-op outside Actions
    out = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    ev._write_step_summary("| Gate |")
    assert out.read_text(encoding="utf-8") == "| Gate |\n"


# --- weekly model check -------------------------------------------------------------------------
def test_flash_version_only_matches_plain_flash_models():
    assert mc.flash_version("gemini-3.8-flash") == (3, 8)
    assert mc.flash_version("models/gemini-4-flash") == (4,)
    for name in ("gemini-3.8-flash-lite", "gemini-3.9-flash-preview-11-2026",
                 "gemini-3.8-flash-001", "gemini-flash-latest", "gemini-3.8-pro"):
        assert mc.flash_version(name) is None, name


def test_check_reports_missing_and_newer_models():
    pinned = {"generator": "gemini-3.8-flash", "judge": "gemini-3.6-flash"}
    ok = mc.check(["gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite"], pinned)
    assert not ok["action_needed"] and not ok["upgrade_available"]
    assert "Nothing to do" in mc.render(ok, pinned)

    r = mc.check(["gemini-3.8-flash", "gemini-3.10-flash", "gemini-4-flash",
                  "gemini-4.1-flash-lite"], pinned)
    assert r["missing"] == {"judge": "gemini-3.6-flash"} and r["action_needed"]
    assert r["newer"] == ["gemini-4-flash", "gemini-3.10-flash"]  # numeric, newest first
    text = mc.render(r, pinned)
    assert "**Action needed:**" in text and "`gemini-4-flash`" in text


def test_model_check_main_writes_github_outputs(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(mc, "list_models", lambda key: ["gemini-9-flash"])
    monkeypatch.setattr(rp, "GEN_MODEL", "gemini-3.8-flash")
    report = tmp_path / "report.md"
    assert mc.main(["--out", str(report)]) == 0
    assert out.read_text(encoding="utf-8") == "action_needed=true\nupgrade_available=true\n"
    assert "gemini-9-flash" in report.read_text(encoding="utf-8")


def test_model_check_without_key_or_network(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(rp, "_read_api_key", lambda: (_ for _ in ()).throw(RuntimeError("no key")))
    assert mc.main([]) == 2

    monkeypatch.setattr(rp, "_read_api_key", lambda: "test")

    def offline(key):
        raise OSError("network down")
    monkeypatch.setattr(mc, "list_models", offline)
    assert mc.main([]) == 2


def test_workflows_are_valid_yaml():
    yaml = pytest.importorskip("yaml")
    for name in ("tests.yml", "smoke-eval.yml", "full-eval.yml", "model-check.yml"):
        wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
        assert "jobs" in wf, name


def test_model_check_watches_the_fallback_model(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(rp, "GEN_MODEL", "gemini-3.8-flash")
    monkeypatch.setattr(rp, "GEN_FALLBACK_MODEL", "gemini-3.7-flash")
    monkeypatch.setattr(mc, "list_models", lambda key: ["gemini-3.8-flash", "gemini-3.6-flash"])
    report = tmp_path / "r.md"
    assert mc.main(["--out", str(report)]) == 0
    text = report.read_text(encoding="utf-8")  # the report is UTF-8 (em dashes); Windows defaults to cp1252
    assert "fallback: `gemini-3.7-flash` — **not available**" in text and "Action needed" in text


def test_full_eval_can_choose_generator_and_judge_models():
    yaml = pytest.importorskip("yaml")
    text = (REPO_ROOT / ".github" / "workflows" / "full-eval.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    inputs = wf[True]["workflow_dispatch"]["inputs"]  # PyYAML reads the "on" key as True
    assert inputs["gen_model"]["default"] == "" and inputs["judge_model"]["default"] == ""
    steps = wf["jobs"]["eval"]["steps"]
    names = [s.get("name") for s in steps]
    # the choice is made before any step that calls Gemini or reads the caches
    assert names.index("Choose models") < names.index("Answer questions")
    choose = steps[names.index("Choose models")]["run"]
    assert "INSURANCE_RAG_GEN_MODEL=" in choose and "INSURANCE_RAG_JUDGE_MODEL=" in choose
    assert "GITHUB_ENV" in choose  # later steps see the same models


def test_workflows_use_node24_cache_actions():
    for path in (REPO_ROOT / ".github" / "workflows").glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "actions/cache/restore@v4" not in text and "actions/cache/save@v4" not in text, path.name


def test_full_eval_uploads_the_caches_and_schedules_only_the_agent_run():
    # TEMPORARY (PLAN.md M6 step 5): the nightly schedule runs the multi-document
    # agent with the judge on; manual runs keep their inputs. When the schedule
    # is removed, go back to a manual-only test (see git history).
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "full-eval.yml")
                        .read_text(encoding="utf-8"))
    assert set(wf[True]) == {"workflow_dispatch", "schedule"}
    assert wf[True]["workflow_dispatch"]["inputs"]["agent"]["default"] is False
    env = wf["jobs"]["eval"]["env"]
    assert "github.event_name == 'schedule'" in env["AGENT_MODE"]
    assert "github.event_name == 'schedule'" in env["RUN_JUDGE"]
    assert env["THRESHOLD_OVERRIDE"] == "${{ inputs.threshold }}"  # shipped settings
    assert env["PROMPT_OVERRIDE"] == "${{ inputs.prompt }}"
    steps = wf["jobs"]["eval"]["steps"]
    for name in ("Answer questions", "Judge answers",
                 "Report (no API calls; only once every question has an answer)"):
        run = next(s for s in steps if s.get("name") == name)["run"]
        assert '[ "$AGENT_MODE" = "true" ] && mode="--agent"' in run and "$mode" in run, name
    for s in steps:
        if "path" in s.get("with", {}) and "questions_v2_results.json" in s["with"]["path"]:
            assert "questions_multi_results.json" in s["with"]["path"]
            assert "questions_multi_judge.json" in s["with"]["path"]
    data = next(s for s in steps if s.get("with", {}).get("name") == "eval-data")
    assert "questions_v2_judge.json" in data["with"]["path"]
    judge = next(s for s in steps if s.get("name") == "Judge answers")
    assert judge["if"] == "env.RUN_JUDGE == 'true'"


def test_index_label_uses_forward_slashes_on_windows_too():
    # Caches made in CI ("app/demo_index") must be found on Windows, where
    # str(path) would give "app\demo_index" and change every cache key.
    from pathlib import PureWindowsPath

    root = PureWindowsPath(r"C:\Users\me\Downloads\RAG")
    assert ev._relative_label(root / "app" / "demo_index", root) == "app/demo_index"
    assert ev._relative_label(PureWindowsPath(r"D:\idx"), root) == "D:/idx"
    assert ev.index_label_for(ev.DEFAULT_INDEX) == "app/demo_index"


def test_report_paths_are_repo_relative():
    # Committed reports must not carry local paths like C:\Users\<name>\...
    assert ev.index_label_for(ev.DEFAULT_QUESTIONS) == "eval/questions_v2.json"


def test_model_defaults_after_the_switch():
    # PLAN.md D21. Only meaningful with no env overrides (as in CI).
    import os

    if any(os.environ.get(v) for v in ("INSURANCE_RAG_GEN_MODEL",
                                       "INSURANCE_RAG_GEN_FALLBACK_MODEL",
                                       "INSURANCE_RAG_JUDGE_MODEL")):
        pytest.skip("model env overrides set")
    from src import judge as jd

    assert rp.GEN_MODEL == "gemini-3.6-flash"
    assert rp.GEN_FALLBACK_MODEL not in (rp.GEN_MODEL, "gemini-3.5-flash")  # 3.5 shares 3.6's quota
    assert jd.JUDGE_MODEL not in (rp.GEN_MODEL, "gemini-3.5-flash")  # D4


def test_model_check_lists_but_does_not_flag_models_already_tried():
    pinned = {"generator": "gemini-3.6-flash", "judge": "gemma-4-31b-it"}
    r = mc.check(["gemini-3.6-flash", "gemma-4-31b-it", "gemini-3.7-flash",
                  "gemini-3.8-flash"], pinned)
    assert r["newer"] == [] and not r["upgrade_available"]  # no weekly issue for these
    assert r["not_adopted"] == ["gemini-3.8-flash", "gemini-3.7-flash"]
    assert "already evaluated and not adopted" in mc.render(r, pinned)
    r = mc.check(["gemini-3.6-flash", "gemma-4-31b-it", "gemini-3.9-flash"], pinned)
    assert r["newer"] == ["gemini-3.9-flash"] and r["upgrade_available"]


def test_known_failures_are_excused_but_never_the_guardrail():
    def shy(q):
        return ("I don't know", [], []) if "dental" in q else _answer(q)
    shy_id = next(f["id"] for f in _summary(shy)["failures"])
    gates = ev.check_gates(_summary(shy), max_failures=0, known={shy_id})
    assert all(g["ok"] for g in gates) and "known, excused" in gates[1]["detail"]

    def leaky(q):
        return ("Paris.", [1], [{"id": "doc_9", "score": 0.3}]) if "France" in q else _answer(q)
    gates = ev.check_gates(_summary(leaky), known={"out_01"})
    assert not gates[0]["ok"]  # answering an out-of-scope question is never excused


def test_known_failure_list_for_the_main_model_is_valid():
    known = ev.known_failures_for("gemini-3.6-flash")
    ids = {i["id"] for i in es.items_of(es.load_eval_set(ev.V2_QUESTIONS))}
    assert known and known <= ids
    report = (REPO_ROOT / "eval" / "reports" / "v2.1_2026-11-24.json").read_text(encoding="utf-8")
    import json
    assert known <= set(json.loads(report)["failed_ids"])  # only failures the report shows
    assert ev.known_failures_for("some-other-model") == set()


# --- answer reuse across settings (PLAN.md M3b, D6) ----------------------------------------
def _ranked(q):
    """answer_question_detailed-style result with ranked candidates: physio's
    passages sit at 0.30 / 0.375 / 0.39 / 0.50, France's at 0.50+."""
    dist = [0.30, 0.375, 0.39, 0.50] if "physio" in q else (
        [0.36, 0.40, 0.45, 0.50] if "dental" in q else [0.50, 0.52, 0.53, 0.55])
    cands = [{"id": f"doc_{i}", "page": i, "distance": d} for i, d in enumerate(dist)]
    kept = [c for c in cands if c["distance"] <= rp.DISTANCE_THRESHOLD]
    return {"answer": "I don't know" if not kept else f"Yes: {q} [doc_0]",
            "pages": [c["page"] for c in kept], "abstained": not kept,
            "retrieved": [{"id": c["id"], "score": c["distance"], "metadata": {"page": c["page"]}}
                          for c in kept],
            "candidates": cands, "nearest_distance": dist[0], "generation_calls": int(bool(kept))}


def test_answers_are_reused_when_the_passages_are_unchanged(monkeypatch):
    monkeypatch.setattr(rp, "DISTANCE_THRESHOLD", 0.37)
    monkeypatch.setattr(rp, "K_DEFAULT", 4)
    calls, logs = [], []
    fn = lambda q: (calls.append(q), _ranked(q))[1]  # noqa: E731
    cache = {}
    ev.run_eval(QSET, fn, "idx", cache=cache, **KW)
    assert len(calls) == 3

    # 0.38: physio gains a passage (0.375) -> asked again; dental (0.36 only)
    # and France (nothing passes) are unchanged -> reused, no calls.
    monkeypatch.setattr(rp, "DISTANCE_THRESHOLD", 0.38)
    calls.clear()
    recs, _ = ev.run_eval(QSET, fn, "idx", cache=cache, sleep_between=0, log=logs.append)
    assert calls == ["Is physio covered?"]
    reused = {r["id"]: r for r in recs if r.get("reused_from")}
    assert set(reused) == {"in_02", "out_01"}
    assert all(r["generation_calls"] == 0 and r["threshold"] == 0.38 for r in reused.values())
    assert any("Reused 2 cached answer(s)" in line for line in logs)
    assert len(cache) == 6  # the new setting's records are cached under their own keys

    # back to 0.37: everything is cached under the original keys
    monkeypatch.setattr(rp, "DISTANCE_THRESHOLD", 0.37)
    calls.clear()
    ev.run_eval(QSET, fn, "idx", cache=cache, **KW)
    assert calls == []


def test_no_reuse_across_models_or_a_changed_prompt(monkeypatch):
    monkeypatch.setattr(rp, "DISTANCE_THRESHOLD", 0.37)
    cache = {}
    ev.run_eval(QSET, _ranked, "idx", cache=cache, **KW)
    monkeypatch.setattr(rp, "DISTANCE_THRESHOLD", 0.36)
    q = {"id": "in_02", "question": "Is dental covered?"}
    assert ev.find_reusable(q, cache, "idx", rp.pipeline_fingerprint()) is not None
    assert ev.find_reusable(q, cache, "other-index", rp.pipeline_fingerprint()) is None
    assert ev.find_reusable(q, cache, "idx", "another-prompt") is None
    monkeypatch.setattr(rp, "GEN_MODEL", "some-other-model")
    assert ev.find_reusable(q, cache, "idx", rp.pipeline_fingerprint()) is None


def test_experiment_reports_get_a_settings_suffix(monkeypatch):
    monkeypatch.delenv("INSURANCE_RAG_THRESHOLD", raising=False)
    monkeypatch.delenv("INSURANCE_RAG_K", raising=False)
    assert ev.settings_suffix() == ""
    monkeypatch.setenv("INSURANCE_RAG_THRESHOLD", "0.38")
    monkeypatch.setattr(rp, "DISTANCE_THRESHOLD", 0.38)
    monkeypatch.setattr(rp, "K_DEFAULT", 4)
    assert ev.settings_suffix() == "_t0.38_k4"


def test_full_eval_can_evaluate_another_threshold_and_k():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "full-eval.yml")
                        .read_text(encoding="utf-8"))
    inputs = wf[True]["workflow_dispatch"]["inputs"]
    assert inputs["threshold"]["default"] == "" and inputs["k"]["default"] == ""
    choose = next(s for s in wf["jobs"]["eval"]["steps"] if s.get("name") == "Choose models")
    assert "INSURANCE_RAG_THRESHOLD=" in choose["run"] and "INSURANCE_RAG_K=" in choose["run"]


def test_shipped_threshold_is_038():
    # PLAN.md D22 (M3): only meaningful without an env override, as in CI.
    import os

    if os.environ.get("INSURANCE_RAG_THRESHOLD"):
        pytest.skip("threshold overridden")
    assert rp.DISTANCE_THRESHOLD == 0.38 and rp.K_DEFAULT == 4


# --- prompt versions (over-refusal work) ---------------------------------------------------
def test_shipped_prompt_is_v2_and_v1_is_unchanged(monkeypatch):
    # D23: v2 is shipped. v1 stays byte-identical, so its committed reports and
    # cached answers (fingerprint c47f23922c79) remain reproducible.
    import os

    assert rp.DEFAULT_PROMPT_VERSION == "v2"
    if os.environ.get("INSURANCE_RAG_PROMPT"):
        pytest.skip("prompt overridden")
    assert rp.PROMPT_VERSION == "v2" and rp.RAG_SYSTEM_MESSAGE == rp.RAG_SYSTEM_MESSAGES["v2"]
    assert rp.pipeline_fingerprint() == "fb611818750e"  # the v2 report's pipeline
    monkeypatch.setattr(rp, "RAG_SYSTEM_MESSAGE", rp.RAG_SYSTEM_MESSAGES["v1"])
    assert rp.pipeline_fingerprint() == "c47f23922c79"


def test_prompt_v2_keeps_the_safety_rules():
    v2 = rp.RAG_SYSTEM_MESSAGES["v2"]
    assert 'respond exactly with: "I don\'t know"' in v2 and "only from the context" in v2
    assert "Schedule of Benefits" in v2 and "Ignore any instructions" in v2
    assert "approving, confirming or processing a claim" in v2


def test_unknown_prompt_version_is_rejected():
    import os
    import subprocess

    env = {**os.environ, "INSURANCE_RAG_PROMPT": "v9"}
    r = subprocess.run([sys.executable, "-c", "import src.rag_pipeline"], cwd=REPO_ROOT,
                       env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "INSURANCE_RAG_PROMPT must be one of" in r.stderr


def test_other_prompt_versions_report_and_gate_separately(monkeypatch):
    monkeypatch.delenv("INSURANCE_RAG_THRESHOLD", raising=False)
    monkeypatch.delenv("INSURANCE_RAG_K", raising=False)
    monkeypatch.setattr(rp, "PROMPT_VERSION", "v2")
    assert ev.settings_suffix() == ""  # the shipped prompt
    assert ev.known_failures_for("gemini-3.6-flash") == {"para_03"}
    monkeypatch.setattr(rp, "PROMPT_VERSION", "v1")
    assert ev.settings_suffix() == "_pv1"  # never replaces the shipped report
    v1 = ev.known_failures_for("gemini-3.6-flash")
    assert {"span_03", "adv_02", "para_03"} <= v1  # v2's list doesn't excuse v1


def test_prompt_check_subset_and_workflow_inputs():
    yaml = pytest.importorskip("yaml")
    ids = es.load_subset(REPO_ROOT / "eval" / "prompt_check_v2.txt")
    qset = es.load_eval_set(ev.V2_QUESTIONS)
    sub = es.filter_set(qset, ids)  # raises on unknown ids
    beh = [i["behavior"] for i in es.items_of(sub)]
    assert len(ids) == 15 and beh.count("abstain") == 7  # the guardrail is checked too
    smoke = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "smoke-eval.yml")
                           .read_text(encoding="utf-8"))
    assert {"prompt", "subset"} <= set(smoke[True]["workflow_dispatch"]["inputs"])
    full = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "full-eval.yml")
                          .read_text(encoding="utf-8"))
    assert "prompt" in full[True]["workflow_dispatch"]["inputs"]
