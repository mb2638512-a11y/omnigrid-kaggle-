"""Minimal approved OMNIGRID GPU smoke-test template.

The control plane writes a JSON-only omnigrid-job.json beside this file.
No user-provided Python source is executed.
"""
import json
from pathlib import Path

context_path = Path(__file__).resolve().parent / "omnigrid-job.json"
if not context_path.is_file():
    raise RuntimeError("OMNIGRID job context file is missing")

context = json.loads(context_path.read_text(encoding="utf-8"))

gpu_available = False
gpu_name = None
try:
    import torch
    gpu_available = bool(torch.cuda.is_available())
    if gpu_available:
        gpu_name = torch.cuda.get_device_name(0)
except Exception as exc:
    gpu_error = str(exc)[:500]
else:
    gpu_error = None

result = {
    "job_id": context["job_id"],
    "resource": context["resource"],
    "gpu_available": gpu_available,
    "gpu_name": gpu_name,
    "gpu_error": gpu_error,
    "parameter_keys": sorted((context.get("parameters") or {}).keys()),
}

output_dir = Path("/kaggle/working")
output_dir.mkdir(parents=True, exist_ok=True)
(output_dir / "omnigrid-result.json").write_text(
    json.dumps(result, indent=2), encoding="utf-8"
)
print(json.dumps(result, indent=2))
