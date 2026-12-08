# Choosing the distance threshold and k (M3, December 2026)

A short write-up of PLAN.md milestone M3 and decision D22. Sources:

- the retrieval sweep [`sweep_v2.1_2026-11-30.md`](sweep_v2.1_2026-11-30.md) (with its CSV and chart);
- the full evaluations at 0.37 ([`v2.1_2026-11-24.md`](v2.1_2026-11-24.md)) and 0.38 ([`v2.1_2026-12-06_t0.38_k4.md`](v2.1_2026-12-06_t0.38_k4.md)).

Every run is also in MLflow: run `make mlflow-backfill`, then `make mlflow-ui`. The experiments are `retrieval-sweep` and `evaluation`.

## The question

The system says "I don't know" without asking the model when no passage is closer than the distance threshold. The first full evaluation (threshold 0.37, k = 4) found that the threshold was too cautious in one way and doing real work in another:

- **Too cautious:** 3 answerable questions were blocked by it, with closest passages at 0.370, 0.374 and 0.388.
- **Doing real work:** it stopped 11 of the 17 out-of-scope questions that were correctly refused.

The answerable and out-of-scope distance ranges overlap (0.237–0.388 against 0.316–0.532), so no single threshold separates them. The model's own refusal is the second safety layer. So moving the threshold is a trade-off, and the question was where it should sit, and whether k (passages retrieved) matters.

## Step 1: a sweep with no generation calls

Each of the 65 questions was embedded once, and its nearest 8 passages were cached. Every threshold from 0.34 to 0.42 and every k from 2 to 6 is then a filter over that ranking (45 settings, 65 embedding calls, 0 generation calls). Results at k = 4:

| threshold | answerable blocked (of 47) | out-of-scope reaching the model (of 18) | evidence recall@4 |
|---|---|---|---|
| 0.36 | 5 | 3 | 85% |
| 0.37 | 3 | 7 | 90% |
| **0.38** | **1** | **7** | **95%** |
| 0.39 | 0 | 8 | 95% |
| 0.42 | 0 | 10 | 97% |

- **k doesn't affect which questions are blocked.** That depends only on a question's closest passage, so k changes only how much the model reads, and k = 4 already retrieves most of the evidence. So k stays 4.
- **0.38 unblocks two questions (`para_08`, `span_03`) and lets no new out-of-scope question through.**
- **0.39 is where the trade-off starts.** It unblocks the last one (`para_03`, 0.388), but the near-miss `near_08` (0.384) would then rely on the model to refuse it.

A baseline check confirmed the sweep reproduces exactly the passages the 0.37 evaluation used (65/65).

## Step 2: a real evaluation of 0.38

Only questions whose passages change at 0.38 needed new answers. The other 49 reused their cached answers and judgments, because they have the same passages and the same prompt, so they get the same answer. Results:

| | 0.37 | 0.38 |
|---|---|---|
| Items passed | 57 / 65 | **58 / 65** |
| Out-of-scope refused (by threshold / by model) | 17 / 18 (11 / 6) | 17 / 18 (11 / 6) |
| Judge: fully correct | 82% (33 / 40) | **88% (36 / 41)** |
| Judge: fully faithful / hallucination | 100% / 0% | 100% / 0% |
| Strict pass (pass + both judge scores 2) | 77% | **82%** |
| New failures | — | none |

- **`para_08` now passes.**
- **`span_03` now reaches the model, which refuses it.** It's a multi-section question, the same over-refusal pattern as `span_04`. So the gain is one item, not two.
- **Answers got more complete:** the extra passages raised "fully correct" by 6 points. No answer got worse, and the guardrail is unchanged.

## Decision

**Threshold 0.38, k = 4** (D22, deployed December 2026).

## Caveats

- **Single runs:** the judge's +6 points carry some run-to-run noise. The pass rate and the guardrail are deterministic checks.
- **One document, one question set:** the threshold is calibrated on the bundled sample policy and not known to transfer. Uploaded documents use `INSURANCE_RAG_UPLOAD_THRESHOLD`.
- **Over-refusal remains the main weakness:**
  - 5 model refusals (`span_03`, `span_04`, `defer_01`, `adv_02`, `adv_04`);
  - 1 threshold block (`para_03`).

  The next lever is the prompt, not the threshold. It will be measured with the same eval set.
