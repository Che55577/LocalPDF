# LocalPDF v0.3.0 real WASM redaction experiment

Exact production baseline: tag v0.3.0, commit 46f029e1eb26a30b74b3a9aa250a7834bbdb95b4.
This experimental branch leaves production source unchanged; the workflow applies
the candidate rewrite-latch patch only in a separate CI job. No mock engine or IPC
substitute is used. The browser harness uses the original Editor and loader, actual
Chromium Canvas and locked mupdf@1.28.0. Poppler and PyMuPDF independently inspect
the generated synthetic PDFs.

## Run locally

```sh
npm ci
python -m pip install -r tests/redaction/requirements.txt
python -m playwright install --with-deps chromium
python tests/redaction/run.py --mode wasm --repo . --out ../wasm-baseline
git apply --check tests/redaction/patches/0001-keep-full-rewrite-after-redaction.patch
git apply tests/redaction/patches/0001-keep-full-rewrite-after-redaction.patch
python tests/redaction/run.py --mode wasm --repo . --out ../wasm-candidate
```

Use a disposable worktree and install Poppler (poppler-utils on Ubuntu). Always
use a new output directory. Exit 0 means all assertions passed; 1 indicates
FAIL/ERROR/NOT_RUN and 2 indicates a setup blocker. The strict suite intentionally
tests document-wide sanitization beyond current page-redaction scope; failures
must remain visible. The latch does not implement attachment or metadata
sanitization, or change image redaction behavior.

The workflow uploads independent reports, source/runtime hashes, input/output PDFs
and logs even when assertions fail. Only a verified candidate Latin WASM export
is used for the Rust save_pending_job test, in a separate job. This is not a
full Tauri IPC end-to-end test. The native mode and pixel_probe.py are separate
cross-checks, never evidence of WASM execution.

All fixture contents are synthetic. Do not treat the exported PDFs as certified
sanitized production documents. No merge or release is intended.
