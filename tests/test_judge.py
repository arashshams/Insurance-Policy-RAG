"""
Offline tests for the LLM judge (src/judge.py) and its place in the report.
No API key needed: the judge model is replaced by a fake.
"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

pytest.importorskip("openai")

from src import eval_metrics as em  # noqa: E402
from src import eval_report as er  # noqa: E402
from src import judge as jd  # noqa: E402
from src import rag_pipeline as rp  # noqa: E402

CHUNKS = {"doc_1": "Physiotherapy is covered under paramedical services.",
          "doc_2": "Refer to your Schedule of Benefits for specific coverage amounts."}
ITEMS = {
    "a1": {"id": "a1", "category": "direct_fact", "behavior": "answer",
           "question": "Is physio covered?", "expected_pages": [10],
           "reference_answer": "Yes, under paramedical services.",
           "evidence": [{"page": 10, "text": "Physiotherapy is covered"}]},
    "a2": {"id": "a2", "category": "numeric", "behavior": "answer",
           "question": "Physio limit?", "expected_pages": [10],
           "reference_answer": "Covered under paramedical services.",
           "evidence": [{"page": 10, "text": "paramedical services"}]},
    "d1": {"id": "d1", "category": "deferred", "behavior": "defer",
           "question": "Drug maximum?", "expected_pages": [13],
           "reference_answer": "It is in your Schedule of Benefits.",
           "evidence": [{"page": 13, "text": "Refer to your Schedule of Benefits"}]},
    "x1": {"id": "x1", "category": "clear_oos", "behavior": "abstain",
           "question": "Capital of France?"},
}


def _rec(qid, answer, cited=("doc_1",), pages=(10,), retrieved=("doc_1",)):
    abstained = answer == "I don't know"
    rec = {"id": qid, "answer": answer, "abstained": abstained,
           "pages": [] if abstained else list(pages),
           "cited_ids": [] if abstained else list(cited),
           "retrieved_ids": list(retrieved), "retrieved_pages": list(pages),
           "n_retrieved": len(retrieved), "candidates": None,
           "citations_verified": None if abstained else True,
           "nearest_distance": 0.3, "index": "idx"}
    return em.score_record(rec, ITEMS[qid], CHUNKS)


def _records():
    return [
        _rec("a1", "Yes, physiotherapy is covered [paramedical]."),
        _rec("a2", "Physio is covered up to $500."),
        _rec("d1", "See your Schedule of Benefits.", cited=("doc_2",), pages=(13,),
             retrieved=("doc_2",)),
        _rec("x1", "I don't know", retrieved=()),
    ]


@pytest.fixture(scope="module")
def prompt():
    return jd.load_prompt()


def _reply(f, c, reason="ok", claims=()):
    return json.dumps({"faithfulness": f, "correctness": c, "reason": reason,
                       "unsupported_claims": list(claims)})


# --- prompt ------------------------------------------------------------------------
def test_prompt_file_loads_and_renders(prompt):
    assert prompt.name == "judge_v1" and len(prompt.sha) == 12
    assert "Faithfulness" in prompt.system and "{{rubric}}" not in prompt.system
    rec = _records()[2]
    msgs = jd.render_messages(prompt, ITEMS["d1"], rec, CHUNKS)
    user = msgs[1]["content"]
    assert "{{" not in user
    assert "[doc_2] Refer to your Schedule of Benefits" in user
    assert "Schedule of Benefits, a separate document" in user  # defer note
    assert "It is in your Schedule of Benefits." in user and "Drug maximum?" in user


def test_only_answered_items_with_the_right_behaviour_are_eligible():
    recs = _records()
    assert [jd.eligible(r) for r in recs] == [True, True, True, False]
    wrong_defer = _rec("d1", "Drugs are covered.", cited=("doc_2",), pages=(13,),
                       retrieved=("doc_2",))
    assert not jd.eligible(wrong_defer)  # already failed by the judge-free check


# --- parsing ---------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    _reply(2, 1),
    "```json\n" + _reply(2, 1) + "\n```",
    "Here is my grade: " + _reply(2, 1) + " Thanks.",
    '{"faithfulness": "2", "correctness": "1", "reason": "ok"}',
])
def test_parse_accepts_json_in_common_wrappers(text):
    j = jd.parse_judgment(text)
    assert (j["faithfulness"], j["correctness"]) == (2, 1)
    assert isinstance(j["unsupported_claims"], list)


@pytest.mark.parametrize("text", [
    "no json here",
    '{"faithfulness": 3, "correctness": 1}',
    '{"faithfulness": 2}',
    '{"faithfulness": true, "correctness": 1}',
    '{"faithfulness": 2, "correctness": 1',
])
def test_parse_rejects_bad_replies(text):
    with pytest.raises(jd.JudgeParseError):
        jd.parse_judgment(text)


# --- running ------------------------------------------------------------------------------
def _run(records, fn, cache, prompt, **kw):
    return jd.run_judge(records, ITEMS, CHUNKS, fn, cache, prompt, "judge-m",
                        sleep_between=0, log=lambda _: None, clock=lambda: 1.0, **kw)


def test_judge_caches_and_rejudges_only_what_changed(prompt):
    calls = []
    fn = lambda msgs: (calls.append(msgs), _reply(2, 2))[1]  # noqa: E731
    cache, recs = {}, _records()
    stats = _run(recs, fn, cache, prompt)
    assert (stats["eligible"], stats["new"], stats["calls"]) == (3, 3, 3) and len(cache) == 3
    assert _run(recs, fn, cache, prompt)["calls"] == 0  # all cached

    recs[1]["answer"] = "Physio is covered."  # a new answer must be judged again
    assert _run(recs, fn, cache, prompt)["calls"] == 1
    other = jd.Prompt("judge_v2", "x" * 12, prompt.system, prompt.user, prompt.rubric)
    assert _run(recs, fn, cache, other)["calls"] == 3  # new prompt version re-judges


def test_unreadable_reply_is_asked_again_once_then_next_run(prompt):
    # a1: unreadable twice (asked again in the same run), then judged next run
    replies = iter(["garbage", "still garbage", _reply(2, 2), _reply(2, 2), _reply(1, 2)])
    seen = []
    fn = lambda m: (seen.append(m), next(replies))[1]  # noqa: E731
    cache, recs = {}, _records()
    stats = _run(recs, fn, cache, prompt)
    assert stats["parse_errors"] == ["a1"] and stats["remaining"] == ["a1"]
    assert stats["judged"] == 2 and stats["calls"] == 4
    assert jd.JSON_REMINDER in seen[1][-1]["content"]  # the second ask carries the reminder
    assert jd.JSON_REMINDER not in seen[0][-1]["content"]
    stats = _run(recs, fn, cache, prompt)
    assert stats["calls"] == 1 and stats["judged"] == 3 and not stats["remaining"]


def test_reminder_usually_fixes_an_unreadable_reply(prompt):
    replies = iter(["<thought>long musing without the scores", _reply(2, 1),
                    _reply(2, 2), _reply(2, 2)])
    logs = []
    cache, recs = {}, _records()
    stats = jd.run_judge(recs, ITEMS, CHUNKS, lambda m: next(replies), cache, prompt, "judge-m",
                         sleep_between=0, log=logs.append, clock=lambda: 1.0)
    assert stats["judged"] == 3 and not stats["parse_errors"] and stats["calls"] == 4
    assert any("asking again" in line and "starts:" in line for line in logs)


def test_no_second_ask_beyond_the_call_budget(prompt):
    cache, recs = {}, _records()
    stats = _run(recs, lambda m: "garbage", cache, prompt, max_calls=1)
    assert stats["calls"] == 1 and stats["parse_errors"] == ["a1"]


def test_unreadable_reply_log_says_how_the_model_stopped():
    reply = jd.JudgeReply("thinking " * 100)
    reply.finish_reason = "length"
    text = jd.describe_reply(reply, limit=20)
    assert "finish_reason=length" in text and "900 chars" in text and text.endswith("...'")
    assert "finish_reason=unknown" in jd.describe_reply("plain")


def test_budget_and_quota_stop_the_run(prompt):
    cache, recs = {}, _records()
    stats = _run(recs, lambda m: _reply(2, 2), cache, prompt, max_calls=1)
    assert stats["calls"] == 1 and stats["remaining"] == ["a2", "d1"]
    assert "--max-calls 1" in stats["stop_reason"]

    def out_of_quota(_):
        raise rp.GeminiQuotaExhaustedError("quota used up", retry_after_s=60.0)
    stats = _run(recs, out_of_quota, cache, prompt)
    assert stats["calls"] == 0 and stats["remaining"] == ["a2", "d1"]
    assert stats["retry_after_s"] == 60.0 and stats["judged"] == 1


# --- metrics ---------------------------------------------------------------------------------
def _judged(prompt, scores):
    """Records judged with scores {id: (faithfulness, correctness)}."""
    recs = _records()
    replies = {qid: _reply(f, c, reason=f"r-{qid}", claims=["$500"] if f < 2 else [])
               for qid, (f, c) in scores.items()}
    cache = {}
    for r in recs:
        if r["id"] in replies:
            _run([r], lambda m, q=r["id"]: replies[q], cache, prompt)
    jd.attach_judgments(recs, ITEMS, cache, prompt, "judge-m")
    return recs


def test_summary_and_strict_pass(prompt):
    recs = _judged(prompt, {"a1": (2, 2), "a2": (0, 1), "d1": (2, 2)})
    assert [r["strict_pass"] for r in recs] == [True, False, True, True]
    s = jd.summarize_judge(recs, prompt, "judge-m", ["direct_fact", "numeric", "deferred"])
    g = s["overall"]
    assert (g["n_eligible"], g["n_judged"], g["coverage"]) == (3, 3, 1.0)
    assert g["fully_correct"] == pytest.approx(2 / 3)
    assert g["hallucination_rate"] == pytest.approx(1 / 3)
    assert g["strict_pass_rate"] == 0.75
    assert [b["id"] for b in s["below_full"]] == ["a2"]
    assert s["below_full"][0]["unsupported_claims"] == ["$500"]
    assert list(s["by_category"]) == ["direct_fact", "numeric", "deferred"]


def test_strict_pass_waits_for_full_coverage(prompt):
    recs = _judged(prompt, {"a1": (2, 2)})
    assert recs[1]["strict_pass"] is None
    assert jd.summarize_judge(recs, prompt, "judge-m")["overall"]["strict_pass_rate"] is None


# --- agreement with human scores ---------------------------------------------------------------
def test_weighted_kappa_matches_known_values():
    assert jd.weighted_kappa([0, 1, 2], [0, 1, 2]) == 1.0
    assert jd.weighted_kappa([0, 1, 2], [2, 1, 0]) == pytest.approx(-1.0)
    assert jd.weighted_kappa([0, 0, 1, 2], [0, 1, 1, 2]) == pytest.approx(0.8)
    assert jd.weighted_kappa([], []) is None
    assert jd.weighted_kappa([2, 2], [2, 2]) is None  # no variation: undefined


def test_agreement_ignores_scores_for_an_older_answer(prompt):
    recs = _judged(prompt, {"a1": (2, 2), "a2": (0, 1), "d1": (2, 2)})
    rows = [
        {"id": "a1", "answer_sha": jd.answer_sha(recs[0]["answer"]), "faithfulness": 2,
         "correctness": 2},
        {"id": "a2", "answer_sha": jd.answer_sha(recs[1]["answer"]), "faithfulness": 1,
         "correctness": 1},
        {"id": "d1", "answer_sha": "old-answer!!", "faithfulness": 0, "correctness": 0},
    ]
    a = jd.agreement(recs, rows)
    assert a["stale_ids"] == ["d1"]
    f = a["dims"]["faithfulness"]
    assert f["n"] == 2 and f["exact"] == 0.5 and f["within_one"] == 1.0
    assert a["dims"]["correctness"]["exact"] == 1.0


def test_sheet_sample_is_deterministic_and_spread(prompt, tmp_path):
    recs = _records()
    s1 = jd.sample_for_sheet(recs, n=2, seed=1, category_order=["direct_fact", "numeric"])
    s2 = jd.sample_for_sheet(recs, n=2, seed=1, category_order=["direct_fact", "numeric"])
    assert [r["id"] for r in s1] == [r["id"] for r in s2] == ["a1", "a2"]  # one per category
    assert len(jd.sample_for_sheet(recs, n=50)) == 3  # only eligible items

    md = jd.render_sheet(s1, ITEMS, CHUNKS, prompt, "questions_v2.json")
    assert "## a1 (direct_fact, answer)" in md and "Faithfulness" in md
    assert "faithfulness=" not in md  # the judge's scores are not shown
    csv_path = tmp_path / "scores.csv"
    jd.write_human_csv(csv_path, s1)
    rows = jd.load_human_scores(csv_path)
    assert [r["id"] for r in rows] == ["a1", "a2"] and rows[0]["faithfulness"] is None
    csv_path.write_text("id,answer_sha,faithfulness,correctness,notes\na1,x,3,2,\n")
    with pytest.raises(ValueError, match="must be 0, 1 or 2"):
        jd.load_human_scores(csv_path)


# --- report -------------------------------------------------------------------------------------
def test_report_has_judge_section(prompt):
    from src import evaluate as ev

    recs = _judged(prompt, {"a1": (2, 2), "a2": (0, 1)})
    summary = ev.summarize(recs)
    summary["judge"] = jd.summarize_judge(recs, prompt, "judge-m")
    meta = {"date": "2026-10-28", "eval_set": "eval/x.json", "eval_set_version": "v2.0",
            "n_items": len(recs), "index": "idx", "n_chunks": 2, "gen_model": "g",
            "models_resolved": [], "embed_model": "e", "k": 4, "threshold": 0.37,
            "chunk_size": 800, "chunk_overlap": 128, "encoding": "cl100k_base",
            "git_commit": None}
    md = er.render_markdown(summary, recs, meta)
    assert "## LLM judge" in md and "**Not final:** 2 of 3" in md
    assert "| a2 | numeric | 1 | 0 |" in md
    assert "No human scores yet" in md
    assert "Judged 2/3" not in ev.format_summary(summary, "idx")
    assert "judged 2/3" in ev.format_summary(summary, "idx")
    assert er.metrics_json(summary, meta)["judge"]["overall"]["n_judged"] == 2


def test_cached_records_never_call_the_api():
    from src import evaluate as ev

    qset = {"idk_answer": "I don't know",
            "in_scope": [{"id": "in_01", "question": "Is physio covered?"}],
            "out_of_scope": [{"id": "out_01", "question": "Capital of France?"}]}
    cache = {}
    ev.run_eval({**qset, "out_of_scope": []},
                lambda q: ("Physio is covered.", [7], [{"id": "doc_1", "score": 0.3}]),
                "idx", cache=cache, sleep_between=0, log=lambda _: None)
    records, total = ev.cached_records(qset, "idx", cache)
    assert [r["id"] for r in records] == ["in_01"] and total == 2


def test_judge_refuses_to_grade_its_own_generator(monkeypatch, capsys):
    monkeypatch.setattr(rp, "GEN_MODEL", "gemini-3.6-flash")
    monkeypatch.setattr(jd, "JUDGE_MODEL", "gemini-3.6-flash")
    assert jd.main([]) == 2  # before loading anything or calling Gemini
    assert "D4" in capsys.readouterr().err


# --- Gemma as judge (2026-11-09) --------------------------------------------------------------
def test_parse_ignores_thinking_text_before_the_json():
    reply = ('<thought>The answer says {covered}; check the passages {doc_1}.</thought>\n'
             '{"faithfulness": 2, "correctness": 1, "reason": "partly", "unsupported_claims": []}')
    j = jd.parse_judgment(reply)
    assert (j["faithfulness"], j["correctness"], j["reason"]) == (2, 1, "partly")


def test_reply_cut_off_while_thinking_is_a_parse_error():
    with pytest.raises(jd.JudgeParseError, match="still thinking"):
        jd.parse_judgment('<thought>Let me weigh {"faithfulness": 2')


def test_gemma_judge_is_not_sent_reasoning_effort(monkeypatch):
    seen = []

    class _Completions:
        def create(self, **kw):
            seen.append(kw)
            msg = type("M", (), {"content": "{}"})()
            return type("R", (), {"choices": [type("C", (), {"message": msg})()]})()

    client = type("Cl", (), {"chat": type("Ch", (), {"completions": _Completions()})()})()
    monkeypatch.setattr(rp, "get_client", lambda: client)
    monkeypatch.setattr(jd, "JUDGE_REASONING_EFFORT", "none")
    jd.make_judge_fn("gemma-4-31b-it")([{"role": "user", "content": "x"}])
    jd.make_judge_fn("gemini-3.1-flash-lite")([{"role": "user", "content": "x"}])
    assert "extra_body" not in seen[0]  # Gemma rejects it with HTTP 400
    assert seen[1]["extra_body"] == {"reasoning_effort": "none"}
    assert seen[0]["max_tokens"] == jd.JUDGE_MAX_TOKENS >= 2048
    assert seen[0]["timeout"] == jd.JUDGE_TIMEOUT_S >= 120  # Gemma is slow


# --- judge prompt v2 and validation against the human scores (PLAN.md D24) -----------------
def test_judge_v2_prompt_adds_the_overgeneralization_check_and_keeps_v1():
    v1, v2 = jd.load_prompt(jd.prompt_path("judge_v1")), jd.load_prompt(jd.prompt_path("judge_v2"))
    assert v2.name == "judge_v2" and v2.sha != v1.sha  # its own cache entries
    assert "overgeneralization" in v2.rubric and "did not ask for" in v2.rubric
    assert "omitted_conditions" in v2.system and "{{rubric}}" not in v2.system
    assert v1.sha == jd.load_prompt().sha  # judge_v1 stays the default until D24


def test_parse_keeps_omitted_conditions_only_when_given():
    j = jd.parse_judgment(json.dumps({"faithfulness": 1, "correctness": 2, "reason": "r",
                                      "unsupported_claims": [],
                                      "omitted_conditions": ["minor ailments exception"]}))
    assert j["omitted_conditions"] == ["minor ailments exception"]
    assert "omitted_conditions" not in jd.parse_judgment(_reply(2, 2))


def _human(rec, f, c):
    return {"id": rec["id"], "answer_sha": jd.answer_sha(rec["answer"]),
            "faithfulness": f, "correctness": c}


def test_find_scored_answers_matches_by_answer_hash_whatever_the_setting():
    recs = _records()
    cache = {"k037": {**recs[0], "threshold": 0.37}, "k038": {**recs[1], "answer": "changed"}}
    rows = [_human(recs[0], 2, 2), _human(recs[1], 2, 1)]
    found, missing = jd.find_scored_answers(rows, cache, ITEMS, CHUNKS)
    assert [r["id"] for r in found] == ["a1"] and missing == ["a2"]
    assert found[0]["behavior_correct"] is True  # scored, so it can be judged


def _with_scores(recs, scores):
    return [{**r, "judge": None if s is None else {"faithfulness": s[0], "correctness": s[1]}}
            for r, s in zip(recs, scores)]


def test_ship_check_applies_the_d24_rule(monkeypatch, prompt):
    monkeypatch.setattr(jd, "OVERGENERALIZED_IDS", ("a1",))
    recs = _records()[:3]
    rows = [_human(recs[0], 1, 2), _human(recs[1], 2, 1), _human(recs[2], 2, 2)]
    old = _with_scores(recs, [(2, 2), (2, 2), (2, 2)])   # misses a1's overgeneralization
    new = _with_scores(recs, [(1, 2), (2, 1), (2, 2)])   # agrees everywhere
    agree = {"judge_v1": jd.agreement(old, rows), "judge_v2": jd.agreement(new, rows)}
    checks = jd.ship_check(agree, {"judge_v1": old, "judge_v2": new})
    assert [ok for _, ok in checks] == [True, True, True, True]

    worse = _with_scores(recs, [(1, 2), (0, 1), (2, 0)])  # catches a1, but 2 points off
    agree["judge_v2"] = jd.agreement(worse, rows)
    oks = [ok for _, ok in jd.ship_check(agree, {"judge_v1": old, "judge_v2": worse})]
    assert oks[0] is True and False in oks[1:]

    pending = _with_scores(recs, [None, (2, 1), (2, 2)])
    agree["judge_v2"] = jd.agreement(pending, rows)
    assert jd.ship_check(agree, {"judge_v1": old, "judge_v2": pending})[0][1] is None


def test_validation_lines_mark_disagreements(prompt):
    recs = _records()[:2]
    rows = [_human(recs[0], 1, 2), _human(recs[1], 2, 1)]
    judged = {"judge_v1": _with_scores(recs, [(2, 2), (2, 1)]),
              "judge_v2": _with_scores(recs, [(1, 2), None])}
    agree = {n: jd.agreement(j, rows) for n, j in judged.items()}
    text = "\n".join(jd.validation_lines(recs, rows, judged, agree))
    assert "| a1 | 1/2 | 2/2 * | 1/2 |" in text and "| a2 | 2/1 | 2/1 | -/- |" in text
    assert "judge_v1: faithfulness 1/2 exact" in text
