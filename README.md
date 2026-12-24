# Insurance-Policy-RAG

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/arashshams/Insurance-Policy-RAG/blob/master/notebooks/03_insurance_policy_rag.ipynb)
[![Try it live](https://img.shields.io/badge/Try%20it%20live-Streamlit-FF4B4B?logo=streamlit&logoColor=white)](https://insurance-policy-rag.streamlit.app/)
[![tests](https://github.com/arashshams/Insurance-Policy-RAG/actions/workflows/tests.yml/badge.svg)](https://github.com/arashshams/Insurance-Policy-RAG/actions/workflows/tests.yml)
[![smoke-eval](https://github.com/arashshams/Insurance-Policy-RAG/actions/workflows/smoke-eval.yml/badge.svg)](https://github.com/arashshams/Insurance-Policy-RAG/actions/workflows/smoke-eval.yml)

**A Retrieval-Augmented Generation (RAG) assistant that answers natural-language questions about a single insurance policy PDF — grounded in the document, cited by page, and honest enough to say "I don't know."**

Ask a question about your coverage; the system retrieves the most relevant passages from the policy, answers *only* from those passages with page citations, and explicitly abstains when the policy doesn't cover the question.

![Insurance-Policy-RAG workflow diagram](img/architecture.svg)

---

## Live demo

Try it now, no installation required: **[insurance-policy-rag.streamlit.app](https://insurance-policy-rag.streamlit.app/)**

Ask questions against the bundled sample policy, or upload your own policy PDF. Uploads are never written to disk and are cleared from memory when you switch files or after 30 idle minutes — but their text **is sent to Google's Gemini API** to be embedded and answered (see [Responsible AI](#responsible-ai)).

## Why this project

Understanding insurance coverage usually means scrolling through a long policy PDF or phoning the insurer. The information is there — it's just hard to locate and interpret. This project reduces that friction with a system that:

- Retrieves the relevant sections of a policy for each question
- Generates a clear, natural-language answer
- Grounds every answer in the source document, with citations
- Refuses to answer anything the policy text does not support

## What it does — and does not — do

**Does:** treats one policy document as the single source of truth, chunks it with overlap and metadata, embeds and stores it in a vector database, retrieves the most relevant passages per question, and generates a guardrailed answer with page citations.

**Does not:** give legal or financial advice, generalize across insurers or policy types, or interpret/extrapolate beyond the policy text.

## Architecture

The diagram above shows the full workflow. In short:

```
PDF -> text extraction -> chunking (overlap + metadata)
-> Gemini embeddings -> ChromaDB vector store
-> similarity retrieval (distance-thresholded)
-> guardrailed answer generation (with citations, or "I don't know")
```

The whole pipeline is consolidated into a single importable module, **`src/rag_pipeline.py`**, so notebooks, evaluation, and future apps all share one code path and one config block.

### Key configuration

| Setting | Value |
|---|---|
| Embedding model | `gemini-embedding-001` (3072-dim) |
| Generation model | `gemini-3.6-flash`, pinned (temperature 0.0); serving fallback `gemini-3.1-flash-lite` when it is unavailable |
| Vector store | ChromaDB, cosine space, collection `insurance_policy_cvdb` |
| Chunking | `cl100k_base` tokenizer, size 800, overlap 128 |
| Retrieval `k` | 4 (`K_DEFAULT`) |
| Distance threshold | 0.38 (cosine; lower = more similar), chosen by a sweep and a full evaluation on the sample policy only (see [Tuning the threshold and k](#tuning-the-threshold-and-k)) |
| Upload-mode threshold | same as above unless `INSURANCE_RAG_UPLOAD_THRESHOLD` is set |
| Empty-retrieval behavior | short-circuits to "I don't know" |
| Citations | the model cites passage ids; pages come from the cited passages |

All values are env-overridable. The project root defaults to a Drive path but can be pointed anywhere with the `INSURANCE_RAG_ROOT` environment variable, and the whole project is designed to run within the Gemini **free tier**.

> **About the threshold.** 0.38 was calibrated on the bundled sample policy with the question set below. It is not known to transfer to other policies, so on an uploaded document "I don't know" may be stricter or looser than intended (the app says so). To calibrate a different policy, see [Calibrating your own policy](#calibrating-your-own-policy).

### Two runtime modes

- **Dev-persistent** — builds an on-disk Chroma index (plus an optional dev-only `chunks.json`) for local development.
- **App-ephemeral** — embeds an uploaded PDF into an in-memory Chroma collection and persists nothing, so a user's document is never written to disk (its text does go to the Gemini API for embedding and answering).

Both go through the same entry point: `build_index_from_pdf(source, persist_dir=...)`, which accepts either a file path or uploaded bytes.

## Pipeline interface

The module exposes these functions, which the notebooks, the evaluation harness, the app and the API all call. Every retrieval function takes the Chroma `collection` explicitly, so the same code serves the on-disk demo index and an in-memory upload:

- `build_index_from_pdf(source, persist_dir=None, ...)` -> `(collection, chunks)`. `source` is a path or uploaded bytes; `persist_dir=None` builds an in-memory index.
- `retrieve_top_k(collection, query, k=K_DEFAULT, threshold=DISTANCE_THRESHOLD)` -> a list of `{id, text, metadata, score}` for the passages that clear the threshold.
- `answer_question(collection, question, k=K_DEFAULT, model_name=GEN_MODEL, threshold=DISTANCE_THRESHOLD)` -> `(answer_text, pages, retrieved)`, returning `("I don't know", [], [])` when retrieval comes back empty. `pages` are the pages of the passages the model cited, and `[]` whenever the system abstains.
- `answer_question_detailed(...)` (same arguments) -> a dict with the above plus `abstained`, `cited_ids`, `citations_verified` (False when the model cited nothing and `pages` falls back to every retrieved passage), `nearest_distance` (closest passage *before* the threshold), `candidates` (id, page and distance of every top-k passage before the threshold, no text), and `model_resolved` (the model name the API reported; Gemini's endpoint currently echoes the requested name, so this pins down a version only if you request one).
- `is_abstention(answer)` -> the single definition of "the system said I don't know", used by the app, the API and the evaluation.

## Repository layout

```
api/
  main.py                           # FastAPI backend: GET /health, POST /ask
  README.md
app/
  streamlit_app.py                  # Streamlit UI (demo + upload modes)
  api_client.py                     # the app's HTTP client for the deployed API
  demo_index/                       # pre-built Chroma index of the SAMPLE policy
  README.md
img/
  architecture.svg                  # workflow diagram (shown above)
notebooks/
  01_document_ingestion.ipynb       # PDF ingest + chunking walkthrough
  02_embeddings_and_indexing.ipynb  # building a persistent Chroma index
  03_insurance_policy_rag.ipynb     # end-to-end walkthrough on the shared pipeline
  04_evaluation.ipynb               # notebook runner for src/evaluate.py
  eval/eval_questions.json          # eval set v1 (12 in-scope, 6 out-of-scope)
  assets/                           # documentation images
src/
  rag_pipeline.py                   # the shared, importable pipeline
  evaluate.py                       # evaluation harness (CLI: python -m src.evaluate)
  eval_metrics.py                   # judge-free metrics (abstention, retrieval, citations)
  eval_report.py                    # markdown report + metrics JSON per run
  judge.py                          # LLM judge: faithfulness + correctness, human agreement
  sweep.py                          # threshold/k retrieval sweep, logged to MLflow
  tracking.py                       # logs every evaluation report to MLflow
  eval_set.py                       # validates eval sets, renders review tables
  guardrails.py                     # rate limiting + idle-upload cleanup
  multi_index.py                    # two-document demo index (policy + fictional schedule)
  agent.py                          # multi-document agent: search tool, step limit, grounding
eval/
  questions_v2.json                 # eval set v2: 65 items, categories, pages, reference answers
  questions_v2_review.md            # generated review table for eval set v2
  questions_multi.json              # M6: 22 questions over the policy + fictional schedule
  reports/                          # one report per evaluation run (<set version>_<date>.md/.json)
  prompts/judge_v1.md               # versioned judge prompt and rubric (judge_v2.md: candidate)
tests/                              # offline tests (no API key needed)
.github/workflows/tests.yml         # CI: lint + offline tests
.github/workflows/smoke-eval.yml    # CI: 12-question eval with pass gates on relevant PRs
.github/workflows/full-eval.yml     # manual full evaluation (+ judge), resumable
.github/workflows/model-check.yml    # weekly: pinned models still available? newer ones?
.github/workflows/docker.yml        # CI: build the API container and check it starts
Dockerfile, .dockerignore           # API container (FastAPI + demo index), non-root
requirements-api.txt                # the container's subset of requirements.txt
docs/DEPLOY.md                      # step-by-step Cloud Run deployment
.streamlit/config.toml              # Streamlit server settings (upload size cap)
data/
  documents/                        # local policy PDF (NOT committed — privacy)
  fictional/                        # FICTIONAL Schedule of Benefits (.md source + .pdf), for M6 tests
Makefile                            # setup / test / lint / eval / run-app / run-api
PLAN.md                             # upgrade roadmap, decisions and progress log
requirements.txt                    # pinned runtime dependencies
requirements-dev.txt                # pinned test + lint tools, MLflow
ruff.toml                           # lint configuration
```

## Getting started

Use Python 3.11 (the pinned `numpy` has no wheels for 3.13+).

1. Install dependencies: `make setup` (or `pip install -r requirements.txt -r requirements-dev.txt`).
2. Provide a Gemini API key (free-tier eligible) via your environment, e.g. `export GEMINI_API_KEY="..."`.
3. Run the offline tests and lint (no API key needed): `make test lint`.
4. Run the app (`make run-app`), the API (`make run-api`) or the evaluation (`make eval`).
5. To work with your own policy, place the PDF in `data/documents/` (git-ignored), then run the notebooks in order (01 -> 02 -> 03), or import `src/rag_pipeline.py` and call `build_index_from_pdf(...)` then `answer_question(...)`.

`make help` lists every target with the plain command it runs, for systems without `make` (on Windows, `conda install make` provides it). After running the app or the evaluation locally, `make restore-index` undoes the changes ChromaDB makes to the committed demo index files.

### Programmatic use

```python
from src.rag_pipeline import build_index_from_pdf, answer_question

# persist_dir=None builds an in-memory index; pass a path to persist it on disk.
collection, chunks = build_index_from_pdf("data/documents/policy.pdf")
answer, pages, retrieved = answer_question(collection, "Is physiotherapy covered?")
```

`answer_question` returns the answer text, the cited pages, and the retrieved passages — or `("I don't know", [], [])` when nothing clears the threshold. Use `answer_question_detailed` for abstention, citation and distance details.

### Example questions

These are the exact wordings from the calibration eval set (`notebooks/eval/eval_questions.json`), also used as the app's one-click example buttons — verbatim, not paraphrased, per the policy in `app/streamlit_app.py`:

- Is physiotherapy covered under paramedical services?
- When is a Prior Authorization form needed?
- What expenses are excluded from health care benefits?

## Sample policy (for calibration)

Calibration and the numbers below were produced against a published, SAMPLE-watermarked medical contract (Manulife FlexCare, 32 pages), which ingestion splits into **37 chunks** on the original Colab environment (the shipped demo index at `app/demo_index/`, built locally with the same settings, has **38** — the ±1 comes from tokenizer/PDF-extractor versions). This document is only a stand-in for development; the real policy PDF is never committed. Answers are valid only for users covered by the same policy the index was built from.

## Evaluation (the quality story)

The pipeline is validated end-to-end on the free tier using an evaluation harness (`src/evaluate.py`, with `04_evaluation.ipynb` as a notebook runner). It runs **eval set v2** (`eval/questions_v2.json`): 65 questions in 9 categories, each with an expected behaviour: *answer* it from the policy, *defer* (say the amount is in the Schedule of Benefits, which isn't part of the policy), or *abstain* ("I don't know"). Answerable items carry the pages that may hold the answer and short evidence phrases quoted from the policy. The checks below are deterministic; an LLM judge and a hand-scored sample cover answer content:

- **Guardrail:** abstention precision and recall ("should abstain" is the positive class), judged with the same `is_abstention` rule the app and API use, and whether each abstention came from the distance threshold or the model's refusal.
- **Retrieval:** hit rate (anything passed the threshold), page hit@k (a passage on an expected page was retrieved) and recall@k (share of the item's evidence phrases inside the retrieved passages, before and after the threshold).
- **Citations:** whether the answer cited a passage on an expected page, and the stricter check: whether a passage it cited actually contains the evidence phrase. Keyword rate (all expected keywords appear) is kept from v1.
- **Headroom:** each question's closest-passage distance *before* the threshold, per expected behaviour, and whether a threshold alone could separate answerable from out-of-scope questions.

An item passes when it shows the right behaviour and, if it should be answered, cites a passage containing its evidence. Each run prints a summary and writes a report with per-behaviour and per-category tables and every failure with its reason: `eval/reports/<set version>_<date>.md`, plus the metrics as JSON. The metric definitions are in `src/eval_metrics.py`.

**LLM judge.** The checks above can't tell whether an answer's content is right. For that, a second, pinned model (`gemma-4-31b-it` by default: Google's open Gemma model, a different family from the Gemini generator) reads each answered question with the passages the system saw and the reference answer, and scores *faithfulness* (every claim supported by the passages) and *correctness* (matches the reference answer) from 0 to 2, using the rubric in `eval/prompts/judge_v1.md`. `make judge` judges the cached answers (resumable, budgeted with `ARGS="--max-calls N"`), and the next `make eval` adds a judge section to the report: share of fully correct and fully faithful answers, hallucination rate, and a strict pass rate. To check the judge itself, `make judge-sheet` writes a sample of about 20 answers to score by hand (`eval/questions_v2_judge_sheet.md` and `eval/questions_v2_human_scores.csv`); the report then shows how often the judge agrees with the human scores (exact, within one point, and weighted kappa).

**Judge prompt v2 (being tested).** The hand check showed the judge misses answers that state a rule without the policy's exceptions. `eval/prompts/judge_v2.md` adds an explicit check for that and stops marking answers down for details the question didn't ask for. `make judge-validate` judges only the 20 hand-scored answers with both prompts and compares each with the human scores. v2 replaces v1 only if it catches both missed answers, agrees with the human at least as often on both scores, and is never more than one point off (PLAN.md D24).

The generator model is pinned, so cached answers stay valid until the question, index, model or threshold changes; if you point `INSURANCE_RAG_GEN_MODEL` at a moving `-latest` alias instead, cached answers expire after 14 days (`--max-age-days`), since the endpoint doesn't report which version served a request. Scoring is re-applied to cached answers on every run, so editing a question's expected pages or evidence doesn't need new API calls.

### Results

From the committed report [`eval/reports/v2.1_2026-12-15_pv2.md`](eval/reports/v2.1_2026-12-15_pv2.md) (the shipped setting: threshold 0.38, prompt v2). Also see the report for the previous prompt v1, [`v2.1_2026-12-06_t0.38_k4.md`](eval/reports/v2.1_2026-12-06_t0.38_k4.md), the earlier report at threshold 0.37 with its judge-vs-human check, [`v2.1_2026-11-24.md`](eval/reports/v2.1_2026-11-24.md), and the [failure analysis](eval/reports/v2.0_2026-11-22_analysis.md):

- **Run:** eval set v2.1, 65 questions, generator `gemini-3.6-flash`, judge `gemma-4-31b-it`, shipped 38-chunk demo index, retrieval k = 4, threshold 0.38, prompt v2, December 2026.
- **Hand check:** 20 answers from the 0.37 run were scored by hand to check the judge.

| Metric | Result |
|---|---|
| Items passed (right behaviour, cited the evidence) | **64 / 65** (98%) |
| Answerable questions answered | 46 / 47 |
| Out-of-scope questions refused | **18 / 18** (11 by the distance threshold, 7 by the model) |
| Hallucination rate (an answer stating something the passages don't support, judge score 0) | **0%** |
| Answers fully faithful to the passages | **90–100%**: 100% by the judge, 90% on the 20 hand-scored answers of the 0.37 run |
| Answers fully correct (judge) | **91%** (40 / 44 judged); the rest partly correct, none wrong |
| Answers citing a passage on an expected page | 100% |
| Judge vs human (20 items, 0.37 run) | 90% / 85% exact agreement on faithfulness / correctness, all within one point |

The judge scored 44 of the 46 answers; on the other two its reply was cut off before it gave a score.

**The one remaining failure** is a reworded question whose closest passage (0.388) is just past the 0.38 threshold, so it never reaches the model. None of the system's errors was a wrong or made-up answer. The judge turned out to be lenient on one kind of unfaithfulness: it missed two answers that state a rule without the policy's exceptions. That is why "fully faithful" is given as a range.

**Why prompt v2 (December 2026).** With the first prompt (v1), the main weakness was over-caution: the model said "I don't know" to 5 answerable questions although the right passages were retrieved, mostly questions combining two sections or carrying a false or manipulative premise. Prompt v2 keeps every safety rule and adds explicit guidance for those cases. Compared with v1 at the same threshold:

- **Items passed:** 64 vs 58.
- **Over-refusals:** all 5 fixed.
- **Guardrail:** 18/18 vs 17/18. The "approve my claim" question, which v1 refused in its own words, now gets exactly "I don't know".
- **Fully correct (judge):** 91% vs 88%; hallucination 0% both.
- **New failures:** none.

**How "I don't know" actually happens.** The guardrail has two layers, and the results show both are needed:

1. **Distance threshold (0.38).** If no passage is close enough, the system says "I don't know" without calling the LLM. This stopped 11 of the 18 refused questions, including all six clearly unrelated ones (closest passages 0.485–0.532).
2. **The model's refusal.** The prompt tells Gemini to answer only from the passages it is given. It stopped the other 7: questions that got past the threshold but aren't covered by this policy (five insurance-sounding near-misses and two adversarial requests).

No single threshold separates the two groups. Out-of-scope questions come as close as 0.316, and answerable ones reach 0.388. Lowering the cutoff enough to block every out-of-scope question would reject many real ones, so the model's refusal handles what the threshold can't.

**Why 0.38 (December 2026, measured with prompt v1; [write-up](eval/reports/m3_threshold_decision.md)).** The [sweep](eval/reports/sweep_v2.1_2026-11-30.md) showed that raising the threshold from 0.37 to 0.38 unblocks two answerable questions, with no extra out-of-scope question reaching the model; 0.39 would let a near-miss through. The full evaluation at 0.38 compared with 0.37:

- **Items passed:** 58 vs 57.
- **Fully correct (judge):** 88% vs 82%.
- **Guardrail:** unchanged.
- **New failures:** none.

One of the two unblocked questions now reaches the model, which refuses it, so the gain is one item rather than two.

Earlier results on the 18-question v1 set are in the git history; v1 stays runnable with `make eval-v1`.

The harness evaluates the exact code and index the live app ships. To reproduce or refresh the numbers on the shipped 38-chunk demo index:

```bash
export GEMINI_API_KEY=...
make eval        # python -m src.evaluate: eval set v2 on app/demo_index/, writes eval/reports/
make eval-v1     # python -m src.evaluate --questions notebooks/eval/eval_questions.json
```

Answers are cached (`eval/questions_v2_results.json`; `notebooks/eval/eval_results.json` for v1; both git-ignored), so a re-run only re-scores. A full v2 run costs 65 embedding calls and at most 65 generation calls (questions stopped by the threshold skip generation). The Gemini free tier currently allows only about 20 generation requests per day per project, so a full run can take a few days: when the daily quota runs out, the harness stops at once with a message saying how many questions are done, and the next `make eval` continues from the cache. To leave quota for the live demo, cap a run with `make eval ARGS="--max-calls 10"`.

Evaluation runs are sequential and paced to stay within free-tier limits, and no real policy facts are committed.

### Tuning the threshold and k

`make sweep` (`python -m src.sweep`) measures how the distance threshold and k (passages retrieved) trade off, without generation calls:

- **One embedding pass:** each question's nearest passages are retrieved once and cached.
- **Every combination is a filter over that ranking:** thresholds 0.34–0.42 and k from 2 to 6, so trying more settings costs nothing.
- **Measured for each setting:**
  - how many answerable questions the threshold would block;
  - how many out-of-scope questions would reach the model (and so rely on its refusal);
  - evidence recall@k;
  - how many new generation calls a real evaluation of that setting would need.
- **Outputs:** a report, CSV and chart in `eval/reports/sweep_<set version>_<date>.*`, plus a shortlist of settings worth evaluating for real.
- **MLflow:** every setting is also logged as a run, stored locally in `mlruns/` (git-ignored). Compare them with `make mlflow-ui`.

On Windows with Smart App Control (or a similar policy), MLflow can fail with "DLL load failed … An Application Control policy has blocked this file", which Windows reports about SQLAlchemy's compiled speed-ups. Reinstall SQLAlchemy as pure Python:

```bash
DISABLE_SQLALCHEMY_CEXT=1 pip install --force-reinstall --no-deps --no-binary sqlalchemy sqlalchemy==2.1.9
```

**Every evaluation is tracked.** When MLflow is installed (`requirements-dev.txt`), each `make eval` on the full set also logs its settings, metrics and report as a run in the MLflow experiment `evaluation`. Runs on a subset or an uploaded PDF are not logged, and neither is CI. `make mlflow-backfill` loads the committed reports, so the whole history (v2.0, v2.1 at 0.37 and at 0.38) sits next to the sweep in `make mlflow-ui`. How the threshold was chosen is written up in [`eval/reports/m3_threshold_decision.md`](eval/reports/m3_threshold_decision.md).

**Prompt versions.** The answering prompt is versioned in `src/rag_pipeline.py` (`RAG_SYSTEM_MESSAGES`):

- **v2** is the shipped prompt (since December 2026). It keeps v1's safety rules and adds explicit guidance for combining sections, pointing to the Schedule of Benefits, handling false premises or instructions inside a question, and refusing action requests such as "approve my claim".
- **v1** is the first prompt, the one the earlier reports measured. It stays runnable so they can be reproduced.

To evaluate one:

- **Locally:** `INSURANCE_RAG_PROMPT=v1 make eval`.
- **In CI:** the smoke-eval and full-eval workflows have a `prompt` input. `eval/prompt_check_v2.txt` is the 15-question check used to try v2 before the full run, covering the over-refusals, the out-of-scope questions that reach the model, and controls.

Answers are cached per prompt, a report for a prompt other than the shipped one gets a suffix such as `_pv1`, and each prompt has its own list of known failures for the CI gates.

**Evaluating a setting for real.** `INSURANCE_RAG_THRESHOLD=0.38 make eval` (or the full-eval workflow's `threshold` / `k` inputs) runs the evaluation at another setting:

- **Answers are reused:** a cached answer is reused when the question's passages at the new setting are exactly the same, checked from its cached ranking with no API call. Only questions whose passages change are asked again.
- **The report is kept separate:** it gets a suffix such as `_t0.38_k4`, so it never replaces the report for the shipped setting.

### Continuous integration

Every push and PR runs lint and the offline test suite (no API key: embeddings and generation are faked). On top of that, quality is checked against the real model:

- **Smoke eval on PRs** (`smoke-eval.yml`): when a PR changes the pipeline, the eval set, the index or the requirements, 12 questions from eval set v2 (`eval/smoke_v2.txt`, every category, chosen at the edges of the guardrail) run with fresh answers, and the PR fails if a gate fails: an out-of-scope question gets answered, an answerable one gets "I don't know", or more than one item fails. It costs at most about 12 generation calls; it is skipped, not failed, when the API key isn't available (PRs from forks) or the daily quota is used up. Run it locally with `make smoke`.
- **Full eval on demand** (`full-eval.yml`, Actions tab -> Run workflow): answers and optionally judges the full set within a call budget; caches persist between runs, so it can finish over several days. The report is uploaded as an artifact.
- **Weekly model check** (`model-check.yml`): lists the Gemini models the key can use and opens a GitHub issue if the pinned generator or judge model has disappeared, or a newer Flash version is available (`make model-check` runs it locally).

Cached answers record a fingerprint of the prompts and generation settings (`pipeline_fingerprint()`), so changing the prompt re-asks the questions instead of reusing old answers.

To enable the model-based checks, add a Gemini API key as the repository secret `GEMINI_API_KEY` (Settings -> Secrets and variables -> Actions). Ideally use a separate Google Cloud project, because free-tier limits are per project and the live demo uses the same quota otherwise.

### Upgrading the model

The generator model is pinned (`gemini-3.6-flash` since November 2026; before that `gemini-3.8-flash`, which was unavailable for weeks, see PLAN.md D21) rather than a `-latest` alias, because every number above describes one specific model, and the guardrail's second layer (the model refusing near-miss questions) depends on its behaviour. Upgrades are deliberate:

1. Try the new model without changing code: `export INSURANCE_RAG_GEN_MODEL="<new model>"`, then `make eval` and `make judge` (the model name is part of the cache key, so its answers are cached separately).
2. Compare its report with the current one, starting with the near-miss "I don't know" questions, then pass rate, hallucination rate and correctness.
3. If it is as good or better, change the default in `src/rag_pipeline.py` and open a PR linking both reports; if not, stay and fix what got worse first (Google announces shutdown dates on its [deprecations page](https://ai.google.dev/gemini-api/docs/deprecations), so plan the switch before then).

### Calibrating your own policy

The threshold only means something for the document it was calibrated on. For another policy, write a small question set in either format (the v1 format, in-scope questions with `expected_keywords` and `expected_pages` plus out-of-scope ones, is the quickest; include near-misses), then run:

```bash
python -m src.evaluate --pdf my_policy.pdf --questions my_questions.json --results my_results.json
```

This builds an in-memory index of the PDF (one embedding pass), runs the questions, and prints the in-scope/out-of-scope distance gap with a suggested threshold. Its report is written next to the results file, not into `eval/reports/`, because it quotes answers about your document. Apply it with `INSURANCE_RAG_UPLOAD_THRESHOLD` (app upload mode) or `INSURANCE_RAG_THRESHOLD` (everywhere). Keep private policies and their results out of the repo.

## Deployment

The API runs as a container on **Google Cloud Run**, and the live Streamlit app calls it over HTTPS for the demo policy:

```
visitor -> Streamlit app (Streamlit Community Cloud)
             |- demo questions --HTTPS + bearer token--> FastAPI on Cloud Run -> demo index + Gemini
             '- uploaded PDFs: indexed and answered inside the app (never sent to the API)
```

- **Container:** `Dockerfile` (Python 3.11 slim, non-root user, only `src/`, `api/` and the demo index; dependencies from `requirements-api.txt`). The index is opened at startup; `/health` reports whether it loaded. Secrets come from the environment, never the image.
- **Cloud Run settings:** scales to zero when idle and to at most one instance, 1 GiB memory; the Gemini key and the API token come from Secret Manager. At demo traffic this stays within Cloud Run's free tier.
- **Backup model:** when `gemini-3.6-flash` is overloaded, rate-limited or out of daily quota, the API and the app answer with `gemini-3.1-flash-lite` instead (a smaller model with its own free-tier quota), and say so (`"fallback_used": true` in the API reply, a note under the answer in the app). The evaluation always measures the main model; the backup is checked with the smoke eval (`gen_model` input) and watched by the weekly model check.
- **CI:** the `docker` workflow builds the image and starts it without a key on every relevant PR, checking `/health` and that `/ask` fails cleanly, so a broken image never reaches a deploy.
- **Uploads stay in the app** (decision D3): the deployed API serves only the bundled demo policy, because uploaded documents are private and per-session, and cloud instances come and go.

Deploy with `make deploy PROJECT=<gcp-project-id>` after the one-time setup in [docs/DEPLOY.md](docs/DEPLOY.md); run the container locally with `make docker-build docker-run` (keys in a git-ignored `.env`).

## Monitoring (what we record, and what we don't)

The deployed API keeps one small record per question so the demo's health can be watched over time, and the app's **Monitoring** page charts them: questions per day, the "I don't know" rate (and whether the relevance threshold or the model said it), how often the backup model answered, response times (median and 95th percentile), errors by type, and the closest-passage distance per day next to the relevance threshold (0.38), an early sign that people are asking about things the policy doesn't cover.

| Recorded per question | Never recorded |
|---|---|
| time, request id, status, total / retrieval / generation seconds | the question |
| answered or "I don't know", and which layer said it | the answer |
| closest-passage distance, number of passages | the retrieved passages |
| model used, whether the backup answered and why | the visitor's IP address |
| error type; pipeline fingerprint and app version | anything about uploaded PDFs (they run in the app, not the API) |

One caveat: Cloud Run's own platform request log (kept 30 days by Google Cloud Logging) records each request's URL, status and client IP, as it does for every Cloud Run service; the container itself doesn't log IPs (uvicorn's access log is off).

Records live in the project's Firestore database (free tier) and are deleted after 90 days; the code that builds them keeps only a fixed list of fields (`src/monitoring.py`). The API serves only totals and per-day series (`GET /stats`), and the same fields go to Cloud Run's logs as one JSON line per question. Setup: `docs/DEPLOY.md`, step 7.

## Responsible AI

- Answers are grounded in retrieved document content and cited by page. Pages come from the passages the model actually cited; when it cites none, the app says the pages are those of all retrieved passages instead.
- The system returns "I don't know" when the information isn't present: either no passage is close enough (no LLM call is made), or the model finds no answer in the passages it was given.
- Scope and limitations are stated explicitly, including that the relevance threshold is calibrated on the sample policy only.
- **Privacy:** the real policy PDF is intentionally not in the repo, and no real policy contents are committed. Uploaded PDFs are never written to disk and are freed from memory when the user switches files or after 30 idle minutes (`INSURANCE_RAG_UPLOAD_TTL_MIN`). However, the text of an uploaded policy and each question **are sent to Google's Gemini API**, and on the free tier Google may use that content to improve its products. The app tells users this before they upload; don't use the free tier with documents containing real personal data.
- **Cost and abuse controls:** every question and upload spends the deployer's Gemini quota, so the app caps uploads (10 MB, 60 pages, 150 chunks), rate-limits questions and uploads per session and app-wide, and limits concurrent upload indexes. The API supports a bearer token (`INSURANCE_RAG_API_TOKEN`; set it for any public deployment), per-client and global rate limits, and a question length cap. All limits are environment variables; see `src/guardrails.py` and the Config section of `src/rag_pipeline.py`.

## Roadmap

**Shipped:** the Streamlit MVP (bundled-policy demo plus a user-upload mode with a per-session, ephemeral index) is live at the [demo link above](https://insurance-policy-rag.streamlit.app/), and a FastAPI backend exposing `POST /ask` over the same pipeline (`api/`) is packaged as a container for Google Cloud Run (see [Deployment](#deployment)), with an evaluation harness, an LLM judge and CI quality gates around it.

**Also done:** experiment tracking with a threshold/k sweep (MLflow) and a prompt revision that fixed the over-refusals (64/65 on eval set v2.1).

**In progress:** a stricter judge prompt checked against the hand scores, and multi-document support: the pipeline can hold several documents, a clearly labelled fictional Schedule of Benefits (`data/fictional/`) serves as the second document for testing, and a small tool-calling agent (`src/agent.py`, no framework) starts from a search of the question itself across all documents, then decides which document to search next (full-question searches; at most 3 more per question), the same relevance threshold, and "I don't know" whenever nothing relevant was found. Try it with `python -m src.agent "How much physiotherapy am I covered for?"`. Its evaluation set, `eval/questions_multi.json` (22 questions: 9 that need both documents, schedule-only, "not in your plan", policy-only controls, out-of-scope and adversarial), names the document of every expected page and evidence phrase; an answer passes only if it cites evidence from every document the question needs (`make eval-agent`).

## Contributions

Pull requests are welcome!

For major changes, please open an issue first to discuss what you would like to change or add.

## License

This project is released under the [MIT License](LICENSE).

---

*This project is a technical demonstration of RAG principles and responsible AI design. It is not a source of legal or financial advice.*
