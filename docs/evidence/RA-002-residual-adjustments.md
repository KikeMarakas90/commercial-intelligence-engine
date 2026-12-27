# CIE-RA-002 — CIE-RVS-003 residual adjustments

Date: 2026-12-27 (Mexico City). Parent: dc0d6db30ae884c8e8ad4f9d3da762845fede13d.
Scope: only F01–F05 from CIE-RVS-003; implementation/self-test, not independent closure or certification. No merge to main. CIE-VIS-001 remains frozen.

## Implementation and test mapping

| RVS finding | Implementation | Regression coverage |
|---|---|---|
| F01 | No cleanup after successful atomic pointer rename; error classification after commit and repeated reconciliation share the typed bookkeeping handler. Recover using immutable verified pointer lineage rather than latest candidate proof. | test_f01_no_fallible_cleanup_after_pointer_commit; test_f01_repeated_bookkeeping_failure_is_still_postcommit; existing T17/T18/FT-024 |
| F02 | Revoke existing current G1/G2 report aliases before manifest invalidation. These aliases are already mandatory at eligibility; historical report files remain untouched. If invalidation fails, attempt to persist FAILED diagnostics. If both manifest writes fail but aliases were removed, a new process cannot publish old PASS. If alias removal fails, persist FAILED manifest. | test_f02_failed_invalidation_disqualifies_old_attempt (transient and all-manifest-writes failure, actual fresh process); test_f02_alias_revocation_failure_still_disqualifies_manifest; existing T16/T17/T20 |
| F03 | Preserve original generation runtime; record current verification-runtime version check on attempt, bind into both fingerprinted reports; check G2-15 generation AND verification and recheck actual runtime before a new publication. Fresh regeneration retains the verifier's dependency path. Legacy reports without per-attempt runtime require a fresh verify for new publication; bound historical pointers can still be read. | test_f03_fresh_runtime_is_bound_and_mismatch_blocks_publish; test_f03_historical_pointer_not_rebound_to_later_failed_runtime; additional real separate-process trial below |
| F04 | Use existing TABLES kinds, Arrow writer type map and DuckDB schema types; exact field names and types including precision/scale in Parquet, canonical DuckDB and published views; no data contract/hash change. | test_f04_same_values_different_precision_rejected (3 variants) |
| F05 | Use existing G2 annotation rules (IDR-001 D03), existing FIXTURE_VERSION and actual scenario interventions; strict per-check scope/type/version equality. For historical release use hash-bound resolved config rather than current scenario or report claims. | test_f05_existing_g2_metadata_contract (7 variants); test_f05_invalid_metadata_cannot_publish_even_with_matching_fingerprint; existing T01 and full-scenario tests |

The original test helper had generic G2 metadata for every check. It now constructs exact metadata from the existing annotation contract; no assertion coverage removed. New negative tests deliberately mutate metadata and expected scopes.

## Execution evidence

Source: 41 execution-relevant files retrieved from pinned GitHub parent. All 41 local original blob SHA-1 values checked against the remote recursive tree (zero mismatches). Changes tested in a separate local copy. Python 3.12.16; exact 45 pins from unchanged requirements.lock installed in isolated dependency target; DuckDB 2.0.1, PyArrow 26.0.1. Neither Replit service nor production assets touched.

Reproduce in installed environment:
```bash
python -m pip install -r requirements.lock
python -m pip install -e . --no-deps
python -m pytest -q tests/integration/test_ra2_residuals.py
python -m pytest -q
```

Focused suite (18 tests): 18 passed in 23.67 s.
Full suite: 126 passed, 0 failed, 0 skipped, 190.64 s (JUnit XML verified)..

### Actual mismatched interpreter trial (F03)

A valid reduced-config S00 candidate (30 customers, through 2023-03-31) was generated under exact lock. A second real process ran the same source with an independently installed audit environment: NumPy 2.3.5, pandas 2.2.3, PyArrow 25.0.1, Pydantic 2.13.4, PyYAML 6.0.3, no Streamlit. No mocked lock check or storage. Observed:
- Direct publication with original PASS attempt in mismatched environment: EVIDENCE rejection.
- Fresh verify: G2-15 FAIL, 28 version/package mismatches, G2 FAIL.
- Publication after mismatched verify: rejected; no current pointer.
- Restore exact lock, fresh verify: G2-15 PASS, PUBLISHED; generation runtime unchanged.
- Reduced-config data identity DS-dbe80d7c302492ccd65ccaa46b6f757368d00fb400422495750ad6546e23694d. This is not the full scenario regression oracle.

## Bounded operating assumptions

One writer, no concurrent/out-of-band asset mutation, no distributed or power-loss durability guarantee. If all relevant storage mutations (alias revocation and manifest writes) fail simultaneously, no application can guarantee durable revocation; the operation raises explicit EvidenceWriteError, and operations must require a fresh successful verify after storage recovery before retry. Prior immutable published proof is not invalidated merely by candidate reverification. Existing releases without per-attempt runtime remain readable as historical records, not retroactively upgraded; fresh publication requires new attempt evidence. Exact version checking is not RF-02 artifact-hash certification. RF-01 and RF-02 remain outside scope.

No new business definitions, gates G3–G6, scenario configs, canonical schemas, hash algorithms, dependency lock, generator, dashboard or consumption code were modified. Independent RVS closure remains pending.

## Tested changed code and test SHA-256

| Path | SHA-256 |
|---|---|
| `src/cie/orchestration/pipeline.py` | `d81810e8abade264cd2df94fe934a1131b20249941053051be3e0635c0c16a09` |
| `src/cie/orchestration/publication.py` | `a292a95f5a7f16d5122d4c2f4eb8820ec3ca81cf1537e3e46efd0def7353e7d9` |
| `src/cie/storage/duckdb.py` | `1e174d236c1c9b995c33e6992abb968adc5b5a3f86865fdfba6b99f78dc3a814` |
| `src/cie/validation/foundation.py` | `1f3753484c964313f20f3d5041f04a524995717bfe31f808b3d1cf0dbe327919` |
| `tests/integration/test_ra2_acceptance.py` | `d0d0a342a8834cda211b031deac3278b61dc9f32f5e850c397c38ce2422ce1e2` |
| `tests/integration/test_ra2_residuals.py` | `9e7f66d223bb68d9a14f39e5342013a47079813d7b84e301a054d8a29e8d3376` |

## Full-scale nominal evidence (seed 42)

| Scenario | Rows | Dataset SHA-256 | G1/G2 | Publication |
|---|---:|---|---|---|
| S00 | 20785 | `c3a3401129bedb30e445e404779799266a861fc97eff9128a122affe474e6cf1` | 20/15 PASS | PUBLISHED |
| S01 | 20785 | `7951f81b7c41351b897928f73204d18f8e88d508e7c77bbbddf10196c1f0a7bc` | 20/15 PASS | PUBLISHED |
| S02 | 19544 | `a6fa5a05f504a7b022305777da244bdd7e0c9e464012f6ad61a3000a3122df4d` | 20/15 PASS | PUBLISHED |
| S03 | 20785 | `805497c7248919712176ca9a28604bad9bb85e4f2573e85b2eeb95580c86cd3d` | 20/15 PASS | PUBLISHED |
| S08-A | 21437 | `4f52454eee6691fcc8d740771c145ea5d2dfd54576ea49a654216c4381614e33` | 20/15 PASS | PUBLISHED |
| S00 | 20785 | `c3a3401129bedb30e445e404779799266a861fc97eff9128a122affe474e6cf1` | 20/15 PASS | PUBLISHED |

All six runs matched the archived r3 table/config/ground-truth hashes and counts, and all 12 report fingerprints and 210 check statuses were verified directly. G1-17/G2-14 PASS on every run. The repeated S00 run had a distinct run_id and identical dataset identity.

Full test output:

```text
........................................................................ [ 57%]
......................................................                   [100%]
126 passed in 190.64s (0:03:10)
```
