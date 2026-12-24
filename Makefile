# Common tasks for Insurance-Policy-RAG.
#
# Every target is a thin wrapper around one plain command (shown in `make help`),
# so you can run the same thing without make, e.g. on Windows without
# `conda install make`.
#
# Override the interpreter with: make test PYTHON=python3.11

PYTHON ?= python

.DEFAULT_GOAL := help
.PHONY: help setup test lint eval eval-v1 eval-agent smoke judge judge-sheet judge-validate build-multi-index sweep mlflow-ui mlflow-backfill model-check eval-set run-app run-api docker-build docker-run deploy restore-index clean

help: ## Show targets and the command each one runs
	@echo "Targets (plain command in brackets):"
	@echo "  setup          install runtime + dev dependencies  [pip install -r requirements.txt -r requirements-dev.txt]"
	@echo "  test           offline tests, no API key needed    [python -m pytest -q tests/]"
	@echo "  lint           lint the code                       [python -m ruff check .]"
	@echo "  eval           eval set v2 + report (GEMINI_API_KEY) [python -m src.evaluate]"
	@echo "  eval-agent     multi-document set with the agent (M6) [python -m src.evaluate --agent]"
	@echo "  eval-v1        the older v1 eval set (GEMINI_API_KEY) [python -m src.evaluate --questions notebooks/eval/eval_questions.json]"
	@echo "  smoke          CI smoke eval + gates (GEMINI_API_KEY) [python -m src.evaluate --subset eval/smoke_v2.txt --gates]"
	@echo "  model-check    pinned models still available? newer? [python -m src.model_check]"
	@echo "  judge          LLM-judge cached answers (GEMINI_API_KEY) [python -m src.judge]"
	@echo "  judge-sheet    human scoring sheet for the judge     [python -m src.judge --sheet]"
	@echo "  judge-validate compare judge prompts with the human scores [python -m src.judge --validate]"
	@echo "  build-multi-index two-document demo index (policy + fictional schedule) [python -m src.multi_index]"
	@echo "  sweep          threshold/k retrieval sweep + MLflow  [python -m src.sweep]"
	@echo "  mlflow-ui      open the MLflow runs on :5000          [python -m mlflow ui --backend-store-uri sqlite:///mlruns/mlflow.db]"
	@echo "  mlflow-backfill load the committed reports into MLflow [python -m src.tracking]"
	@echo "  eval-set       validate eval set, rebuild review    [python -m src.eval_set]"
	@echo "  run-app        Streamlit app on :8501               [python -m streamlit run app/streamlit_app.py]"
	@echo "  run-api        FastAPI backend on :8000             [python -m uvicorn api.main:app --reload]"
	@echo "  docker-build   build the API container               [docker build -t insurance-rag-api .]"
	@echo "  docker-run     run it on :8080 with keys from .env   [docker run --rm -p 8080:8080 --env-file .env insurance-rag-api]"
	@echo "  deploy         deploy the API to Cloud Run (docs/DEPLOY.md; PROJECT=<id> [REGION=us-central1])"
	@echo "  restore-index  undo local changes to the demo index [git restore app/demo_index]"
	@echo "  clean          remove caches                        [rm -rf .pytest_cache .ruff_cache **/__pycache__]"

setup:
	$(PYTHON) -m pip install -r requirements.txt -r requirements-dev.txt

test:
	$(PYTHON) -m pytest -q tests/

lint:
	$(PYTHON) -m ruff check .

# Runs eval set v2 and writes eval/reports/<version>_<date>.md + .json.
# Extra flags pass through, e.g.: make eval ARGS="--no-cache"
eval:
	$(PYTHON) -m src.evaluate $(ARGS)

# M6: the multi-document agent on eval/questions_multi.json and
# app/demo_index_multi (up to 4 generation calls per question; resumable).
eval-agent:
	$(PYTHON) -m src.evaluate --agent $(ARGS)

eval-v1:
	$(PYTHON) -m src.evaluate --questions notebooks/eval/eval_questions.json $(ARGS)

# The 12-question CI smoke eval with its gates (exit 1 if a gate fails).
smoke:
	$(PYTHON) -m src.evaluate --subset eval/smoke_v2.txt --gates $(ARGS)

model-check:
	$(PYTHON) -m src.model_check $(ARGS)

# Judge cached answers with the pinned judge model (resumable, budgeted with
# ARGS="--max-calls N"); then `make eval` puts the scores in the report.
judge:
	$(PYTHON) -m src.judge $(ARGS)

judge-sheet:
	$(PYTHON) -m src.judge --sheet $(ARGS)

# Judge only the hand-scored answers with judge_v1 and judge_v2 and compare
# both with the human scores (PLAN.md D24; ~40 judge calls, judge quota only).
judge-validate:
	$(PYTHON) -m src.judge --validate $(ARGS)

# Two-document demo index (PLAN.md M6): copies the policy's chunks and stored
# embeddings from app/demo_index/ (no calls) and embeds only the fictional
# Schedule of Benefits (a few calls). app/demo_index/ is not changed.
build-multi-index:
	$(PYTHON) -m src.multi_index $(ARGS)

# Retrieval-only sweep over threshold and k (PLAN.md M3a): embedding calls
# only, once per question; results in eval/reports/ and MLflow (mlruns/).
sweep:
	$(PYTHON) -m src.sweep $(ARGS)

mlflow-ui:
	$(PYTHON) -m mlflow ui --backend-store-uri sqlite:///mlruns/mlflow.db

# Log every committed eval/reports/v*.json to MLflow (no API calls; skips
# reports already logged). `make eval` logs new reports itself (PLAN.md M3c).
mlflow-backfill:
	$(PYTHON) -m src.tracking $(ARGS)

# Validate the eval sets and regenerate their review tables.
eval-set:
	$(PYTHON) -m src.eval_set
	$(PYTHON) -m src.eval_set eval/questions_multi.json

run-app:
	$(PYTHON) -m streamlit run app/streamlit_app.py

run-api:
	$(PYTHON) -m uvicorn api.main:app --reload

# API container (PLAN.md M4). .env holds GEMINI_API_KEY=... (never committed).
IMAGE ?= insurance-rag-api
docker-build:
	docker build -t $(IMAGE) .

docker-run:
	docker run --rm -p 8080:8080 --env-file .env $(IMAGE)

# Deploy to Cloud Run from source (see docs/DEPLOY.md for the one-time setup).
REGION ?= us-central1
SERVICE ?= insurance-rag-api
deploy:
	@test -n "$(PROJECT)" || (echo "usage: make deploy PROJECT=<gcp-project-id> [REGION=us-central1]"; exit 2)
	gcloud run deploy $(SERVICE) --source . --project $(PROJECT) --region $(REGION) \
	  --allow-unauthenticated --min-instances 0 --max-instances 1 --memory 1Gi --cpu 1 --timeout 120 \
	  --update-env-vars=INSURANCE_RAG_METRICS=firestore \
	  --update-secrets=GEMINI_API_KEY=gemini-api-key:latest,INSURANCE_RAG_API_TOKEN=insurance-rag-api-token:latest

# ChromaDB rewrites the committed index files when it opens them; run this
# after using the app or the evaluation locally, before committing.
restore-index:
	git restore app/demo_index

clean:
	rm -rf .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
