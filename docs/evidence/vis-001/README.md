# CIE-VIS-IMP-001 v0.1.0 evidence

Disposition: READY_FOR_RVS, with the limits below. Not accepted, merged, tagged or certified.

- Base commit d16533ef19079da72bbb157e71fb7ea47fa5c9ce, tree fbd5331f19faa98d12c96ccbf4602b867e20b0a9
- Branch feature/cie-vis-001; source commit 11ed54f7c7aef337d057679de836dfd9d937add1, tree bdf69ddfb14f3b142417aa71ed12ac45094bd75e (this evidence is a later commit)
- Date: 2026-12-27. Lock SHA-256 8513b0ff...; Python 3.12.16; 45/45 pins (environment.txt, pip-check.txt)

## Results
- 170 passed, 0 failed, 0 skipped: 126 existing + 44 in tests/test_visualization.py (pytest.log, pytest.xml)
- S00, S08-A, S00 repeat, seed 42, isolated root: counts, dataset, table, config and truth hashes
  equal CIE-REL-001 (scenarios/, sample-comparison.txt)
- Live data/ and experiments/: 312 files identical before and after (live-digest-comparison.txt)
- Headless Chromium 1440, 820 and 390 px, 8 routes, isolated and live roots: no exception elements,
  no page errors, no page-level horizontal overflow (browser-checks.json, browser_checks.py, screenshots/)

## Acceptance matrix
| ID | Status | Evidence |
|---|---|---|
| V01 | PASS | published rows equal C15; manifest counts; preview limit labelled |
| V02 | PASS | commercial routes show no values or controls; NOT_IMPLEMENTED |
| V03 | PASS | stored evidence times only; no period controls (code inspection, context fields) |
| V04 | PASS | identity, S00 repeat, pointer-change tests |
| V05 | PASS | G3-G6 NOT_APPLICABLE |
| V06 | PASS | empty root, malformed/missing report, manifest, pointer, storage tests. No dedicated zero-count fixture |
| V07 | PASS | 20 G1 and 15 G2 persisted checks |
| V08 | PASS | drift route NOT_IMPLEMENTED |
| V09 | PASS | selection switching; failed re-verification keeps historical proof |
| V10 | PASS | audit hook: no ground_truth file opened during route renders; path and table guards |
| V11 | PASS (partial scope) | automated: routes, screenshots, keyboard link and radio. NOT_EXECUTED: screen reader, full focus order, contrast measurement, real mobile device |
| V12 | PASS | isolated digests unchanged across renders and failed reads; run/verify/publish trapped |

## Behavior to review
- The live release predates evidence binding (LEGACY_UNBOUND). Its rows are shown labelled NOT_VALIDATED,
  without proof tables. It was not republished.
- Run inspection checks report fingerprints and lineage but does not re-check stored data.
- Published panels re-verify on every render, without caching (1.77 s for one read here).
- Foundation Explorer is served at "/". Typing /foundation-explorer shows Streamlit's "Page not found" notice.
- CIE_UI_ROOT (optional environment variable) points the UI at another evidence root; used for tests.

## Deviations
- Specified secondary text color #A8B8C7 is not applied: the theme settings have no such key and no
  custom CSS was added.
- The test environment was an isolated venv with inherited PYTHONPATH and PYTHONUSERBASE unset, the
  project installed editable with --no-deps.
- The first full test run had 4 failures because the project was not yet installed in that venv
  (subprocesses could not import cie). After installing it, the full suite passed.
- The browser check used Playwright from a separate temporary venv; the lock was not changed.

RF-01, RF-02 and the single-writer limits are unchanged.
