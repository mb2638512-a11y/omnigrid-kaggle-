"""Minimal approved OMNIGRID CPU smoke-test template."""
import json
from pathlib import Path

context_path = Path(__file__).resolve().parent / "omnigrid-job.json"
if not context_path.is_file():
    raise RuntimeError("OMNIGRID job context file is missing")
context = json.loads(context_path.read_text(encoding="utf-8"))

values = list(range(100000))
result = {
    "job_id": context["job_id"],
    "resource": context["resource"],
    "cpu_smoke_test": True,
    "items_processed": len(values),
    "checksum": sum(values),
    "parameter_keys": sorted((context.get("parameters") or {}).keys()),
}
output_dir = Path("/kaggle/working")
output_dir.mkdir(parents=True, exist_ok=True)
(output_dir / "omnigrid-result.json").write_text(
    json.dumps(result, indent=2), encoding="utf-8"
)
print(json.dumps(result, indent=2))
