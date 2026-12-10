import pytest
from pydantic import ValidationError
from app.operator import OperatorPlan

def test_operator_plan_accepts_only_allowlisted_actions():
    plan = OperatorPlan.model_validate({
        "summary": "Queue is waiting for verified provider capacity.",
        "actions": [{"name": "inspect_quota", "reason": "Check fresh quota before placement.",
                     "requires_approval": False}],
        "risks": ["Kaggle quota is not a continuous compute guarantee."],
        "confidence": 0.9,
    })
    assert plan.actions[0].name == "inspect_quota"

def test_operator_plan_rejects_arbitrary_execution_action():
    with pytest.raises(ValidationError):
        OperatorPlan.model_validate({
            "summary": "Run a shell command.",
            "actions": [{"name": "run_shell", "reason": "Execute arbitrary code.",
                         "requires_approval": False}],
            "risks": [], "confidence": 0.2,
        })
