import json
from importlib import metadata

import pytest

from cie import consumption
from cie.orchestration.pipeline import DIRECT_DEPENDENCIES, lock_report


def lock(tmp_path, lines):
    path = tmp_path / "requirements.lock"
    path.write_text("\n".join(lines) + "\n")
    return path


def test_lock_mismatch_and_unpinned_detected(tmp_path):
    ok = f"numpy=={metadata.version('numpy')}"
    report = lock_report(lock(tmp_path, ["# comment", ok, "PyYAML==0.0.0", "pandas"]))
    assert not any(m.startswith("numpy") for m in report["mismatches"])
    assert any(m.startswith("PyYAML") for m in report["mismatches"])
    assert any(m.startswith("unparsed: pandas") for m in report["mismatches"])
    assert set(report["unpinned_direct"]) == set(DIRECT_DEPENDENCIES) - {"numpy", "PyYAML"}


def test_missing_lock_is_not_compliant(tmp_path):
    report = lock_report(tmp_path / "absent.lock")
    assert report["unpinned_direct"] == sorted(DIRECT_DEPENDENCIES)


def test_history_marks_only_current_release(tmp_path):
    published = tmp_path / "data" / "published"
    published.mkdir(parents=True)
    (published / "current_release.json").write_text(json.dumps({"run_id": "RUN-b"}))
    base = dict(scenario_id="S00", seed=42, started_at="x", publication_status="PUBLISHED")
    rows = consumption.run_history(tmp_path, [{"run_id": "RUN-a", **base}, {"run_id": "RUN-b", **base}])
    assert [r["is_current_release"] for r in rows] == [False, True]


def test_no_release_reads_nothing(tmp_path):
    assert consumption.read_published(tmp_path, "fact_transactions") == []
    with pytest.raises(ValueError):
        consumption.read_published(tmp_path, "ground_truth")
