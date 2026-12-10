"""Checkpoint-aware Kaggle reference template for OMNIGRID.

Replace run_one_step() and the JSON state with your model's real training step
and framework-native checkpoint serialization. Internet access is required
only because this template uses the signed private checkpoint endpoint.
"""
import json
import time
from pathlib import Path

from omnigrid_runtime import OmniGridRuntime

context_path = Path(__file__).resolve().parent / "omnigrid-job.json"
context = json.loads(context_path.read_text(encoding="utf-8"))
runtime = OmniGridRuntime(context_path)

working = Path("/kaggle/working")
working.mkdir(parents=True, exist_ok=True)
state_path = working / "omnigrid-training-state.json"

state = {"completed_steps": 0}
if runtime.restore_checkpoint(state_path):
    state = json.loads(state_path.read_text(encoding="utf-8"))


def save_state():
    state_path.write_text(json.dumps(state), encoding="utf-8")
    return state_path


def run_one_step(step_number: int):
    # Replace this placeholder with one bounded training/evaluation step.
    # Keep model state serializable in save_state()/restore_checkpoint().
    time.sleep(1)
    return step_number + 1


target_steps = int((context.get("parameters") or {}).get("target_steps", 100))
if target_steps < 1 or target_steps > 1000000:
    raise ValueError("target_steps must be between 1 and 1,000,000")

while state["completed_steps"] < target_steps:
    if runtime.should_stop():
        if not context.get("checkpointing_enabled"):
            raise RuntimeError("Session deadline reached but checkpointing is not enabled")
        runtime.prepare_continuation(save_state)
        print("OMNIGRID_SESSION_CHECKPOINTED")
        break

    state["completed_steps"] = run_one_step(state["completed_steps"])

    if runtime.should_checkpoint():
        runtime.checkpoint(save_state)

    if state["completed_steps"] >= target_steps:
        runtime.mark_completed()
        print("OMNIGRID_JOB_COMPLETED")
        break

print(json.dumps({
    "job_id": context["job_id"],
    "completed_steps": state["completed_steps"],
    "target_steps": target_steps,
    "remaining_runtime_minutes": runtime.remaining_runtime_minutes,
}))
