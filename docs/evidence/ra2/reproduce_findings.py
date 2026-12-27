"""Usage: repro.py <source tree>. Reproduces RVS F01-F03 with real DuckDB/Parquet."""
import json, shutil, sys, tempfile, inspect
from pathlib import Path
tree=Path(sys.argv[1]).resolve(); sys.path.insert(0,str(tree/'src'))
from cie.orchestration.pipeline import FoundationPipeline
from cie.validation import foundation
def setup():
    root=Path(tempfile.mkdtemp()); shutil.copytree(tree/'config',root/'config')
    d=root/'config/defaults.yaml'; d.write_text(d.read_text().replace('customers: 500','customers: 30').replace('"2025-12-31"','"2023-03-31"'))
    pipe=FoundationPipeline(root,root/'config'); return pipe, pipe.run('S00',42,publish=False)
def attempt(fn):
    try: return {"returned": str(fn())[:160]}
    except Exception as e: return {"raised": type(e).__name__, "message": str(e)[:200]}
out={}
pipe,r=setup(); (pipe.root/'data/staging'/r/'dim_product.parquet').unlink()
o=attempt(lambda: "release " + pipe.publish(r)["release_id"])
o["pointer_created"]=(pipe.root/'data/published/current_release.json').exists(); out["F01_publish_with_missing_parquet"]=o
needs_gate='gate' in inspect.signature(foundation.gate_status).parameters
out["F02_empty_check_map"]=attempt(lambda: foundation.gate_status({},'G1') if needs_gate else foundation.gate_status({}))
partial={"G1-01":{"status":"PASS","violations":0}}
out["F02_partial_check_map"]=attempt(lambda: foundation.gate_status(partial,'G1') if needs_gate else foundation.gate_status(partial))
pipe,r=setup(); p=pipe.manifest_path(r); m=json.loads(p.read_text()); del m["validation"]["G1"]; p.write_text(json.dumps(m))
out["F02_publish_with_missing_gate"]=attempt(lambda: pipe.publish(r))
pipe,r=setup(); (pipe.root/'data/staging'/r/'dim_product.parquet').unlink()
o=attempt(lambda: {g: foundation_status for g,foundation_status in (("verify","completed"),)} if pipe.verify(r) else None)
m=json.loads(pipe.manifest_path(r).read_text()); o["stored_validation_afterwards"]={g:m["validation"][g] for g in ("G1","G2")}
out["F03_reverify_with_missing_parquet"]=o
print(json.dumps(out,indent=2))
