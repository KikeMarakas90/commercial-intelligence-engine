# CIE-RA-002 acceptance record

Status: implemented and self-tested. Independent RVS (CG05) is pending. Not closed, not certified.

## Reproduce
```bash
python -m pytest -q                      # ra2/pytest.log, ra2/pytest.xml
python -m pytest -q -k ra2_t10           # any one case group
ROOT=$(mktemp -d); for s in S00 S01 S02 S03 S08-A S00; do python -m cie --root $ROOT run --scenario $s --seed 42; done
git archive main | tar -x -C /tmp/r3base  # after mkdir /tmp/r3base
python docs/evidence/ra2/reproduce_findings.py /tmp/r3base   # before
python docs/evidence/ra2/reproduce_findings.py .             # after
```

## Source revision
- Local baseline `main` = be8d45e. Compared with GitHub 48ed58b: same 99 paths; the only content differences are two archived CSV files (the local copies carry a byte-order mark).
- Work is on branch `remediation/cie-ra-002`. Diff of source, tests and README: `ra2/ra-002.patch`.

## Before / after (ra2/before.json, ra2/after.json)
| Finding | Baseline | Remediated |
|---|---|---|
| F01 missing Parquet | release published | rejected, no pointer |
| F02 empty/partial map; missing gate | PASS; KeyError | FAIL; structured rejection |
| F03 re-verify with missing Parquet | FileNotFoundError, stored PASS remains | stored G1/G2 FAIL |

## Matrix
| Case | Tests run | Result | Observed |
|---|---|---|---|
| RA2-T01 | `test_ra2_t01_exact_gate_registries_aggregate_pass` | PASS | Exact 20 and 15 check registries aggregate PASS. |
| RA2-T02 | `test_ra2_t02_empty_and_partial_registries_never_pass[checks0-G1]`<br>`test_ra2_t02_empty_and_partial_registries_never_pass[checks1-G1]` | PASS | Empty and partial maps do not pass. |
| RA2-T03 | `test_ra2_t03_missing_extra_and_duplicate_ids_rejected[missing]`<br>`test_ra2_t03_missing_extra_and_duplicate_ids_rejected[extra]`<br>`test_ra2_t03_missing_extra_and_duplicate_ids_rejected[duplicate-json-key]`<br>`test_ra2_t03_missing_extra_and_duplicate_ids_rejected[inconsistent-check-id]` | PASS | Missing, extra, duplicate JSON key and inconsistent check_id are rejected. |
| RA2-T04 | `test_ra2_t04_statuses_and_counts_fail_closed[FAIL-1]`<br>`test_ra2_t04_statuses_and_counts_fail_closed[NOT_EXECUTED-None]`<br>`test_ra2_t04_statuses_and_counts_fail_closed[UNKNOWN-0]`<br>`test_ra2_t04_statuses_and_counts_fail_closed[PASS--1]`<br>`test_ra2_t04_statuses_and_counts_fail_closed[PASS-1]`<br>`test_ra2_t04_statuses_and_counts_fail_closed[status5-0]`<br>`test_ra2_t04_statuses_and_counts_fail_closed[PASS-True]` | PASS | FAIL, NOT_EXECUTED, unknown or non-string status, negative/boolean/nonzero violations do not pass. |
| RA2-T05 | `test_ra2_t05_manifest_shape_and_ft023_rejection` | PASS | Missing G1, partial or non-object validation, NOT_EXECUTED G2 and duplicate key rejected; no pointer. FT-023 (4 variants, test_pipeline.py) also pass. |
| RA2-T06 | `test_ra2_t06_missing_malformed_swapped_or_changed_reports_rejected[missing]`<br>`test_ra2_t06_missing_malformed_swapped_or_changed_reports_rejected[malformed]`<br>`test_ra2_t06_missing_malformed_swapped_or_changed_reports_rejected[swapped]`<br>`test_ra2_t06_missing_malformed_swapped_or_changed_reports_rejected[modified]`<br>`test_ra2_t06_missing_malformed_swapped_or_changed_reports_rejected[incomplete]` | PASS | Missing, malformed, swapped, modified and incomplete reports rejected. |
| RA2-T07 | `test_ra2_t07_summary_discrepancy_and_stale_attempt_rejected[summary]`<br>`test_ra2_t07_summary_discrepancy_and_stale_attempt_rejected[attempt]` | PASS | Summary/report discrepancy and replaced attempt identity rejected. |
| RA2-T08 | `test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected[identity]`<br>`test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected[table-hash]`<br>`test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected[table-registry]`<br>`test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected[row-count]`<br>`test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected[config]`<br>`test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected[truth]`<br>`test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected[lock]` | PASS | Tampered identity, table hash, table registry, row count, config, ground truth and lock rejected. |
| RA2-T09 | `test_ra2_t09_jsonl_deleted_or_modified_after_verification[deleted]`<br>`test_ra2_t09_jsonl_deleted_or_modified_after_verification[modified]` | PASS | Deleted and modified JSONL rejected. |
| RA2-T10 | `test_ra2_t10_missing_parquet_preserves_previous_pointer` | PASS | Deleted Parquet rejected; previous pointer bytes unchanged. |
| RA2-T11 | `test_ra2_t11_corrupt_or_logically_changed_parquet_rejected[corrupt]`<br>`test_ra2_t11_corrupt_or_logically_changed_parquet_rejected[valid-different-data]` | PASS | Corrupt and valid-but-different Parquet rejected. |
| RA2-T12 | `test_ra2_t12_missing_or_corrupt_duckdb_rejected[missing]`<br>`test_ra2_t12_missing_or_corrupt_duckdb_rejected[corrupt]` | PASS | Missing and corrupt DuckDB rejected. |
| RA2-T13 | `test_ra2_t13_duckdb_rows_identity_and_published_views_rejected[changed-row]`<br>`test_ra2_t13_duckdb_rows_identity_and_published_views_rejected[dataset-id]`<br>`test_ra2_t13_duckdb_rows_identity_and_published_views_rejected[missing-view]`<br>`test_ra2_t13_duckdb_rows_identity_and_published_views_rejected[divergent-view]` | PASS | Changed row, wrong dataset_id, missing and divergent published view rejected. |
| RA2-T14 | `test_ra2_t14_existing_dataset_reuse_is_verified_and_never_overwritten[valid-reuse]`<br>`test_ra2_t14_existing_dataset_reuse_is_verified_and_never_overwritten[missing-existing-parquet]`<br>`test_ra2_t14_existing_dataset_reuse_is_verified_and_never_overwritten[corrupt-existing-duckdb]`<br>`test_ra2_t14_existing_dataset_reuse_is_verified_and_never_overwritten[missing-existing-view]` | PASS | Second run reuses a verified snapshot; missing Parquet, corrupt DuckDB and missing view rejected without repair. |
| RA2-T15 | `test_ra2_t15_partial_temp_copy_or_missing_storage_never_advances_pointer[partial-copy]`<br>`test_ra2_t15_partial_temp_copy_or_missing_storage_never_advances_pointer[storage-unavailable]` | PASS | Partial copy and unavailable storage (both injected) leave pointer unchanged; no temp directory left. |
| RA2-T16 | `test_ra2_t16_failed_reverify_invalidates_prior_pass_and_preserves_release[missing-parquet]`<br>`test_ra2_t16_failed_reverify_invalidates_prior_pass_and_preserves_release[malformed-jsonl]`<br>`test_ra2_t16_failed_reverify_invalidates_prior_pass_and_preserves_release[regeneration-error]` | PASS | Missing Parquet, malformed JSONL and regeneration exception leave no eligible PASS; published proof and pointer unchanged. |
| RA2-T17 | `test_ra2_t17_precommit_faults_never_advance_or_create_pointer[evidence-write-False]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[evidence-write-True]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[invalidation-write-False]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[invalidation-write-True]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[copy-False]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[copy-True]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[pointer-False]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[pointer-True]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[promotion-False]`<br>`test_ra2_t17_precommit_faults_never_advance_or_create_pointer[promotion-True]` | PASS | Injected report-write, invalidation-write, copy, promotion and pointer-replace faults, with and without prior release: pointer unchanged or absent. |
| RA2-T18 | `test_ra2_t18_postcommit_bookkeeping_failure_is_recoverable` | PASS | Injected manifest failure after pointer replace: committed=true raised, pointer valid, retry reconciles the same release. |
| RA2-T19 | `test_ra2_t19_cli_exit_codes_for_reject_verify_and_bad_config`<br>`test_ra2_t19_legacy_pointer_stays_readable_and_is_not_reported_as_verified` | PASS | Exit 1 rejected run (rejection injected), 0 verify on unpublished candidate, 3 unknown scenario/run_id, 2 legacy pointer. |
| RA2-T20 | `test_ra2_t20_retry_and_readonly_release_lineage_after_reverify` | PASS | Repair then re-verify passes; current release readable, including from a new process. |
| RA2-T21 | entire suite (108 tests) | PASS | All original r3 tests (incl. FT-023, FT-024, FT-028) and remediation tests; 0 skipped. |
| RA2-T22 | `test_ra2_t22_t23_t24_full_scenarios_repeat_and_consumer_views` | PASS | Five full scenarios at seed 42: 35 PASS checks each, published, frozen hashes and counts. |
| RA2-T23 | `test_ra2_t22_t23_t24_full_scenarios_repeat_and_consumer_views` | PASS | S00 repeated in a new process: same dataset/table/config/truth hashes, new run_id. |
| RA2-T24 | `test_ra2_t22_t23_t24_full_scenarios_repeat_and_consumer_views` | PASS | G1-17/G2-14 PASS; published views hash to the manifest; query changes neither database nor pointer. |

## Other evidence (ra2/)
- `scenarios/`: manifest, G1, G2 and resolved config per nominal run; `scenario-logs/` holds output and exit codes.
- `hash-comparison.json`: against retained r3 evidence and pre-change Replit runs.
- `published-view-queries.json`, `releases.json`, `legacy-release.*`.
- `fault-injection-records.tar.gz`: JSON manifests, reports and pointers left by the test run. Data assets and ground truth are omitted, and records reflect the state after tests restored injected faults where they do so. The assertions in the tests are the before/after proof.
- `python-version.txt`, `pip-check.txt`, `pip-freeze.txt`, `requirements-lock.sha256`.

## Choices and limits for the reviewer
- Verification also requires the resolved config to match the current scenario files; editing them makes a candidate ineligible.
- A release published before this change is still printed by `releases`, with exit 2 (LEGACY_UNBOUND). It is not treated as verified.
- Published lineage ignores `completed_at`, so a later re-verification does not invalidate an earlier release proof.
- A verification that completes with failing checks records the reasons in the gate reports; `verification.failure` is set only when verification could not complete.
- Re-verification removes the top-level G1.json/G2.json first; each attempt's reports are kept under `verification_attempts/`.
- Faults in T15, T17, T18 and T19 are injected. No power-loss or multi-writer testing. One writer is assumed.
- RF-01 and RF-02 remain open. No G3-G6, dashboard or CIE-VIS-001 work.
