"""Subprocess entry point for G2: config on stdin, hashes on stdout."""
import json
import sys
import uuid

from .. import config
from ..orchestration.pipeline import compute

cfg = config.build(json.load(sys.stdin))
built = compute(cfg)
print(json.dumps({
    "run_id": f"RUN-{uuid.uuid4()}",
    "resolved_config": cfg.model_dump(mode="json"),
    **{k: built[k] for k in ("config_hash", "table_hashes", "dataset_id", "ground_truth_hash")},
}))
