# CIE-RA-002 F01-F05 integration evidence

Status: IMPLEMENTED — PENDING INDEPENDENT RVS CLOSURE. Not certified. CIE-VIS-001 not authorized or changed.

- Parent: dc0d6db30ae884c8e8ad4f9d3da762845fede13d
- Patch commit (tested): eebff90c7818944d0c297ffb1230671de299fb43, applied unmodified with `git am`
- Patch SHA-256: 65834f6465ba4dbc0209580c08f47d202174a06db767eb220336edd02547a2d5
- Environment: environment.txt, pip-check.txt
- Tests: pytest-residuals.* (18 passed), pytest-full.* (126 passed, 0 failed, 0 skipped)
- Six isolated runs, seed 42: scenario-logs/, scenarios/, releases.json
- hash-comparison.json: identical to retained r3 and earlier RA-002 evidence
- Commands were run in a fresh clone with its `src` prepended to PYTHONPATH.
- A first focused run was invalid (PYTHONPATH replaced instead of prepended, hiding part of the environment; 10 failed). Its log was overwritten by the valid rerun. No code or test was changed.
