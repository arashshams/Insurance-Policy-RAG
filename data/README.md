This folder contains source documents (e.g., insurance policy PDFs) used as the knowledge base for the RAG system.

Actual policy documents may not be included in the repository for privacy or licensing reasons.

## `fictional/` (committed)

`fictional/schedule_of_benefits.md` and `.pdf`: a **fictional** Schedule of Benefits written for this project (PLAN.md M6) so the system can be tested on questions that need two documents. It was not issued by any insurer, every page is labelled "FICTIONAL TEST DOCUMENT", and every amount is invented. The Markdown is the source; regenerate the PDF with `python scripts/make_fictional_schedule_pdf.py`. `make build-multi-index` combines it with the sample policy into `app/demo_index_multi/`.
