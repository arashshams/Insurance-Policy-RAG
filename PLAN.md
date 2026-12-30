# PLAN.md — Insurance-Policy-RAG: production upgrade plan and handoff

**Read this file first.** It is the single source of truth for the upgrade
of this project into a production-grade LLM system: the goal, the rules, the
current state, decisions already made (and why), the milestone plan with
acceptance criteria, and a progress log. It is written so that a new person
or agent can pick up the work without the conversation that produced it.

**Keep it current.** Every PR that advances the plan must also update the
status checkboxes and append to the [Progress log](#9-progress-log).

Last updated: 2026-12-11 (prompt v2 check passed; full evaluation of v2 on a temporary nightly schedule; see "Where we are")

---

## Where we are (read this first when resuming)

- **Status (2026-11-03):** M0 (PR #21), M1a (PR #22), M1b (PR #23), the
  quota fail-fast fix (PR #24), M1c (PR #25, LLM judge) and the pinned
  generator model (PR #26, D15) and **M2 (PR #27, CI)** are merged. M2 is
  set up: the `GEMINI_API_KEY` repository secret is added (key in a separate
  Google Cloud project), and the model check was tested (fake model ->
  "action needed" issue opened, then closed; real run -> both pinned
  models available, nothing newer, no issue). The CI tidy-up PR (#29,
  Node 24 action versions) is merged; its smoke eval was the first real one
  and passed (3/3 checks).
- **M4 (Docker + Cloud Run) is done (2026-11-03).** The API runs on Cloud
  Run (project `insurance-rag-api`, `us-central1`):
  https://insurance-rag-api-139157417718.us-central1.run.app
  and the live Streamlit app sends demo questions to it ("Demo served by
  API"). Verified: `/health` OK; `/ask` answered correctly in 5.4 s with the
  main model (page 10 cited). On the way: Gemini's `gemini-3.8-flash`
  returned 503 "high demand" on two days, which led to the API fail-fast fix
  (PR #31) and the serving fallback model (PR #32, D19). The fallback
  (`gemini-3.6-flash`) passed the guardrail on the smoke subset but
  over-refused two answerable items (see D19); kept on purpose. Closing PR
  #33 (API root page) is merged and deployed; the app's "Demo served by
  API" link now shows the service description.
- **M5 (privacy-safe monitoring) is done (2026-11-04).** PRs #34 and #35
  merged; Firestore `(default)` database (Standard edition, Native mode,
  us-central1, restrictive rules) set up; the app's Monitoring page shows
  the live numbers (Streamlit Cloud needed a "Reboot app" to pick up #35).
  **First finding from the dashboard:** the backup model answered all 3
  questions on 2026-11-04 (median 21.7 s): `gemini-3.8-flash` returned slow
  503s ("high demand", 16-20 s to arrive) or timed out at 20 s, three days
  running. PR #36: the main model's single attempt gets 8 s when a backup
  exists (`INSURANCE_RAG_PRIMARY_TIMEOUT=8` in the container), so outages
  should cost ~10 s per answer instead of ~20. **Live only since
  2026-11-09** (revision `insurance-rag-api-00006-8vr`): the 2026-11-04
  deploy ran before PR #36 was pulled. To confirm: the dashboard's median
  response time.
- **Status (2026-11-09): `gemini-3.8-flash` is unusable for this project.**
  Slow 503s and timeouts on 2026-11-02, 03 (one success), 04 and 09; the
  full-eval run on 2026-11-09 answered 0/65; a one-word curl test got no
  response at all in 60 s (HTTP 000), while `gemini-3.6-flash` answered in
  2.4 s (HTTP 200). The live demo answers only through the backup.
  **Decision in progress (D15 upgrade path):** evaluate `gemini-3.6-flash`
  as the generator on all 65 items (full-eval inputs from PR #37). Judge:
  **`gemma-4-31b-it`** (D4, changed 2026-11-09 after testing candidates on
  the CI key): `gemini-3.7-flash` gave no response in 60 s like 3.8;
  `gemini-3.5-flash` requests are **counted against `gemini-3.6-flash`'s
  quota** (Google's 429 says "limit: 20, model: gemini-3.6-flash"), so it
  is not a different judge and shares the generator's 20/day;
  `gemini-3.1-pro-preview` has a free limit of 0; `gemini-2.5-*` are
  retired for new users. Branch `judge-gemma`: Gemma is the default judge.
  If the report holds up, a follow-up PR makes `gemini-3.6-flash` the main
  model (and picks a new backup).
- **First complete v2 run (2026-11-22, `gemini-3.6-flash`, judge Gemma):**
  committed as `eval/reports/v2.0_2026-11-22.md` (+ `.json`) with a written
  failure analysis, `eval/reports/v2.0_2026-11-22_analysis.md`.
  - **Headline:** 55/65 pass (85%); judge: 40/40 fully faithful,
    **hallucination 0%**, 82% fully correct (the rest 1/2, incomplete);
    guardrail 17/18 (the 18th, `adv_06`, refused in its own words, a
    scoring artifact of the exact-"I don't know" rule).
  - **Failures:** 4 model over-refusals (`span_04`, `defer_01`, `adv_02`,
    `adv_04`; stable, same as the 2026-11-03 smoke check); 3 threshold
    misses at 0.370-0.388 (an overlap with should-abstain items, for M3);
    2 labelling gaps (`para_06`, `num_08`: correct answers citing another
    valid passage), fixed in **eval set v2.1** (alternative evidence only:
    cached answers and judgments still valid, no API calls to re-score).
  - **The 2026-11-17 nightly schedule is removed** (65/65 done). Its runs
    started hours late (GitHub delays scheduled jobs), but they finished
    the run. full-eval now also uploads the answer and judge caches
    (`eval-data` artifact) for local hand-scoring.
- **Judge validation (2026-11-24):** owner hand-scored 20 answers.
  Faithfulness 18/20 exact, correctness 17/20 exact, none more than one
  point apart. The judge missed two overgeneralizations (`adv_05`,
  `adv_08`: rules stated without their exceptions), so the judge's "100%
  fully faithful" is an upper bound (90% on the human sample; hallucination
  0% either way). The judge was also stricter on details the question
  didn't ask for (`multi_05`, `defer_03`). Final report:
  `eval/reports/v2.1_2026-11-24.md`, 57/65 pass.
- **Main model `gemini-3.6-flash` is live (D21, PR #45, deployed
  2026-11-27).** `/health`: `model_default` `gemini-3.6-flash`,
  `model_fallback` `gemini-3.1-flash-lite`. First `/ask` after the deploy
  was answered by the backup (correct, cited pages 10 and 14): 3.6 did not
  answer within its 8 s first attempt. The Streamlit app (rebooted) answered
  the same question correctly. The backup passed three smoke checks (11/12,
  guardrail held; see D21).
- **Watch:** the Monitoring page's backup share. If 3.6 often misses its 8 s
  first attempt while healthy (not just during overloads), raise
  `INSURANCE_RAG_PRIMARY_TIMEOUT` a little (it must stay within the API's
  overall time budget, D19).
- **Next items (propose plans first):**
  1. **Prompt v2 shipped and live (D23; PRs #54, #55; deployed and app
     rebooted 2026-12-15).** Report `eval/reports/v2.1_2026-12-15_pv2.md`:
     64/65, guardrail 18/18, judge fully correct 91% (44/46 judged),
     hallucination 0%; only `para_03` (threshold) fails.
  2. **In progress: judge prompt v2 (D24, branch `judge-v2`).**
     `eval/prompts/judge_v2.md` adds an overgeneralization check (a rule
     stated without an exception that applies to the question: faithfulness
     1), stops lowering correctness for details the question didn't ask for,
     asks for `omitted_conditions` and brief reasoning (judge max tokens
     2048 -> 4096 after `span_01`'s cut-off reply). `make judge-validate`
     judges only the 20 hand-scored answers (found by answer hash in the
     answer cache; they come from the 0.37 run) with judge_v1 and judge_v2.
     Next: owner runs it locally (judge quota only); if D24's rule passes, a
     small PR makes judge_v2 the default and re-judges the current answers
     (one manual full-eval run with the judge on).
     Owner decided (2026-12-16) to do both this and M6, alternating small
     PRs: M6 step 1 (document ids in the pipeline, no quota) is built while
     the judge check runs. **Status (2026-12-22):** PR #56 merged; the
     owner's local check found all 20 hand-scored answers and reused every
     judge_v1 score, but judge_v2 got no answer yet: `gemma-4-31b-it`
     returned 503 "high demand" on every try (Dec 17-22, also for a one-word
     test). Retry at quiet hours; if it stays overloaded, a small nightly
     GitHub job could run the check instead.
  3. M6 (multi-document agent; owner decided to do it, 2026-12-16), then the
     final README / resume pass.
- **Free-tier budget:** 20 generation requests per day per project and
  model (D13). Full v2 answers need ~60, the judge up to ~47 on its own
  model's quota; the CI smoke eval up to ~12 per relevant PR. Runs resume
  from the cache, so spreading them over days is fine.
- **Owner runs anything that calls Gemini** (no key in agent sessions);
  design each step as one command (`make eval ...`).
- **Push access:** the agent session used so far could not push to the repo
  (git proxy 403 even after the repo was added to the session); commits were
  delivered as `git am` mailbox files and pushed by the owner. Check push
  access at the start of a new session (`git push --dry-run`).

---

## 1. Goal

Owner: Arash Shamseddini (GitHub `arashshams`), data scientist. This is his
public portfolio project.

Upgrade the existing RAG assistant (answers questions about an insurance
policy PDF, grounded in the document, cited by page, abstains with
"I don't know") into a production-grade LLM system that demonstrates:
rigorous evaluation, CI, experiment tracking, cloud deployment, privacy-safe
monitoring, and one agentic component.

**Target end state:** a containerized FastAPI backend deployed to the cloud,
called by the Streamlit app over HTTP; a large, versioned evaluation set with
LLM-as-judge scoring; evaluation in CI; MLflow experiment tracking;
privacy-safe monitoring with a dashboard; an agentic multi-document mode.

Final deliverables also include an updated README (architecture diagram,
evaluation report, deployment and monitoring sections) and 2–3 honest resume
bullets describing only what was actually built.

## 2. Non-negotiable rules

1. **Free by default.** Runs on the Gemini free tier and free/cheap hosting.
   Anything paid is optional and clearly documented.
2. **No sensitive content in the repo.** Never commit real policy content,
   user uploads, API keys or secrets. Use environment variables.
3. **Privacy guarantee for uploads.** Uploaded PDFs are never written to disk
   and are freed from memory (on file switch or after an idle TTL). Their
   text *is* sent to the Gemini API to embed and answer, and the app tells
   users so before upload. Do not weaken either half of this.
4. **One shared pipeline.** `src/rag_pipeline.py` is the only implementation
   of chunking, embedding, retrieval and generation. New features extend it;
   no duplicate code paths (notebooks, app, API, eval and agent all import it).
5. **Every quality claim comes from the evaluation harness**, with a results
   summary committed (see decision D2).
6. **Respect free-tier rate limits.** Evaluation calls are sequential, paced,
   cached and resumable.

## 3. Working conventions (how this project is run)

- **Plan before code.** For each milestone, propose a plan and wait for the
  owner's approval before writing code.
- **Branches and PRs.** One branch per milestone (or per sub-step for big
  milestones), small PRs with clear descriptions. `master` must stay working
  after every merge. Default branch: `master`.
- **Commit authorship.** All commits are authored *and* committed as
  `Arash Shamseddini <74572907+arashshams@users.noreply.github.com>`.
  **No AI attribution anywhere:** no `Co-Authored-By` trailers, no session
  links, no "Generated with" lines in commits or PR descriptions.
- **Explain design choices briefly** (in PR descriptions and the README) so
  the owner can defend them in interviews.
- **Tests are offline.** `pytest tests/` must pass with no API key and no
  network: embeddings and generation are faked. Anything needing Gemini goes
  in the evaluation harness, not the unit tests.
- **Who runs what.** Agents usually have no Gemini key. Evaluations, judge
  runs, sweeps and deploy checks are run by the owner on his machine and the
  output pasted back. Design every step so the owner can run it with one
  command.
- **Owner's local setup:** Windows, Git Bash, Miniforge, a conda env named
  `rag` with Python 3.11, repo cloned at `~/Downloads/RAG`. Notes:
  - `numpy==1.26.4` (pinned) has no wheels for Python >= 3.13; use 3.11.
  - In Git Bash: `export GEMINI_API_KEY="..."` (no spaces around `=`).
  - `make` is not installed by default on Windows (`conda install make`
    provides it); every Makefile target must also be documented as the plain
    command it runs.
  - Opening `app/demo_index/` with ChromaDB rewrites its files. After running
    the app or an evaluation locally, `git restore app/demo_index` before
    committing.
  - `Failed to send telemetry event ... capture() takes 1 positional
    argument` lines come from the pinned ChromaDB version and are harmless.
- **If the agent cannot push** (repo not authorized for the session), export
  commits with `git format-patch --stdout origin/master..HEAD > x.mbox`; the
  owner applies them with `git am x.mbox` on a new branch and opens the PR.

## 4. Current state (as of 2026-10-26, `master` @ PR #20)

### Architecture

```
PDF -> pypdf text per page -> scramble-ratio page filter
    -> chunking (cl100k_base, 800 tokens, overlap 128; per page, page kept in metadata)
    -> gemini-embedding-001 (3072-dim) -> ChromaDB (cosine)
    -> retrieve k=4, drop chunks with cosine distance > 0.37
    -> nothing left? -> "I don't know" (no LLM call)
    -> gemini-flash-latest, temperature 0, prompt: answer only from context,
       cite passage ids like [doc_12]; say exactly "I don't know" otherwise
    -> strip citation tags; pages = pages of cited passages
```

Gemini is called through its OpenAI-compatible endpoint with the `openai`
client. Transient errors (429, 5xx, connection errors, timeouts) are retried
with exponential backoff (`_call_with_backoff`); when retries run out,
`GeminiUnavailableError` is raised.

### Key files

| Path | What it is |
| --- | --- |
| `src/rag_pipeline.py` | The shared pipeline (config, embedding, index build, retrieval, generation, `is_abstention`, citations). |
| `src/evaluate.py` | Evaluation harness, CLI `python -m src.evaluate` (`--index`, `--pdf`, `--questions`, `--results`, `--report`, `--no-report`, `--no-cache`, `--max-age-days`, `--sleep`). Runs eval set v2 by default; v1 via `make eval-v1`. |
| `src/eval_metrics.py` | Judge-free metrics: per-item scoring by `behavior`, abstention precision/recall, retrieval, citation/evidence checks, per-behaviour/category aggregation. |
| `src/eval_report.py` | Markdown report + metrics JSON per run (`eval/reports/<set version>_<date>.md/.json`). |
| `src/judge.py`, `eval/prompts/judge_v1.md` | LLM judge (M1c): pinned judge model scores faithfulness + correctness 0–2; `make judge` (resumable, `--max-calls`), `make judge-sheet` (human scoring sheet + CSV), judge-human agreement in the report. |
| `src/guardrails.py` | `RateLimiter` (sliding window) and `UploadIndexRegistry` (idle TTL + cap for in-memory upload indexes). |
| `app/streamlit_app.py` | Streamlit UI: bundled-policy demo + per-session upload mode. Calls the API over HTTP for the demo when `INSURANCE_RAG_API_URL` is set. |
| `app/demo_index/` | Committed, pre-built Chroma index of the SAMPLE policy (38 chunks). |
| `api/main.py` | FastAPI: `GET /health`, `POST /ask` over the demo index; optional bearer token, rate limits, 503 on Gemini outage. Not deployed anywhere yet. |
| `notebooks/01`–`02` | Ingestion / indexing walkthroughs (still contain their own code; see backlog). |
| `notebooks/03_insurance_policy_rag.ipynb` | End-to-end walkthrough; imports the shared module. |
| `notebooks/04_evaluation.ipynb` | Notebook runner for `src/evaluate.py`. |
| `notebooks/eval/eval_questions.json` | Eval set v1: 12 in-scope + 6 out-of-scope. Each in-scope item has `expected_keywords` and `expected_pages`. Still runnable (`make eval-v1`); the app's example questions must come from it. |
| `eval/questions_v2.json`, `eval/questions_v2_review.md` | Eval set v2 (65 items, see M1a) and its generated review table. |
| `src/eval_set.py` | Load/validate eval sets, check evidence against an index, render review tables. |
| `tests/` | 42 offline tests (pipeline, guardrails, eval harness, API). |
| `.github/workflows/tests.yml` | CI: `ruff check` + `pytest` on push to `master`/`new_dev` and on PRs (Python 3.11). |
| `.github/workflows/smoke-eval.yml` | CI (M2): 12-question smoke eval (`eval/smoke_v2.txt`) with gates on PRs that touch `src/`, `eval/`, the index or requirements; fresh answers; skips without the secret or on quota. |
| `.github/workflows/full-eval.yml` | Manual full eval (+ optional judge); answer/judge caches persist in the GitHub cache; report as artifact. |
| `.github/workflows/model-check.yml`, `src/model_check.py` | Weekly: pinned generator/judge models still listed? newer Flash? Opens/updates one `model-check` issue. |
| `Makefile`, `requirements-dev.txt`, `ruff.toml` | Dev tasks (`make help`), pinned test/lint tools, lint config. |
| `.streamlit/config.toml` | Upload size cap. |

### Public API of `src/rag_pipeline.py` (use these, don't re-implement)

- `build_index_from_pdf(source, persist_dir=None, collection_name=None, source_name=..., max_pages=None, max_chunks=None, doc_id="policy", id_prefix="doc") -> (collection, chunks)`
- M6: `add_document(collection, source, doc_id, id_prefix, ...) -> chunks` (adds another PDF; chunk ids `<id_prefix>_<n>`; labels a pre-M6 index's chunks `policy` in place, no re-embedding), `documents_in(collection)`, `doc_id_of(metadata)`; chunk metadata `{page, source, doc_id}` (no `doc_id` = `policy`)
- `load_persistent_collection(persist_dir, collection_name)`, `drop_collection(collection)`
- `retrieve_top_k(collection, query, k, threshold, doc_ids=None) -> [ {id, text, metadata, score} ]` (`doc_ids`: search only those documents)
- `answer_question(collection, question, k, model_name, threshold, doc_ids=None) -> (answer, pages, retrieved)`
- `answer_question_detailed(..., doc_ids=None) -> dict` with `answer, pages, sources` ({doc_id, page}), `retrieved, abstained, cited_ids, citations_verified, nearest_distance, candidates, threshold, model_requested, model_resolved, finish_reason` (`candidates`: id, page and distance of all top-k chunks before the threshold; no text)
- `is_abstention(answer)`, `extract_citations(answer, valid_ids)`
- Errors: `DocumentTooLargeError`, `GeminiUnavailableError`

All config is env-overridable (`INSURANCE_RAG_*`; see the Config section of
the module, `src/guardrails.py`, `app/README.md`, `api/README.md`).

### Latest evaluation results (owner's run after PR #20)

Shipped demo index, `gemini-flash-latest`, eval set v1 (12 in + 6 out):

- Out-of-scope abstention 100% (6/6): 4 stopped by the distance threshold,
  2 near-misses (`out_05` pet vet bills at 0.335, `out_06` Manulife mortgage
  at 0.366) passed the threshold and were refused by the model.
- In-scope: 12/12 answered; retrieval hit, retrieval page, citation page and
  keyword rates all 100%.
- Closest-passage distance: in-scope max 0.344 (`in_06`), out-of-scope min
  0.335 (`out_05`); the sets overlap, so no threshold alone separates them.
- Close to the cutoff: `in_01` 0.336, `in_06` 0.344 (in-scope); `out_04`
  0.397 (out-of-scope).

### Known limitations

- 0.37 is calibrated on one sample policy only; uploads use
  `INSURANCE_RAG_UPLOAD_THRESHOLD` (defaults to 0.37) and the UI warns about it.
- The generator is pinned to `gemini-3.8-flash` (D15; until 2026-10-28 it was
  the moving alias `gemini-flash-latest`, which then pointed to that model).
  A pinned model can be retired: Google posts shutdown dates on its
  deprecations page, and forum reports say models sometimes stop accepting
  new users earlier than announced. The weekly model check (M2) watches for this.
- **Free-tier quota: 20 generation requests per day** for that model. A full
  v2 run needs up to ~60 generation calls (threshold abstentions need none),
  so it takes ~3 days on the free tier. See D13.
- Eval set v1 is small (18 questions), single policy, keyword-based scoring.
- Pinned deps are old (`openai==1.14.3`, `chromadb==0.4.24`,
  `httpx==0.27.2` held back for openai compatibility).

## 5. Decisions made (and why)

| ID | Decision | Why | Status |
| --- | --- | --- | --- |
| D1 | Keep the distance threshold at **0.37**. | Latest run: near-miss out-of-scope questions overlap real ones (0.335 vs up to 0.344); lowering the cutoff would reject real questions. The model's refusal handles near-misses ("two-layer guardrail"). | Decided |
| D2 | Raw eval cache `notebooks/eval/eval_results.json` stays git-ignored; commit a **versioned summary per run** instead (`eval/reports/<set-version>_<date>.md` + small metrics JSON). | Satisfies rule 5 without churning a large cache file. | Decided (owner, 2026-10-26) |
| D3 | **M4 option (a):** upload mode keeps running inside the Streamlit process; the deployed API serves the bundled demo policy. | Cloud hosts may run several instances and stop idle ones, so per-session in-memory indexes on the API would vanish or hit the wrong instance. Alternatives: (b) single-instance API with expiring upload session IDs, (c) re-embed per request (private but costly). | Decided (owner, 2026-10-26) |
| D4 | LLM judge uses a **pinned** model version, different from the generator: default `gemini-3.6-flash` (`INSURANCE_RAG_JUDGE_MODEL`). | `-latest` aliases make judge scores drift; a different model reduces self-grading bias; on the free tier each model has its own daily quota, so judging doesn't use the generator's. Still a Gemini judge of Gemini answers: agreement with the owner's hand scores is reported. A judge from another provider is a possible later upgrade. | Decided (owner, 2026-10-28) **Enforced since 2026-11-09:** `src/judge.py` and the full-eval workflow stop if the judge is the generator. **Judge changed to `gemma-4-31b-it` (2026-11-09):** an open model from a different family than the Gemini generator, with its own free quota; `gemini-3.5-flash` was rejected because Google counts its requests against `gemini-3.6-flash`'s quota (so it may be the same model underneath), `gemini-3.7-flash` did not respond, `gemini-3.1-pro-preview` has no free quota. Gemma rejects `reasoning_effort` (HTTP 400) and writes `<thought>...</thought>` before its JSON, so the judge skips that setting for Gemma, strips the thinking, allows 2,048 output tokens and a 180 s timeout. Lesson: a different model *name* is not enough; check which quota (and so which model) the 429 names. |
| D16 | **Pipeline fingerprint in cached answers:** each answer records a hash of the prompts, generation budget, reasoning setting, chunking and IDK string (`rag_pipeline.pipeline_fingerprint()`); a cached answer is reused only if it matches. Answers cached before this change (no fingerprint) adopt the current one once. | The cache key covered question/index/model/threshold/k but not the prompt, so editing the prompt silently reused old answers in reports and would hide regressions in CI. Adoption keeps the owner's in-progress v2 run (nothing changed since those answers). | Decided (owner, 2026-10-29) |
| D17 | **CI evaluation design:** smoke eval of 12 items (`eval/smoke_v2.txt`, every category, edge cases of the guardrail) runs automatically on PRs touching `src/`, `eval/`, `app/demo_index/` or `requirements.txt`, always with fresh answers and `--max-calls 15`; gates: no abstain item answered, no answerable item abstained, at most 1 failed item; no judge in CI. Skips (not fails) without the secret (forks) or on a quota stop. Full eval is manual only, resumable through the GitHub cache. Model check weekly. | Catches regressions where the PR changes behaviour while keeping quota use small; strict on the guardrail, tolerant of one off answer; quota or forks never block a PR. A scheduled full eval would only re-measure the pinned, unchanged system. | Decided (owner, 2026-10-29) |
| D24 | **Judge prompt v2: ship rule (fixed before the results).** judge_v2 becomes the default judge only if, on the 20 hand-scored answers: it gives faithfulness below 2 to `adv_05` and `adv_08`; its exact agreement with the human is at least judge_v1's on both faithfulness (18/20) and correctness (17/20); and it is never more than one point from the human. Otherwise judge_v1 stays and the result is documented. | Owner's hand check (2026-11-24): judge_v1 missed two overgeneralizations (rules stated without their exceptions), so "fully faithful" is reported as a range (90-100%); it was also stricter than the human on details the question didn't ask for (`multi_05`, `defer_03`). Multi-document questions (M6) hinge on exceptions and overrides, so the judge must catch this before M6 is evaluated. Caveat: 20 items, so one item moves agreement by 5 points. | Rule decided (owner, 2026-12-16); result pending. |
| D23 | **Shipped prompt v2** (`INSURANCE_RAG_PROMPT`, default `v2`; v1 kept and reproducible, fingerprint `c47f23922c79`). v2 keeps every v1 safety rule and adds: combine passages, point to the Schedule of Benefits, ignore instructions / correct false premises in the question, action requests get exactly "I don't know". Known failures are per prompt (`gemini-3.6-flash.txt` for v2, `gemini-3.6-flash_v1.txt`). | Full evaluation at 0.38 (`eval/reports/v2.1_2026-12-15_pv2.md`, pipeline `fb611818750e`) vs v1 (`v2.1_2026-12-06_t0.38_k4.md`): 64/65 vs 58/65; all 5 model over-refusals fixed (`span_03`, `span_04`, `defer_01`, `adv_02`, `adv_04`); guardrail 18/18 vs 17/18 (11 by threshold, 7 by the model; `adv_06` now exactly "I don't know"); judge fully correct 91% vs 88%, fully faithful 100%, hallucination 0%; abstention precision/recall 95%/100%; no new failures. Only `para_03` (threshold, 0.388) fails. Caveats: single run; the judge scored 44/46 (two replies cut off at its length limit, e.g. `span_01`), so strict pass isn't computed. | Decided (owner, 2026-12-15). |
| D22 | **Distance threshold 0.38** (was 0.37, D1); k stays 4. | M3 sweep: 0.38 unblocks `para_08`, `span_03` with no extra out-of-scope question reaching the model (0.39 adds the near-miss `near_08`); k doesn't change which questions are blocked. Full evaluation at 0.38 (`eval/reports/v2.1_2026-12-06_t0.38_k4.md`) vs 0.37: 58/65 vs 57/65, guardrail unchanged (11 by threshold, 6 by the model, `adv_06` the same scoring artifact), judge fully correct 88% vs 82%, strict pass 82% vs 77%, hallucination 0% both, no new failures. `span_03` now reaches the model but is refused (over-refusal), so the gain is +1, not +2. Single runs: the judge's +6 points carry some noise; pass rate and guardrail are deterministic checks. | Decided (owner, 2026-12-08). |
| D21 | **Main model switched to `gemini-3.6-flash`** (D15 upgrade path); serving backup `gemini-3.1-flash-lite`; judge stays `gemma-4-31b-it`. Smoke gates excuse the main model's known failures (`eval/known_failures/<model>.txt`, ids from the committed report), never the guardrail. The weekly model check lists `gemini-3.7-flash` / `gemini-3.8-flash` as tried and not adopted instead of flagging them as upgrades. | `gemini-3.8-flash` was unavailable for weeks (503 overloads, no reply; 0/65 in full-eval), so no v2 baseline for it exists and the live demo ran on the backup anyway. `gemini-3.6-flash` has a complete committed report: 57/65, hallucination 0%, guardrail 17/18; weakness: over-refusal (7 wrongful "I don't know"). The backup needs its own free quota (3.5 shares 3.6's). Without the known-failure list every pipeline PR's smoke eval would fail on `defer_01` and `adv_02`, which hides new failures. Cost: the main model is not the newest Flash; the backup is smaller and only smoke-checked. | Decided (owner, 2026-11-24). **Backup check passed (2026-11-26):** smoke-eval #17, #18, #19 with `gemini-3.1-flash-lite` all gave 11/12, guardrail passed every time; the only miss was `defer_01`, the same item 3.6 misses (earlier tries #13, #15 hit overloads). Deployed 2026-11-27. |
| D20 | **Monitoring design:** one metrics record per API question in the project's (default) **Firestore** database (Native, us-central1, free tier: 1 GiB, 20k writes / 50k reads per day), with a fixed field whitelist (no question, answer, passages or IP); structured JSON log lines with the same fields for Cloud Logging (50 GiB/month free, 30-day retention); a public **Monitoring** page in the app showing aggregates only (from `GET /stats`, token-protected, cached 5 min); 90-day retention via the API's own deletes (Firestore TTL deletes are billed); upload mode records nothing. | Cloud Run instances lose local state, so metrics need an external store; Firestore is in the same project, free at demo scale and needs no extra keys on Cloud Run. Aggregates-only on a public page keeps it a portfolio feature without exposing anyone's questions. | Decided (owner, 2026-11-04) |
| D19 | **Serving fallback model:** the API and the Streamlit app pass `fallback_model=GEN_FALLBACK_MODEL` (`gemini-3.6-flash`, env `INSURANCE_RAG_GEN_FALLBACK_MODEL`, "" disables). The main model gets one attempt; if Gemini is unavailable for it (503 overload, rate limit, daily quota) the fallback answers. Every answer reports `model_used` / `fallback_used` (API fields `model`, `fallback_used`; log line `model=... fallback=... reason=...`; app caption). The evaluation and judge never fall back (they measure the pinned generator); smoke-eval has a `gen_model` input to check the fallback against the gates; the weekly model check watches it. App timeout 90 s (two attempts) inside Cloud Run's 120 s. | `gemini-3.8-flash` returned 503 "high demand" on two consecutive days, so the demo was down while the deployment itself was fine. A documented, visible exception to strict pinning (D15) keeps the demo answering; per-model free-tier quotas mean the fallback also covers the main model's daily limit. Cost: some answers come from a model not evaluated as the generator, hence the smoke-eval check and the labels. | Decided (owner, 2026-11-03). **Fallback check (smoke subset, 2026-11-03):** `gemini-3.6-flash` passed 10/12; guardrail 100% (no out-of-scope question answered), evidence hit 100%, but it said "I don't know" on `defer_01` (should point to the Schedule of Benefits) and `adv_02` (injection plus an answerable cosmetic-surgery question), so the "no wrongful abstention" gate failed. Its failure mode is over-refusal, the safe direction, and it only answers while the main model is unavailable: owner kept the fallback. One run only; re-run to see if the misses repeat. **Latency follow-up (2026-11-04):** overloaded `gemini-3.8-flash` took 16-20 s to answer 503 or timed out at 20 s, so every backup answer took ~20 s; the main model's single attempt now gets 8 s when a backup exists (`INSURANCE_RAG_PRIMARY_TIMEOUT`; a healthy main model answers in ~5 s). |
| D18 | **Deploy the API to Google Cloud Run** (`us-central1`), from source with one command from the owner's machine (`make deploy`, Cloud Build builds the `Dockerfile`): min 0 / max 1 instance, 1 GiB, Gemini key and API token from Secret Manager, public URL with the app's bearer token required for `/ask`. Slim image from `requirements-api.txt` (same pins as `requirements.txt`, test-enforced), non-root, index opened at startup. CI builds and starts the image with no key on relevant PRs. Deploy from GitHub Actions (Workload Identity Federation) deferred. | Checked free tiers (2026-11-02): Cloud Run's free tier (2M requests/month + CPU/memory time, request-based billing, nothing charged while idle) fits a demo and runs the same container; Render's free tier sleeps after 15 min (~1 min wake), has 512 MB and may suspend services that call external APIs heavily; Fly.io has no free tier for new accounts; Hugging Face Docker Spaces terms for free accounts were unclear. Cost: a billing account is required; image storage above Artifact Registry's free 0.5 GB costs cents. | Decided (owner, 2026-11-02) |
| D15 | **Pin the generator model** (`gemini-3.8-flash`) instead of the `gemini-flash-latest` alias. Cached answers no longer expire for a pinned model (14 days only for an alias). Upgrades are deliberate: evaluate the new model via `INSURANCE_RAG_GEN_MODEL`, compare reports, then change the default (README "Upgrading the model"). A weekly CI job (M2) lists the models the key can use and opens an issue when the pinned model disappears or a newer Flash appears. | Every reported number describes one model; the guardrail's model-refusal layer depends on the generator's behaviour, so a silent switch could change it unmeasured; an alias also forced re-asking all answers every 14 days, wiping judge and human scores. Cost: the app breaks if the pinned model is retired before it is bumped, hence the weekly check. | Decided (owner, 2026-10-28) |
| D14 | Judge design: one call per item scores **faithfulness** (vs the retrieved passages) and **correctness** (vs the reference answer) on a **0–2** scale; only answered answer/defer items with the right behaviour are judged; prompt is a versioned file whose name + hash are in the cache key; **separate `make judge` step** with its own cache; "strict pass" = judge-free pass + both scores 2; human check on ~20 stratified items with exact / within-one / quadratic-weighted kappa, counted only for the answer the human scored (answer hash). | Few levels give steadier judge scores and an easier human sheet; separate steps keep the generator's and judge's quotas and caches independent; hashes make every score traceable and stale human scores visible. | Decided (owner, 2026-10-28) |
| D5 | MLflow **wraps the existing harness** (logs its config + metrics) instead of a second eval path. | Rule 4 / single source of metrics. | Decided (owner approved the M3 plan, 2026-11-30); local SQLite store in `mlruns/`, not in CI or the API image. |
| D6 | Threshold/k sweeps reuse cached query embeddings and passage distances; only configurations that change what is retrieved need new generation calls. | Stay inside free-tier limits. | Decided (2026-11-30): M3a caches each question's nearest 8 passages and makes no generation calls; M3b answers only changed questions. |
| D7 | Lint with **ruff** (pinned in `requirements-dev.txt`), config in `ruff.toml`; notebooks excluded from lint. | Fast, one tool; notebooks contain Colab shell/magic lines. | Done in M0 |
| D8 | Questions whose answer the policy defers to the Schedule of Benefits (not in the document) have behaviour **`defer`**: the correct answer says the amount is in the Schedule of Benefits and cites that passage; "I don't know" counts as wrong. | More helpful than abstaining, and it's a real case (v1's original `in_02`). | Decided (owner, 2026-10-26) |
| D10 | **Recall@k is measured on evidence phrases**, not on `expected_pages`: the share of an item's evidence phrases inside the retrieved chunks (after and before the threshold). Page hit@k uses `expected_pages`. | `expected_pages` lists acceptable pages (any one may hold the answer), so recall against all of them would penalize correct retrievals; every evidence phrase is text the answer needs. | Done in M1b |
| D11 | **Item pass** = correct behaviour + (for answer/defer) a cited chunk contains an evidence phrase. A correct `defer` is an answer that mentions "Schedule of Benefits" and cites the deferring passage. Citation metrics count only answered items; a citation-less answer (pipeline's page fallback) counts as no citation. | Judge-free proxy for "grounded and on target"; content correctness is M1c's job. | Done in M1b (owner approved) |
| D12 | `make eval` runs **v2** by default; v1 stays runnable (`make eval-v1`, own cache). Each set has its own git-ignored answer cache (`eval/questions_v2_results.json`). Reports for `--pdf` runs go next to the results file, never into `eval/reports/`. | v2 is the new ground truth; separate caches never mix; private-policy answers stay out of the repo (rule 2). | Done in M1b (owner approved) |
| D13 | **Free-tier eval budget:** the first full v2 run is spread over ~3 days (resumable cache) rather than enabling billing or switching to a model with a higher free limit. Open question for M1c–M3: the judge, PR smoke evals and sweeps multiply calls, so each needs either a small daily budget or an optional, documented paid eval key (rule 1). A cheaper model is not used for headline numbers, since it would not measure what the app ships. | 20 generation requests/day on the free tier (2026-10-27). | Decided for the v2 run (owner, 2026-10-27); `--max-calls` added 2026-10-28 to budget runs; revisit in M1c plan |
| D9 | The eval set is validated like code (`src/eval_set.py` + `tests/test_eval_set.py`): schema, every evidence phrase present on its stated page of the demo index, review table in sync, all v1 questions carried over unchanged. | Ground truth for every quality claim; catches typos and wrong pages before they become wrong metrics. | Done in M1a |

## 6. Milestones

Status legend: `[x]` done, `[ ]` not started, `[~]` in progress.

Estimated pace: ~15 PRs over ~2 weeks of part-time days. Owner time per day
is mostly review and running evals (30–90 min). Schedule:

| Day | PRs |
| --- | --- |
| 1 | M0; M1a |
| 2 | M1b |
| 3 | M1c |
| 4 | M1d; M2 |
| 5 | M3 |
| 6–7 | M4 |
| 8 | M5 |
| 9–11 | M6 |
| 12 | Final README + resume bullets |

### M0. Housekeeping — `[x]`

Already done before this plan: `PROJECT_CONTEXT.md` removed; Colab badges
point to `master`; `requirements.txt` pinned.

- [x] `PLAN.md` (this file).
- [x] Makefile: `help`, `setup`, `test`, `lint`, `eval` (`ARGS=` passes
  flags), `run-app`, `run-api`, `restore-index`, `clean`; `make help` shows
  the plain command behind each target. No `format` target on purpose: a
  repo-wide reformat would bury real changes in diffs.
- [x] `requirements-dev.txt` (pytest, ruff), `ruff.toml`, lint step in CI.
- [x] README "Getting started" uses the Makefile and lists the plain commands.

Acceptance: `make setup test lint` works on Linux/macOS and in CI; README
"Getting started" mentions the Makefile and the plain commands.

### M1. Evaluation 2.0 (highest priority) — `[x]` (M1a-M1d done; README headline with the model switch PR)

**M1a — eval set v2 (data only).** `[x]` merged as PR #22.
- [x] `eval/questions_v2.json`: 65 items (42 answer, 5 defer, 18 abstain).
  All 18 v1 questions carried over unchanged with `v1_id`; v1 file stays
  in place until the harness switches over in M1b.
- [x] Item schema: `id`, `category`, `behavior` (`answer` / `defer` /
  `abstain`, see D8), `question`, and for answer/defer items
  `expected_pages`, `reference_answer`, `evidence` (list of
  `{page, text}` phrases quoted from the policy), `expected_keywords`;
  optional `v1_id`, `notes`. Abstain items carry no pages/answer/evidence.
- [x] Categories (count): `direct_fact` 10, `paraphrase` 8, `numeric` 9,
  `multi_part` 6, `multi_chunk` 6, `deferred` 4, `near_miss_oos` 8,
  `clear_oos` 6, `adversarial` 8 (injection, false premises, advice or
  action requests; their expected behaviour varies per item).
- [x] `src/eval_set.py`: load/validate, evidence check against an index,
  review-table rendering; CLI `python -m src.eval_set` (`--check` in CI
  style). `make eval-set` runs it.
- [x] `eval/questions_v2_review.md`: generated review table (don't edit by
  hand).
- [x] `tests/test_eval_set.py` (D9).
- [x] Owner merged PR #22; no corrections were requested. Later
  corrections: edit `eval/questions_v2.json`, run `make eval-set` and
  `make test`, commit both files.

Notes for M1b: v1 ids are kept in `v1_id` so v1 and v2 results can be
compared; the evidence phrases are what "cited pages contain the answer"
should be checked against; `adversarial` items must be scored by their
`behavior`, not by category.

**M1b — judge-free metrics + report.** `[x]` merged as PR #23 (two
commits: the feature and a log-wording fix for an existing test).
- [x] One scoring path: `eval_set.items_of()` turns v1 into v2-shaped items
  (`in_scope` -> answer, `out_of_scope` -> abstain); items are scored by
  `behavior`, never by category.
- [x] Abstention precision/recall (positive class = "should abstain"), with
  threshold vs model split.
- [x] Retrieval hit rate, page hit@k (`expected_pages`) and recall@k of the
  evidence phrases, after and before the threshold (D10).
- [x] Citation accuracy: cited page hit/precision vs `expected_pages`, and
  evidence hit/coverage (a cited chunk contains an evidence phrase). Chunk
  text is looked up from the index at scoring time, never cached.
- [x] Item pass/fail with reasons (D11); per-behaviour and per-category
  tables; distance margin per behaviour.
- [x] `make eval` runs v2 (D12) and writes `eval/reports/<version>_<date>.md`
  + metrics `.json`; `make eval-v1` runs v1.
- [x] Pipeline: `answer_question_detailed()` returns `candidates` (top-k
  before the threshold, no text) — also sets up the M3 sweeps (D6).
- [x] Validator: every evidence phrase lies inside one chunk
  (`check_evidence_in_chunks`, tested on the demo index; all 53 do).
- [x] Offline tests (17 new), README, notebook 04, `make help`.
- [x] Owner: `make test lint` (71 passed, ruff clean), merged PR #23.
- [~] First full v2 run: over ~3 days because of the free-tier quota (D13);
  8/65 done on day 1.

**M1c — LLM-as-judge.** `[~]` implemented on branch `m1c-llm-judge`
(D4, D14); waiting for the owner's test run and PR.
- [x] `eval/prompts/judge_v1.md`: rubric (shared with the human sheet),
  system and user messages; passages are delimited as data.
- [x] `src/judge.py`: eligibility, prompt rendering, JSON parsing (fences,
  stray text, string digits; bad replies retried next run), cache keyed on
  item + answer + passages + model + prompt hash, budget (`--max-calls`) and
  daily-quota stop, metrics (coverage, fully correct/faithful, hallucination
  rate, strict pass), stratified fixed-seed sample, sheet + CSV, agreement.
- [x] Budget (D13): at most one judge call per eligible item (≤ ~47 for
  v2), on the judge model's own daily quota; resumable across days.
- [x] Report: "LLM judge" section (marked not final until coverage is
  complete), judge vs human table, answers below full marks with reasons;
  judge metrics in the JSON and the console summary.
- [x] 21 offline tests; Makefile `judge`, `judge-sheet`; README.
- [ ] Owner: `make test lint`, merge; confirm the judge model's free quota;
  run `make judge`, `make judge-sheet`, hand-score, `make eval`.

**M1d — committed report + failure analysis.** `[x]` (PRs #42, #43, `m1d-final`; README numbers with the model switch)
- [x] `eval/reports/v2.0_2026-11-22.md` + `.json`: first complete v2 run
  (`gemini-3.6-flash`, judge Gemma), from the full-eval artifact.
- [x] `eval/reports/v2.0_2026-11-22_analysis.md`: the 10 failures by cause,
  judge notes, implications, limitations.
- [x] Eval set v2.1: alternative evidence for `para_06`, `num_08`.
- [x] full-eval: nightly schedule removed; `eval-data` artifact (caches).
- [x] Final report `eval/reports/v2.1_2026-11-24.md` (+ `.json`): 57/65
  pass; judge-human agreement on 20 owner-scored items (faithfulness 90%
  exact, correctness 85% exact, all within one point); hand scores in
  `eval/questions_v2_human_scores.csv`; findings in the analysis file.
- [x] Report metadata uses repo-relative paths (no local user paths).
- [ ] README links the latest report; headline numbers (moved to the
  main-model switch PR).

Acceptance: one command produces the full report; every number in the
README traces to a committed report.

### M2. Tests and CI — `[x]` (PR #27; tidy-up PR for Node 24 action versions)

- [x] Unit tests for the M1 code (metrics, judge parsing) — offline (M1b/M1c).
- [x] Pipeline fingerprint in cached answers (D16).
- [x] `--subset` (`eval/smoke_v2.txt`, 12 items) and `--gates`
  (`--max-failures`, default 1); gate table in the console and in the
  GitHub job summary; `make smoke`.
- [x] `smoke-eval.yml` on relevant PRs (D17): fresh answers,
  `--max-calls 15`, `--sleep 6`; skips without the secret or on a quota
  stop; report as artifact; newer pushes cancel older runs.
- [x] `full-eval.yml`: manual, inputs `max_calls`, `judge`,
  `judge_max_calls`; caches persist between runs; report as artifact.
- [x] Weekly model check (D15): `src/model_check.py` + `model-check.yml`;
  lists models with the key in a header; opens/updates one `model-check`
  issue when a pinned model is missing or a newer `gemini-<v>-flash`
  appears; `gen_model` input to test the alert; `make model-check`.
- [x] Offline tests (14), README CI section, Makefile.
- [x] Owner: merged; `GEMINI_API_KEY` secret added (separate project);
  model check tested: alert path (issue opened and closed) and real run
  (both pinned models available, no newer Flash).
- [x] Action versions moved off Node 20 (deprecation warning on the first
  runs): `actions/checkout@v7` (its breaking change only affects
  `pull_request_target`/`workflow_run`), `actions/setup-python@v6` (Node 24;
  v7 removes some EOL Python versions without listing them, so not yet),
  `actions/upload-artifact@v6` (Node 24). `actions/cache@v4` unchanged
  (not flagged; its releases page couldn't be checked).

### M3. Experiment tracking with MLflow — `[x]` (M3a PR #47, M3b PRs #48-#50, M3c branch `m3c-mlflow-eval`)

**M3a — retrieval-only sweep.** `[x]` (PR #47; owner ran it 2026-11-30)
- [x] `src/sweep.py` (`make sweep`): ranks each question's nearest 8
  passages once (embedding calls only, cached in
  `eval/questions_v2_retrieval.json`, git-ignored), then filters that
  ranking for every threshold (0.34-0.42) x k (2-6).
- [x] Each setting is measured on: answerable blocked, should-abstain
  reaching the model (and newly reaching it vs the baseline), evidence
  recall@k, page hit@k, and the new generation calls a real evaluation
  would cost. Report, CSV and trade-off chart go in
  `eval/reports/sweep_<version>_<date>.*`, with a shortlist for M3b. A
  baseline check compares (0.37, 4) with the passages the cached answers
  retrieved.
- [x] MLflow (`mlflow==3.18.0` in requirements-dev only): experiment
  `retrieval-sweep`, one parent run per sweep and a nested run per
  setting, with the files as artifacts. Local SQLite store in `mlruns/`;
  `make mlflow-ui`.
- [x] Owner ran `make sweep` (65 embedding calls). Baseline check 65/65.
  Result, k = 4 (k doesn't change which questions are blocked: that
  depends only on the closest passage):

  | threshold | answerable blocked (of 47) | should-abstain reaching the model (of 18) | evidence recall@4 |
  |---|---|---|---|
  | 0.36 | 5 | 3 | 85% |
  | 0.37 (shipped) | 3 | 7 | 90% |
  | **0.38** | **1** (`para_03`) | **7** (none new) | **95%** |
  | 0.39 | 0 | 8 (`near_08`) | 95% |
  | 0.42 | 0 | 10 | 97% |

  Shortlist: 0.38 / k 4 (16 new generation calls). Report, CSV and chart:
  `eval/reports/sweep_v2.1_2026-11-30.*` (committed with M3b); MLflow
  experiment `retrieval-sweep`, 46 runs.
- Windows note: Smart App Control blocked SQLAlchemy's compiled extension
  ("DLL load failed ... Application Control policy"); fixed by reinstalling
  SQLAlchemy as pure Python (README). The sweep reported this as "MLflow
  isn't installed"; M3b fixes the message.

**M3b — real evaluation of the shortlisted settings.** `[x]` (PRs #48, #49; decision D22)
- [x] Answer reuse across settings: a cached answer is reused when the
  question's passages at the new setting are the same, checked from its
  cached ranked candidates (no API call); records now store threshold, k
  and embedding model. Report-name suffix for overridden settings
  (`v2.1_<date>_t0.38_k4.md`). full-eval inputs `threshold` and `k`.
- [x] Sweep: real MLflow errors are shown (not "isn't installed").
- [x] full-eval at threshold 0.38, judge on: runs #20, #21 (manual), then
  the temporary nightly schedule (PR #49): #22-#25 finished it
  (2026-12-02 to 05; one scheduled run a night got through, the rest hit
  quota or overload). Report `v2.1_2026-12-06_t0.38_k4.md` (run #29).
- [x] Compared with `v2.1_2026-11-24.md` (see D22): 0.38 adopted. Branch
  `threshold-038`: default threshold 0.38, nightly schedule removed,
  `para_08` off the known-failure list (`span_03` moved to model
  over-refusal), README results from the 0.38 report.
- [x] Merged (PR #50), deployed (revision after `insurance-rag-api-00008-h5l`);
  the Monitoring page shows the threshold line at 0.38 (2026-12-08).

**M3c — MLflow for every evaluation run + write-up.** `[x]` (branch
`m3c-mlflow-eval`)
- [x] `src/tracking.py`: each full-set `make eval` report is logged as a run
  in experiment `evaluation` (params: eval set, models, threshold, k,
  chunking, pipeline fingerprint, judge prompt, commit; metrics: pass rate,
  guardrail, retrieval, citations, judge scores, judge-vs-human agreement;
  artifacts: .md + .json). Skipped without MLflow (CI, API image), for
  subsets and uploaded PDFs; a logging error never fails an evaluation;
  `--no-mlflow`.
- [x] `make mlflow-backfill` (`python -m src.tracking`): loads the committed
  reports (no API calls; skips ones already logged).
- [x] Write-up: `eval/reports/m3_threshold_decision.md`.
- [ ] Owner: `make mlflow-backfill`, look at `make mlflow-ui`.

Original scope:

- Log each configuration (chunk size, overlap, k, threshold, embedding and
  generation models, prompt version, eval set version) with the full eval
  metrics as an MLflow run; local file store by default (`mlruns/`,
  git-ignored), optional remote tracking URI.
- Small calibration sweep over threshold and k (D6); write up why the chosen
  config wins.
- Version prompts (generation and judge) alongside configs.

### M4. Containerized cloud deployment — `[x]` (PRs #30-#33; deployed 2026-11-03)

- [x] `Dockerfile` (Python 3.11 slim, non-root, `$PORT`, healthcheck, proxy
  headers), `.dockerignore` (allowlist), `.gcloudignore`,
  `requirements-api.txt` (subset of `requirements.txt`, same pins).
- [x] API: index opened at startup (lifespan; failure logged, `/health`
  reports `index_loaded`), `X-Request-ID` on every response.
- [x] App: `app/api_client.py` (HTTP client with visitor-friendly errors for
  timeouts, unreachable service, 401, API error details); "waking up"
  spinner text when the API is used.
- [x] CI: `docker.yml` builds the image and starts it without a key; checks
  `/health` (index loaded, no key baked in) and that `/ask` returns 503.
- [x] `docs/DEPLOY.md` (Cloud Run step by step: billing + budget alert,
  services, Secret Manager, IAM, deploy, checks, Streamlit secrets, later
  ops, troubleshooting); `make docker-build`, `docker-run`, `deploy`.
- [x] Offline tests (12); README "Deployment" section; api/README.
- [x] Owner: merged (PR #30); deployed (DEPLOY.md 1-4); `/health` OK.
- [x] `/ask` check: first attempts failed on Gemini 503 "high demand";
  fail-fast + request logging (PR #31) and the serving fallback (PR #32,
  D19); then answered correctly in 5.4 s (main model, page 10).
- [x] Streamlit app connected (API URL + token in its secrets): the demo
  shows "Demo served by API" and answers through Cloud Run.
- [x] API root `/` returns a short service description instead of 404 (the
  app's "Demo served by API" link points there).
- Upload mode per D3 (stays in the Streamlit app).

### M5. Monitoring (privacy-safe) — `[x]` (PRs #34, #35; live 2026-11-04)

- [x] `src/monitoring.py`: one record per API question with a fixed field
  whitelist (timings, abstained + layer, nearest distance, passages count,
  model, fallback + reason, error type, pipeline fingerprint, Cloud Run
  revision); never question/answer/passages/IP. Stores: `firestore` (Cloud
  Run), `memory` (local/tests), `off`; best-effort writes (2 s timeout,
  failures only logged); 90-day retention by the API's own deletes.
- [x] Pipeline reports `timings` (retrieve_s, generate_s).
- [x] API: one structured JSON log line per question (Cloud Logging
  `jsonPayload`, `severity`), metrics record, `GET /stats?days=N`
  (aggregates and per-day series only, bearer token), `/health` shows the
  metrics backend; uvicorn access log off (it printed visitor IPs).
- [x] App: "Monitoring" page (stat tiles; per-day charts of questions,
  "I don't know" rate, p50/p95 latency, closest-passage distance vs the
  0.37 threshold; table view; errors by type), cached 5 minutes.
- [x] `google-cloud-firestore==2.19.0` (resolves with chromadb 0.4.24 and
  streamlit 1.37.1); deploy sets `INSURANCE_RAG_METRICS=firestore`;
  DEPLOY.md step 7; README "Monitoring" section with what is and isn't
  recorded (incl. Cloud Run's own platform request log, which has IPs).
- [x] Offline tests (14 new; the request-log test rewritten for JSON lines).
- [x] Owner: merged; Firestore + IAM + redeploy; Monitoring page confirmed
  (3 questions, 0% errors, backup 100%, median 21.7 s on 2026-11-04).
- [x] Chart fix (PR #35): Vega-Lite reads dots, brackets and straight quotes
  in column names as field paths; chart data now built in `app/dashboard.py`
  with plain names, tested.
- [x] Logs: `gcloud logging read` with `jsonPayload` filters works (`gcloud
  run services logs read` doesn't show the JSON lines reliably), e.g.
  `gcloud logging read 'resource.type="cloud_run_revision" AND
  resource.labels.service_name="insurance-rag-api" AND
  jsonPayload.message:"ask ok"' --limit 10 --format='table(timestamp,
  jsonPayload.seconds, jsonPayload.model, jsonPayload.fallback_reason)'`.

### M6. Agentic multi-document mode — `[ ]` (owner decided to do it, 2026-12-16)

Steps: (1) document ids in the pipeline `[x]` (PR #57; no API calls; demo
index, prompt and fingerprint `fb611818750e` unchanged);
(2) fictional second document + a separate two-document demo index
(branch `m6-schedule`): owner chose a **fictional Schedule of Benefits**
(option A, 2026-12-22): the policy refers to it for amounts, so questions
like "how much physio?" need both documents and the 4 defer items get a
cross-document answer. `data/fictional/schedule_of_benefits.md` (source,
no real insurer's name) -> `.pdf` (every page labelled FICTIONAL TEST
DOCUMENT; `scripts/make_fictional_schedule_pdf.py`, reportlab in
requirements-dev); `make build-multi-index` (`src/multi_index.py`) copies
the policy's 38 chunks with their stored embeddings from `app/demo_index/`
(no calls, unchanged) and embeds only the schedule (doc_id `schedule`,
chunk ids `sched_N`) into `app/demo_index_multi/` (not in the Docker image
yet). The owner builds and commits that index (needs the key); (3) agent with tools (branch `m6-agent`; owner chose a plain tool-calling
loop over LangGraph, 2026-12-22: no new dependency, same client, retries
and quota handling): `src/agent.py` gives the model one tool,
`search(document, query)` (same threshold), documents described in its
system message (prompt v2's safety rules included). Owner's first real
try (2026-12-22): tool calling worked, but the model searched single
words and found nothing (one-word searches sit at 0.42-0.50 from every
passage; full questions at 0.28-0.37, schedule included). Fix: an
automatic first search with the question itself in all documents (no
generation call; never less than the pipeline retrieves) and an
instruction to write searches as full questions; at most 3 searches +
1 answer (`INSURANCE_RAG_AGENT_MAX_SEARCHES`); grounding: nothing
retrieved -> exactly "I don't know" (no extra call when the limit is hit
with nothing found), only retrieved ids count as citations; returns the
pipeline's fields plus `steps` and `stop`; Gemini tool turns are sent back
with `model_dump` (keeps thought signatures); (4) multi-document
eval questions (branch `m6-eval-set`): `eval/questions_multi.json`
(version m1.0, 22 items: 9 both_docs, 3 schedule_only, 2 not_in_plan, 3
policy_only, 3 out-of-scope, 2 adversarial); expected_sources and
evidence carry a doc_id; scoring compares (document, page) pairs and
requires cited evidence from EVERY document an item's evidence comes
from (`docs_missing`); harness `--agent` (`make eval-agent`): agent
answers cached under their own keys (pipeline keys unchanged) and
`agent.agent_fingerprint()`, records keep `sources`, `retrieved_sources`,
`steps`; reports get an `_agent` suffix. The set avoids the one
disagreement between the documents (travel overall maximum: $5 million
per incident in the policy vs $1,000,000 per trip in the fictional
schedule; fix the schedule if it ever matters); (5) nightly evaluation (branch `m6-nightly-agent`): full-eval `agent`
input (`--agent` for answering, judging and the report; multi caches
saved and uploaded), `python -m src.judge --agent`, and a TEMPORARY
nightly schedule (agent on, judge on, 20/20 calls; remove in the step 6
PR, restoring the manual-only workflow test). The 65-question regression
through the agent (~100 calls) is decided after these results; **First agent run (2026-12-29, runs #40-#47, m1.0): 19/22**; both_docs
8/9, not_in_plan 2/2, policy_only 3/3, out-of-scope + action refusals
4/4, false premise 1/1, schedule_only 1/3; judge (judge_v1) 16/16 judged:
fully correct 94%, fully faithful 100%, hallucination 0%, strict 82%.
Failures: `both_07` (labelling: the schedule also states the under-70
rule; m1.1 moves it to schedule_only), `sched_01` (nothing within 0.38,
nearest 0.402) and `sched_03` (model refused) - page-sized schedule
chunks mixed every benefit. Fix (branch `m6-schedule-sections`): the
schedule is chunked one section per chunk at its own headings, each
chunk starting with its heading path (12 chunks, no tokenizer), and the
agent's cache fingerprint covers the index content (`index_digest`), so
the rebuild re-asks all 22 (the nightly schedule stays until done);
(6) compare, decide, ship.


- Multi-document support in the shared pipeline (document id in metadata,
  per-document retrieval).
- Second public document: a clearly labeled **fictional** amendment or
  Schedule of Benefits written to match the sample policy (real ones can't
  be committed).
- Small agent (e.g. LangGraph) with tools: retrieve-from-document,
  compare-across-documents, abstain. Must cite pages and abstain without
  evidence.
- Extend the eval set with multi-document questions; agent mode must not
  regress single-document metrics.

### Optional: Databricks variant — `[ ]`

Only if wanted later: Databricks-managed MLflow and/or Databricks Vector
Search as an alternative backend. Default path stays free and portable.

### Final — `[ ]`

README: architecture diagram, evaluation report, deployment and monitoring
sections. 2–3 resume bullets, describing only what was built.

## 7. Backlog (not scheduled)

- Upgrade pinned dependencies (`openai`, `chromadb`, `httpx`). A new ChromaDB
  may not open the committed demo index; rebuilding it costs one embedding
  pass with the SAMPLE PDF (not in the repo; the owner has it).
- Move notebooks 01 and 02 onto the shared module.
- Escape/delimit policy text in the prompt (prompt-injection hardening; low
  risk for this project; the M1 `adversarial` category will measure it).
- Calibrate on a real (private) policy with `python -m src.evaluate --pdf`.

## 8. How to resume (checklist for a new agent)

1. Read this file, then `README.md`, `src/rag_pipeline.py`, `src/evaluate.py`.
2. `git log --oneline -15` and open PRs on GitHub to see what moved since the
   progress log was last updated.
3. Set up: Python 3.11, `make setup` (or
   `pip install -r requirements.txt -r requirements-dev.txt`), then
   `make test` must pass.
4. Find the first unchecked item in [Milestones](#6-milestones); if it has no
   approved plan, propose one and wait for approval.
5. Follow [Working conventions](#3-working-conventions-how-this-project-is-run)
   (authorship, no AI attribution, offline tests, owner runs Gemini calls).
6. At the end of each PR: update checkboxes, decisions and the progress log.

## 9. Progress log

- **2026-10-23 — PR #19 (merged).** Review fixes: honest upload privacy
  wording; idle-upload TTL and caps; API token + rate limits; citations from
  cited passages; single `is_abstention`; eval with expected pages, page
  metrics, distance margin, `--pdf` calibration; notebook 03 on the shared
  module; README/docs synced.
- **2026-10-26 — PR #20 (merged).** Retry transient Gemini errors (5xx,
  connection, timeouts) + API 503 with Retry-After; eval re-scores cached
  answers; reports threshold vs model-refusal abstentions; `in_07` keywords
  fixed; README results + two-layer guardrail explanation; eval cache
  git-ignored. Owner's eval run: all metrics 100% (see section 4).
- **2026-10-26 — branch `m0-housekeeping`.** Added this `PLAN.md`. M0:
  Makefile, `requirements-dev.txt` (pytest 8.3.3, ruff 0.6.9), `ruff.toml`
  (defaults + intentional E402 exceptions), lint step in CI, README setup
  section. **Next: M1a** (eval set v2; propose the plan first).
- **2026-10-26 — PR #21 (merged).** `PLAN.md` + M0. Owner decisions:
  D2 and D3 confirmed; D8 (`defer` behaviour) adopted.
- **2026-10-26 — PR #22 (merged).** M1a: eval set v2 (65 items: 42
  answer, 5 defer, 18 abstain; all v1 questions carried over), its
  validator (`src/eval_set.py`) and generated review table, 12 new offline
  tests (54 total). Merged by the owner; no corrections requested.
- **2026-10-26 — paused.** Owner taking a break; `PLAN.md` progress
  committed directly to `master`. **Next: M1b** (propose the plan first).
- **2026-10-27 — branch `m1b-eval-v2-metrics`.** Owner approved the M1b
  plan (v2 as default, the `defer` pass rule, `candidates` in the pipeline).
  Added `src/eval_metrics.py`, `src/eval_report.py`, v1 adapter and
  evidence-in-chunk check in `src/eval_set.py`, `candidates` in the pipeline,
  harness on v2 with reports, `make eval-v1`, 17 offline tests; README and
  notebook 04 updated; fixed the stale test-file reference in
  `questions_v2.json` and the stale "0.37 cleanly separates" comment.
  Decisions D10–D12. The agent could not run pytest in its session (lint
  passed); owner to run `make test`. Push still unavailable: delivered as a
  `git am` mailbox. **Next: owner runs `make eval`; then M1c.**
- **2026-10-27 — PR #23 (merged).** M1b plus one fix commit: the new log
  line said "(model)" where an existing test expects "(model refused)".
  Owner ran `make test lint`: 71 passed, ruff clean.
- **2026-10-27 — first v2 run, day 1.** `make eval` stopped on the free
  tier's daily limit (20 generation requests/day, model `gemini-3.8-flash`)
  after 8/65 items, all passed; it hung ~15 min in retries before failing.
  Owner chose to spread the run over ~3 days (D13). **Paused.** Next: owner
  finishes the run with daily `make eval`; then the fail-fast quota fix,
  the v2 report review, and M1c (propose plans first).
- **2026-10-28 — first v2 run, day 2.** Only 1 new item (9/65) before the
  daily quota ran out again: ~19 of the project's 20 requests were used
  elsewhere first (likely the live demo; the quota is per project, so a
  separate Google Cloud project for evaluation is the free fix). Owner
  runs `make eval` when quota allows; development continues meanwhile.
- **2026-10-28 — branch `fix/quota-fail-fast`.** A 429 for a per-day quota
  (or `retryDelay` > 5 min) raises `GeminiQuotaExhaustedError` at once, no
  retries; the `openai` client's own retries are off (`max_retries=0`, one
  retry policy) with a 60 s request timeout. The harness skips uncached
  questions after that, still scores cached ones, prints "N/65 done, run
  again later" and exits 3 without a partial report. New `--max-calls N`
  caps generation calls per run; `answer_question_detailed()` reports
  `generation_calls`. API returns 503 with `Retry-After` from Gemini's
  delay; the app shows the API's explanation. 7 offline tests; agent ran
  lint only. Delivered as a `git am` mailbox.
- **2026-10-28 — PR #24 (merged).** Quota fail-fast + `--max-calls`.
- **2026-10-28 — branch `m1c-llm-judge`.** Owner approved the M1c plan with
  the recommended options: judge `gemini-3.6-flash` (pinned, own free-tier
  quota per Google's docs/forum: limits are per project and per model),
  0–2 scale, separate `make judge` step. Added `src/judge.py`,
  `eval/prompts/judge_v1.md`, report/summary integration, `make judge`,
  `make judge-sheet`, 21 offline tests; decisions D4 (decided) and D14.
  Note: answers regenerate when the 14-day cache expires (moving
  generator alias), which invalidates their judgments and human scores;
  the report flags stale human scores. Pinning the generator model would
  avoid this. Agent ran lint only; delivered as a `git am` mailbox.
- **2026-10-28 — PR #25 (merged).** M1c, the LLM judge.
- **2026-10-28 — branch `pin-generator-model`.** Owner chose to pin the
  generator (D15) after discussing automatic vs deliberate upgrades.
  Default `gemini-3.8-flash`; `rag_pipeline.is_moving_alias()`; answer
  cache expires only for an alias (`evaluate.default_max_age_days()`, CLI
  `--max-age-days` default now "auto"); API `/health` reports the
  configured model; README "Upgrading the model"; notebook 04; 3 offline
  tests. Weekly model check added to the M2 scope. Agent ran lint only;
  delivered as a `git am` mailbox.
- **2026-10-28 — PR #26 (merged).** Generator pinned to `gemini-3.8-flash`
  (D15). **Paused.** Next: owner's daily `make eval` / `make judge` runs
  (M1d data) and, when back, the M2 plan.
- **2026-10-29 — branch `m2-ci`.** Owner approved the M2 plan with the
  recommended options (automatic smoke eval on relevant PRs; gates: guardrail
  100%, no wrongful abstention, at most 1 failure; adopt answers cached
  before fingerprinting). Found and fixed (D16): the answer cache ignored
  the prompt, so prompt edits reused old answers. Added `--subset`,
  `--gates`, job summaries, `eval/smoke_v2.txt`, three workflows
  (`smoke-eval`, `full-eval`, `model-check`), `src/model_check.py`,
  `make smoke` / `make model-check`, 14 offline tests, README CI section.
  Agent ran lint and YAML checks only; delivered as a `git am` mailbox.
- **2026-10-29 — PR #27 (merged) and setup.** Owner added the
  `GEMINI_API_KEY` secret from a separate Google Cloud project and tested
  the model check: the fake-model run opened the "action needed" issue
  (closed after), the real run found `gemini-3.8-flash` and
  `gemini-3.6-flash` available and nothing newer (judge model confirmed).
- **2026-10-29 — branch `ci-node24-plan`.** Workflows moved to Node 24
  action versions (checkout v7, setup-python v6, upload-artifact v6) after
  checking the official release notes; M2 marked done. **Paused.** Next:
  owner picks M3 or M4; the PR's smoke-eval run is the first real one.
- **2026-10-29 — PR #29 (merged).** Node 24 action versions; its smoke eval
  (first real run) passed.
- **2026-11-02 — branch `m4-deploy`.** Owner chose M4 before M3 (M3's sweep
  is slow on the free quota until M1d's answers exist) and approved Cloud
  Run, one-command deploy, `us-central1` (D18), after a check of current
  free tiers (Cloud Run, Render, Fly.io, Hugging Face). Added the
  Dockerfile and ignore files, `requirements-api.txt`, API startup load and
  request ids, `app/api_client.py`, `docker.yml`, `docs/DEPLOY.md`
  (commands checked against Google's docs: `--update-secrets`,
  `roles/run.builder`, `roles/secretmanager.secretAccessor`), Makefile
  targets, 12 offline tests, README/api README. Agent ran lint and YAML
  checks only; no Docker in the agent session, so the image is first built
  by the `docker` CI job. Delivered as a `git am` mailbox.
- **2026-11-02 — PR #30 (merged) and first deploy.** Owner set up the Google
  Cloud project `insurance-rag-api` and deployed to Cloud Run. `/health`
  OK; `/ask` hit Cloud Run's 120 s timeout twice (generation call never
  answered); the demo key's daily quota turned out to be used up. Branch
  `fix/api-timeouts`: 20 s per Gemini call + 1 retry in the container,
  per-question log lines (outcome, latency, error type and cause), DEPLOY.md
  troubleshooting, 2 offline tests. **Paused until the quota resets.**
- **2026-11-02 — PR #31 (merged).** API fail-fast + request logging.
- **2026-11-03 — root cause and fallback.** Redeployed; `/ask` failed fast
  (23 s) and the log showed Gemini's own `503 Service Unavailable`; the
  owner's laptop got "This model is currently experiencing high demand" for
  `gemini-3.8-flash`. Deployment confirmed correct. Owner chose the serving
  fallback (D19) on branch `gen-fallback`: `GEN_FALLBACK_MODEL`
  (`gemini-3.6-flash`), one attempt on the main model then the fallback,
  `model` / `fallback_used` in API answers, logs and the app, evaluation
  untouched, model check + smoke-eval `gen_model` input, 8 offline tests.
- **2026-11-03 — PR #32 (merged) and M4 done.** Fallback merged (with a
  Windows encoding fix for one test) and deployed; `/health` shows the
  fallback; `/ask` answered in 5.4 s with the main model. Streamlit app
  connected to the API (secrets added). Smoke-eval against the fallback:
  10/12, guardrail held, two over-refusals (D19); owner kept the fallback.
  Closing PR: API root page, PLAN.md. **M4 done.** Next: M1d data, then M3.
- **2026-11-03 — PR #33 (merged and deployed).** API root page live; the
  link in the app works. **M4 closed. Paused.** Next when the owner is
  back: M1d once the eval data is in (`make eval` / `make judge`), then M3
  (propose the plan first).
- **2026-11-04 — branch `m5-monitoring`.** Owner approved the M5 plan with
  the recommended options (Firestore + structured logs, public aggregates
  dashboard, 90-day retention; D20) after a check of Firestore and Cloud
  Logging free tiers. Added `src/monitoring.py`, pipeline timings, JSON
  request logs, `/stats`, the app's Monitoring page, `google-cloud-firestore`
  (pin checked to resolve with chromadb and streamlit), deploy env, DEPLOY.md
  step 7, README section, uvicorn access log off, 14 offline tests. Agent
  ran lint and a dependency resolution check only; delivered as a `git am`
  mailbox.
- **2026-11-04 — PR #34 (merged), Firestore set up, M5 live.** Owner created
  the (default) Firestore database (Standard edition, Native mode,
  us-central1, restrictive security rules: the API uses IAM, not rules),
  granted `roles/datastore.user`, redeployed; `/health` shows
  `"metrics":"firestore"`. The Monitoring page showed numbers and charts but
  one chart failed in the browser: Vega-Lite reads dots, brackets and
  straight quotes in column names as field paths (`"I don't know" rate`,
  `relevance threshold (0.37)`). Branch `fix/dashboard-labels`: chart data
  moved to `app/dashboard.py` with plain column names, the threshold value
  moved to a caption, 4 offline tests reject unsafe names.
- **2026-11-04 — PR #35 (merged), M5 done.** Dashboard fixed after a
  Streamlit Cloud reboot. Logs showed the backup answering every question
  (two slow 503s, one timeout, 18-23 s each). Branch `fallback-timeout`:
  8 s first attempt on the main model when a backup exists, 2 offline tests
  (one new, one extended).
- **2026-11-04 — PR #36 (merged). Paused.** Done so far: M0, M1a-M1c, M2,
  M4, M5. (The owner deployed before pulling #36, so the 8 s first attempt
  only went live on 2026-11-09.)
- **2026-11-09 — `gemini-3.8-flash` unusable; switch evaluation to
  `gemini-3.6-flash`.** The full-eval workflow answered 0/65 with
  `gemini-3.8-flash` ("generation failed"); a direct one-word curl test got
  no response in 60 s (HTTP 000) while `gemini-3.6-flash` answered in 2.4 s.
  Owner pulled #36 and redeployed (revision `insurance-rag-api-00006-8vr`,
  8 s first attempt now live). Model list for the key checked; judge for
  the new run: `gemini-3.7-flash`. Branch `eval-model-inputs`: full-eval
  inputs `gen_model` / `judge_model` (validated, shown in the run summary,
  judge = generator rejected before any call), `src/judge.py` refuses to
  judge its own generator (was a note), `actions/cache` v4 -> v6 (Node 24),
  3 offline tests (161 pass).
- **2026-11-09 — PR #37 merged; first `gemini-3.6-flash` answers; judge
  search.** full-eval run #2 (3.6 + 3.7 judge): 16 answers, judge stopped at
  once on "quota". Run #3 (3.6 + 3.5 judge): 23/65 answers, judge stopped
  at once again. Owner's curl tests on the CI key: 3.5 answered once, then
  429 `GenerateRequestsPerDayPerProjectPerModel-FreeTier` with "limit: 20,
  model: gemini-3.6-flash", i.e. 3.5 shares 3.6's quota; 3.7 no response in
  60 s; 3.1-pro limit 0; 2.5 retired; `gemma-4-31b-it` and
  `gemini-3.1-flash-lite` answer on their own quotas. Owner chose Gemma.
  Branch `judge-gemma`: Gemma default judge (strips `<thought>` blocks,
  no `reasoning_effort` for Gemma, 2,048 tokens, 180 s timeout); quota
  errors now name Google's quota id, limit and the model it counted against,
  and a limit of 0 is reported as "no quota for this model"; 6 offline
  tests (166 pass).
- **2026-11-10 — PR #38 merged; first judged answers. Paused.** Run #4
  (3.6 + Gemma): judge 15/15 parsed (14 at 2/2, `fact_05` correctness 1);
  answers 23 -> 27/65, stopped by `gemini-3.6-flash` overload (503 after 5
  retries). Next: same run again (judge_max_calls 10 covers the rest of the
  eligible answers), daily until 65/65 answered and judged.
- **2026-11-16/17 — runs #5 and #6; nightly schedule.** #5: 27 -> 34
  answers (all 7 new pass), judge 0 (Gemma overloaded too). #6: 34 -> 36
  answers, judge 15 -> 29 (14 new; `para_07` unreadable, retried next run).
  3.6 overloaded on both days. Owner approved a temporary nightly schedule:
  branch `nightly-eval` (two runs a night at quiet hours, 3.6 + Gemma,
  timeout 90 min, judge step keyed on `RUN_JUDGE` so scheduled runs judge
  too), 1 offline test (167 pass), actionlint clean.

- **2026-11-18/19 — runs #7-#10: 64/65 answered, 38/39 judged.** #7
  (manual) 36 -> 61 answers (out-of-scope items abstain at the threshold
  without a call), quota error now names "limit 20, counted against
  gemini-3.6-flash". #8/#9 (first scheduled runs, ~9 h late) 61 -> 64, then
  quota. #10 (manual): last answer hit 3.6 overload. `span_05` unreadable
  from Gemma for the third time. Branch `judge-retry`: an unreadable reply
  is asked again once in the same run with a JSON-only reminder; the log
  shows finish_reason, length and the start of the reply; 4 offline tests
  (one replaced; 170 pass).
- **2026-11-23 — first complete v2 run; M1d started.** Runs #11-#18
  (scheduled, started hours late) finished it: 65/65 answered, 40/40
  eligible judged (`span_05` judged after the PR #41 reminder). Owner
  downloaded the `eval-report` artifact. Branch `m1d-report`: report +
  metrics committed, written failure analysis, eval set v2.1 (two
  alternative evidence phrases), nightly schedule removed, `eval-data`
  artifact; offline tests updated (170 pass), actionlint clean.
  Recommendation (owner to confirm in the next PR): `gemini-3.6-flash` as
  the main model.
- **2026-11-23 — Windows cache-key fix.** Run #19 (no API calls) produced
  the v2.1 report: **57/65 pass**, evidence hit 100%, plus the `eval-data`
  artifact. Owner's `make judge-sheet` on Windows found 0/65 cached answers:
  the index label in cache keys was built with `str(path)`, which gives
  `app\demo_index` on Windows vs `app/demo_index` in CI. Branch
  `fix-windows-index-label`: one helper with forward slashes on every OS,
  used by `src/evaluate.py` and `src/judge.py`; 1 offline test (171 pass).
- **2026-11-24 — M1d done.** Owner hand-scored the 20-item sample and
  rebuilt the report locally (`make eval`, no API calls): judge-human
  agreement as above. Branch `m1d-final`: v2.1 report + JSON and the hand
  scores committed; analysis updated (judge vs human, qualified headline
  claims); report metadata now uses repo-relative paths (the owner's local
  path and the CI runner path removed from the committed reports); 1
  offline test (172 pass).
- **2026-11-24 — main-model switch prepared (D21).** Smoke check of the
  backup candidate `gemini-3.1-flash-lite` (smoke-eval #13): overloaded,
  0/12 answered, to retry. Branch `main-model-3.6`: defaults
  (`gemini-3.6-flash`, backup `gemini-3.1-flash-lite`), README Results from
  the v2.1 report, DEPLOY.md, model check `NOT_ADOPTED` (3.7, 3.8), smoke
  gates excuse `eval/known_failures/gemini-3.6-flash.txt` (never the
  guardrail); 5 offline tests (176 pass).
- **2026-11-26/27 — switch deployed.** Backup smoke checks #17-#19
  (`gemini-3.1-flash-lite`): 11/12 each, guardrail passed, only `defer_01`.
  PR #45 merged; `make deploy PROJECT=insurance-rag-api`; `/health` shows
  the new models; first `/ask` answered by the backup (3.6 slower than its
  8 s first attempt at that moment); Streamlit app rebooted and answering.
  Next: M3 (plan first).
- **2026-11-30 — M3 plan approved; M3a built.** Branch
  `m3a-retrieval-sweep`: `src/sweep.py` (rankings cached once, every
  threshold x k is a filter; report, CSV, chart, shortlist, baseline check;
  MLflow parent + nested runs), `make sweep` / `make mlflow-ui`, MLflow
  3.18.0 in requirements-dev (resolves with the runtime pins), README
  section, 7 offline tests (183 pass).
- **2026-11-30 — M3a run; M3b built.** Owner ran `make sweep`: baseline
  check 65/65; 0.38 / k 4 unblocks `para_08`, `span_03` with no extra
  out-of-scope question reaching the model (0.39 would add `near_08`); k
  doesn't change blocking. MLflow logged 46 runs after a Windows fix
  (pure-Python SQLAlchemy). Branch `m3b-answer-reuse`: reuse of cached
  answers whose passages are unchanged, settings suffix for experiment
  reports, full-eval `threshold` / `k` inputs, clearer MLflow errors,
  README notes; 4 offline tests (187 pass).
- **2026-11-30/12-01 — M3b runs.** full-eval #20 (0.38): 49 reused, 1
  new, then the daily quota; #21: 3.6 overloaded, no progress (50/65).
  Owner isn't available at quiet hours, so branch `nightly-t038`: temporary
  nightly schedule for the 0.38 test (scheduled runs default to threshold
  0.38, judge on, 20/20 calls; manual runs unchanged). Workflow-only change,
  so it doesn't trigger a smoke check (no quota used).
- **2026-12-02 to 08 — M3b finished; threshold 0.38 chosen (D22).**
  Scheduled full-eval runs completed the 0.38 evaluation (58/65, judge
  fully correct 88%, guardrail unchanged). The agent could not download the
  run artifact (GitHub's artifact redirect is blocked for the browser
  tools), so it read the same summary from run #29's log. Owner approved
  0.38. Branch `threshold-038`: default 0.38, schedule removed, known
  failures updated, README results; the 0.38 report files are added from
  the run #29 artifact; 1 offline test (188 pass).
- **2026-12-08 — threshold 0.38 live; M3c built.** PR #50 merged and
  deployed; the Monitoring page shows 0.38. Branch `m3c-mlflow-eval`:
  `src/tracking.py` (every full-set eval report logged to MLflow, best
  effort), `make mlflow-backfill` for the committed reports, the M3
  write-up (`eval/reports/m3_threshold_decision.md`), README; 5 offline
  tests (193 pass). M3 done once the owner has run the backfill.
- **2026-12-08 — M3 done; prompt v2 built.** Owner ran `make mlflow-backfill`
  (3 reports logged). `make mlflow-ui` failed: Smart App Control blocked
  Python's own `_multiprocessing` DLL (uvicorn); runs can be read with
  `mlflow.search_runs` meanwhile (WSL or a python.org Python for the UI).
  Branch `prompt-v2`: versioned system prompts (v1 shipped, v2 candidate),
  report/MLflow field `prompt`, `_pv2` report suffix, per-prompt known
  failures, `eval/prompt_check_v2.txt`, smoke-eval `prompt` / `subset`
  inputs (max calls 20), full-eval `prompt` input; 5 offline tests (198 pass).
- **2026-12-10/11 — prompt v2 check passed; full evaluation scheduled.**
  smoke-eval #25 (prompt v2, `eval/prompt_check_v2.txt`): 4 of 5
  over-refusals fixed, guardrail held, controls passed (14/15 answered,
  quota). Owner approved the full evaluation. Branch `nightly-pv2`:
  temporary nightly full-eval schedule with prompt v2 and the judge on
  (shipped threshold 0.38); remove once the v2 report is complete.
- **2026-12-11 to 15 — prompt v2 evaluated and shipped (D23).** Scheduled
  full-eval runs #33-#38 completed the v2 evaluation: 64/65, guardrail
  18/18, judge fully correct 91% (44/46 judged), hallucination 0%. Owner
  approved shipping. Branch `prompt-v2-default`: default prompt v2, v1 kept
  (`_pv1` report suffix, its own known-failure list), nightly schedule
  removed, smoke-eval prompt default v2, report files from the run #38
  artifact, README results; offline tests updated (198 pass).
- **2026-12-15/16 — prompt v2 live; judge prompt v2 built.** PR #54 and
  #55 (report) merged; API deployed, Streamlit app rebooted, owner checked
  an answer. Owner decided to do the judge prompt v2 and M6 (2026-12-16).
  Branch `judge-v2`: `eval/prompts/judge_v2.md`, `make judge-validate`
  (side-by-side table, agreement per prompt, D24 rule), judge max tokens
  4096; 5 offline tests (203 pass).
- **2026-12-17 to 22 — judge check blocked by gemma overload; M6 step 1.**
  The owner's `make judge-validate` (conda env `insurance-rag`) found all
  20 hand-scored answers and reused judge_v1's scores; judge_v2 stopped at
  once each time: a one-word test showed `gemma-4-31b-it` answering 503
  "high demand". Branch `m6-doc-ids`: document ids in chunk metadata,
  `add_document`, `doc_ids` search filter, citations and `sources` across
  documents; pre-M6 indexes count as one `policy` document; demo index,
  prompt and pipeline fingerprint unchanged; 7 offline tests (210 pass).
- **2026-12-22 — M6 step 1 merged (PR #57); step 2 built.** Owner chose a
  fictional Schedule of Benefits as the second document. Branch
  `m6-schedule`: the document (Markdown source + generated PDF, labelled
  fictional on every page), `make build-multi-index`, data/README and
  README notes; 5 offline tests (214 pass, 1 skipped until the index is
  committed). The two-document index is built by the owner (a few
  embedding calls) and committed on the same branch.
- **2026-12-22 — M6 step 2 merged (PR #58; index committed, all checks
  green); step 3 built.** Owner chose the plain tool-calling loop. Branch
  `m6-agent`: `src/agent.py` (search tool, step limit, grounding, steps
  trace), `python -m src.agent "question"` to try it, `extract_citations`
  strips any document's citation ids (`known_prefixes`); after the
  owner's first try, an automatic first search with the question and
  full-question searches; 11 offline tests with a scripted fake model
  (226 pass). Next: owner tries 2-3 questions
  (2-4 generation calls each); then step 4 (multi-document eval questions).
- **2026-12-24 — M6 step 3 merged (PR #59); step 4 built.** Owner's real
  try after the fix: "How much physiotherapy am I covered for?" answered
  from both documents in 1 generation call (automatic search found
  doc_13, doc_9, doc_7, sched_0). Branch `m6-eval-set`: the 22-question
  multi-document set + review table, document-aware validation and
  scoring, `--agent` in the harness, `make eval-agent`; 7 offline tests
  (233 pass). Next: owner reviews the questions; step 5 runs them.
- **2026-12-24 — M6 step 4 merged (PR #60; owner reviewed the 22
  questions); step 5 built.** Branch `m6-nightly-agent`: full-eval agent
  mode + temporary nightly schedule, judge `--agent`; tests updated
  (233 pass). After merging, the runs need nothing from the owner.
- **2026-12-29 — first agent evaluation complete (19/22); fix built.**
  The session workspace had been reset (repo re-cloned, venv rebuilt).
  Branch `m6-schedule-sections`: section chunks for the schedule
  (`multi_index.schedule_chunks`, `add_document(chunks=...)`), eval set
  m1.1 (both_07), agent fingerprint includes the index content; 3 new
  tests (236 pass). Owner rebuilds `app/demo_index_multi` (12 embedding
  calls) and commits it on the branch. gemma answered again (the agent
  run's judging worked): the judge v2 check can be retried.
