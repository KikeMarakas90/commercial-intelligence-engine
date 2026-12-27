# CIE-VIS-RVS-001 remediation evidence

Disposition: READY_FOR_RVS (re-review). Not accepted, merged, pushed, tagged or certified.
The evidence in ../vis-001 is retained unchanged.

- Frozen baseline d16533ef19079da72bbb157e71fb7ea47fa5c9ce
- Reviewed head 12f5dc1a8183a5abe203a1e7b64be4114e838f23
- Remediated source head b3b38c03adb8e47051395bb674bbb3fc8e10b2df, tree bf410dbe89001b039ce7e5154ddb3da593e22db6
- Most of the fix is in an automatic platform commit, 5cf2332, followed by b3b38c0. Review the whole range
  12f5dc1..b3b38c0 (source.diff); 658a4e3 in that range is asset metadata only.
- Python 3.12.16, rebuilt isolated venv, 45/45 locked pins (environment.txt, pip-check.txt)

## Findings
- VIS-F01: run evidence now requires the complete manifest identity binding, report format, attempt,
  fingerprint, runtime and a matching current report file. Failed evidence is ERROR with no check rows;
  the manifest value is shown as "NOT_VALIDATED (stored value ...)".
- VIS-F02: manifests are shape and type checked on load; rejected records are named, others remain.
  A row count of 0 stays 0; missing or non-integer counts are rejected.
- VIS-F03: pointers need all identity fields; partial or stripped bound evidence is ERROR with no rows.
  A genuine legacy release remains NOT_VALIDATED.

## Results
- 185 passed, 0 failed, 0 skipped: the same 126 original tests plus 59 visualization tests (pytest.log,
  pytest.xml, pytest-focused.*, test-identity-comparison.txt).
- One existing visualization test was replaced: it treated a bound manifest with a stripped pointer as
  legacy, which the review classifies as damage. Two assertions now expect the stored gate value.
- An earlier focused run had 3 failures from a patch error (log not retained). The first full run had
  1 failure from a test selecting the wrong run (pytest-first-full-run.log).
- S00, S08-A, S00 repeat match the earlier records (sample-comparison.txt).
- Browser: 48 route/viewport/root checks, no exceptions, page errors or horizontal overflow.
- Live data/ and experiments/: 312 files identical to first delivery.

## Behavior to know
- Fail-closed case: if the run behind a legacy release is verified again, its manifest becomes bound
  while the pointer stays legacy, and the published view shows ERROR. The stored structure cannot
  tell this apart from a stripped pointer.
- On the live root, G2 of four older runs shows ERROR (their reports predate the G2 metadata contract).
  The reviewed version rejected them the same way.
- The UI now imports the pipeline's private _identity_binding and two version constants, read-only.
- Not executed: screen reader, full focus order, contrast, real mobile device, independent review.
