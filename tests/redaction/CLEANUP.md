# Separate pixel-redaction and explicit attachment/metadata cleanup experiment

This branch extends PR #34 (42cc84b) without altering that PR or main. Its original
18 assertions are byte-identical (Git blob 6c60b338f6b88f7a6929f427b6e2bfd56b1df653).
Baseline restores the v0.3.0 Editor; candidate uses the committed rewrite latch
and image pixels mode 2. Strict assertions T09/T11/T12 remain unchanged: they
must not turn green merely because a distinct cleanup API exists. CI retains
the real nonzero exit codes. The new explicit cleanup suite tests those features
independently and tests shared XObjects. An unselected duplicate occurrence of
the same image may still reveal its contents; redaction is occurrence-scoped.

## API (prototype, no production UI wiring)

```ts
import { sanitizePdf } from "./sanitize";
const result = await sanitizePdf(inputBytes, { attachments: true, metadata: true });
// save result.bytes to a NEW output file; do not overwrite the source
```

Both switches are explicit and independent. Attachment cleanup targets the
embedded-files name tree, FileAttachment annotations, standard AF, EF and RF
references. Metadata cleanup targets trailer Info and standard Metadata references
(including page metadata). An unusual surviving typed stream fails closed.
The routine rewrites with garbage collection and returns copied bytes; input
bytes are unchanged. No partial-success return on errors. The traversal has a
250,000-node limit. It is not comprehensive sanitization: visible page content,
custom/private untyped streams, comments, form values, JavaScript, external file
links, thumbnails, OCR outside selected areas, and metadata inside opaque file
formats are outside this contract. Signature validity is not preserved by rewrite.
The count fields describe references/annotations removed, not unique files.

UI design: a distinct "Clean attachments & metadata" operation with two unchecked
opt-in options, explicit warnings that visible content and other hidden data remain,
a new output filename, and a full-rewrite preview/confirmation. Do not silently
clean during Redact, and do not advertise permanent removal of every secret.
This branch contains core API plus tests, not the UI or full Tauri IPC integration.

Original PR #34 workflow: https://github.com/Che55577/LocalPDF/actions/runs/47645578996
Baseline 13 PASS / 5 FAIL; rewrite candidate 14 PASS / 4 FAIL; Rust retry PASS.
The new experiment must retain both original and extended artifacts. Tests use
real Chromium, the original loader, mupdf@1.28.0, Poppler and PyMuPDF. Synthetic
fixtures only. No merge intended.
