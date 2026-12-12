"""AWS Batch adapter using boto3 and account-scoped IAM credentials."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any

import boto3

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class AWSBatchProvider:
    name = "aws_batch"

    def __init__(self, region: str, access_key_id: str | None = None,
                 secret_access_key: str | None = None,
                 session_token: str | None = None, session: Any = None):
        if not region:
            raise ValueError("AWS region is required.")
        if session is None:
            session = boto3.Session(
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                aws_session_token=session_token,
                region_name=region,
            )
        self.session = session
        self.region = region
        self.batch = session.client("batch", region_name=region)
        self.logs = session.client("logs", region_name=region)
        self.service_quotas = session.client("service-quotas", region_name=region)

    async def capabilities(self):
        return {
            "api": "AWS Batch boto3",
            "jobs": ["submit", "list", "describe", "cancel", "terminate"],
            "queues": ["list", "describe"],
            "compute_environments": ["list", "describe"],
            "job_definitions": ["list", "describe"],
            "logs": "CloudWatch Logs using container logStreamName",
            "quotas": "AWS Service Quotas discovery",
            "billing": "Cost Explorer report if IAM permission is granted",
            "compute": "EC2/Fargate; GPU availability depends on compute environment and job definition",
        }

    async def list_job_queues(self):
        return await asyncio.to_thread(self.batch.describe_job_queues)

    async def list_compute_environments(self):
        return await asyncio.to_thread(self.batch.describe_compute_environments)

    async def list_job_definitions(self, status: str = "ACTIVE"):
        return await asyncio.to_thread(
            self.batch.describe_job_definitions, status=status
        )

    async def get_job_definition(self, job_definition: str):
        result = await asyncio.to_thread(
            self.batch.describe_job_definitions, jobDefinitions=[job_definition]
        )
        definitions = result.get("jobDefinitions", [])
        if not definitions:
            raise LookupError(f"AWS Batch job definition not found: {job_definition}")
        return definitions[0]

    async def list_service_quotas(self):
        return await asyncio.to_thread(
            self.service_quotas.list_service_quotas, ServiceCode="batch"
        )

    async def discover_capacity(self):
        # Batch queues expose configured compute environments, not guaranteed live GPU inventory.
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref=f"aws:{self.region}",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="AWS Service Quotas exposes regional service quotas, not a universal GPU-hour balance. Query list_service_quotas for numeric quota dimensions.",
        )

    @staticmethod
    def _require_budget(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit AWS paid-compute approval is required.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live cost estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("AWS estimated spend exceeds the approved budget.")

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        self._require_budget(
            payload.pop("paid_compute_approved", False),
            payload.pop("estimated_total_usd", None),
            workload.max_cost_usd,
        )
        job_queue = payload.pop("jobQueue", None)
        job_definition = payload.pop("jobDefinition", None)
        if not job_queue or not job_definition:
            raise ValueError("AWS Batch requires existing jobQueue and jobDefinition names/ARNs.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes is required.")
        allowed = {
            "jobName", "parameters", "containerOverrides", "nodeOverrides",
            "arrayProperties", "dependsOn", "retryStrategy", "tags",
            "propagateTags", "shareIdentifier", "schedulingPriorityOverride",
            "ecsPropertiesOverride", "eksPropertiesOverride",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported AWS Batch submit options: {sorted(unknown)}")
        job_name = payload.setdefault(
            "jobName", "og-" + re.sub(r"[^A-Za-z0-9_-]", "-", workload.job_id)[:120]
        )
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_name):
            raise ValueError("AWS Batch jobName must be 1-128 alphanumeric, dash or underscore characters.")
        retry = payload.get("retryStrategy", {})
        if retry and not 1 <= int(retry.get("attempts", 1)) <= 10:
            raise ValueError("AWS Batch retryStrategy.attempts must be between 1 and 10.")
        definition = await self.get_job_definition(job_definition)
        if "FARGATE" in definition.get("platformCapabilities", []):
            if workload.max_runtime_minutes > 14 * 24 * 60:
                raise ValueError("AWS Fargate Batch jobs must not exceed the 14-day job timeout limit.")
        payload["timeout"] = {"attemptDurationSeconds": workload.max_runtime_minutes * 60}
        response = await asyncio.to_thread(
            self.batch.submit_job, jobQueue=job_queue, jobDefinition=job_definition, **payload
        )
        return ExecutionRef(
            provider=self.name, execution_id=str(response["jobId"]),
            submitted_at=datetime.now(timezone.utc),
            metadata={"jobName": response.get("jobName"), "jobQueue": job_queue,
                      "jobDefinition": job_definition},
        )

    async def list_jobs(self, job_queue: str, status: str = "RUNNING"):
        return await asyncio.to_thread(
            self.batch.list_jobs, jobQueue=job_queue, jobStatus=status
        )

    async def get_job(self, execution_id: str):
        result = await asyncio.to_thread(self.batch.describe_jobs, jobs=[execution_id])
        jobs = result.get("jobs", [])
        if not jobs:
            raise LookupError(f"AWS Batch job not found: {execution_id}")
        return jobs[0]

    @staticmethod
    def _aws_timestamp(value):
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
        return value

    async def get_status(self, execution_id: str):
        job = await self.get_job(execution_id)
        return ExecutionStatus(
            execution_id=execution_id, state=str(job.get("status", "UNKNOWN")).lower(),
            started_at=self._aws_timestamp(job.get("startedAt")),
            finished_at=self._aws_timestamp(job.get("stoppedAt")),
            message=job.get("statusReason"),
        )

    async def get_logs(self, execution_id: str):
        job = await self.get_job(execution_id)
        container = job.get("container", {})
        stream = container.get("logStreamName")
        if not stream:
            attempts = job.get("attempts", [])
            for attempt in reversed(attempts):
                stream = attempt.get("container", {}).get("logStreamName")
                if stream:
                    break
        if not stream:
            return ""
        group = container.get("logConfiguration", {}).get("options", {}).get("awslogs-group")
        if not group:
            group = "/aws/batch/job"
        events = []
        token = None
        for _ in range(10):
            args = {"logGroupName": group, "logStreamName": stream, "startFromHead": True}
            if token:
                args["nextToken"] = token
            page = await asyncio.to_thread(self.logs.get_log_events, **args)
            events.extend(item.get("message", "") for item in page.get("events", []))
            next_token = page.get("nextForwardToken")
            if not next_token or next_token == token:
                break
            token = next_token
        return "\n".join(events)

    async def cancel(self, execution_id: str):
        job = await self.get_job(execution_id)
        state = job.get("status")
        if state in {"SUCCEEDED", "FAILED"}:
            return False
        if state in {"STARTING", "RUNNING"}:
            await asyncio.to_thread(
                self.batch.terminate_job, jobId=execution_id,
                reason="Cancelled by OMNIGRID user request",
            )
        else:
            await asyncio.to_thread(
                self.batch.cancel_job, jobId=execution_id,
                reason="Cancelled by OMNIGRID user request",
            )
        return True

    async def get_cost_report(self, start_date: str, end_date: str):
        ce = self.session.client("ce", region_name="us-east-1")
        return await asyncio.to_thread(
            ce.get_cost_and_usage,
            TimePeriod={"Start": start_date, "End": end_date},
            Granularity="DAILY", Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        )

    async def collect_outputs(self, execution_id: str):
        # Output location is workload/job-definition-specific (usually S3); no generic
        # artifact path is inferred. The scheduler should read explicit S3 output metadata.
        return []
