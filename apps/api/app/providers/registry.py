"""Provider factory registry.

Credentials are passed by the encrypted single-installation admin vault at request time.
This module deliberately does not persist secrets or accept them from job payloads.
"""
from __future__ import annotations

from typing import Any, Callable


class ProviderNotImplementedError(LookupError):
    pass


class ProviderRegistry:
    def __init__(self):
        self._factories: dict[str, Callable[..., Any]] = {}

    def register(self, provider_id: str, factory: Callable[..., Any]):
        if not provider_id or provider_id in self._factories:
            raise ValueError(f"Provider already registered or invalid: {provider_id}")
        self._factories[provider_id] = factory

    def available(self) -> list[str]:
        return sorted(self._factories)

    def create(self, provider_id: str, credentials: dict[str, Any], **options):
        factory = self._factories.get(provider_id)
        if factory is None:
            raise ProviderNotImplementedError(
                f"{provider_id} has no executable adapter registered yet."
            )
        if not isinstance(credentials, dict) or not credentials:
            raise ValueError("Credentials must come from the authenticated user's secret vault.")
        return factory(credentials=credentials, **options)


def build_default_registry() -> ProviderRegistry:
    from .aws_batch import AWSBatchProvider
    from .azure_ml import AzureMLProvider
    from .colab_enterprise import ColabEnterpriseProvider
    from .colab_mcp import ColabMCPProvider
    from .docker_engine import DockerEngineProvider
    from .huggingface import HuggingFaceJobsProvider
    from .kaggle_cli import KaggleCLIProvider
    from .lambda_cloud import LambdaCloudProvider
    from .modal import ModalSandboxProvider
    from .paperspace import PaperspaceProvider
    from .oci import OCIDataScienceProvider
    from .runpod import RunPodProvider
    from .vast_ai import VastAIProvider
    from .vertex_ai import VertexAIProvider

    registry = ProviderRegistry()
    registry.register(
        "azure_ml",
        lambda credentials, **opts: AzureMLProvider(
            access_token=credentials["access_token"],
            subscription_id=credentials["subscription_id"],
            resource_group=credentials["resource_group"],
            workspace_name=credentials["workspace_name"],
            region=credentials["region"], **opts
        ),
    )
    registry.register(
        "aws_batch",
        lambda credentials, **opts: AWSBatchProvider(
            region=credentials["region"],
            access_key_id=credentials.get("access_key_id"),
            secret_access_key=credentials.get("secret_access_key"),
            session_token=credentials.get("session_token"), **opts
        ),
    )
    registry.register(
        "docker",
        lambda credentials, **opts: DockerEngineProvider(
            docker_host=credentials.get("docker_host"),
            allowed_images=set(credentials.get("allowed_images", [])) or None,
            provider_id="docker", **opts
        ),
    )
    registry.register(
        "kaggle",
        lambda credentials, **opts: KaggleCLIProvider(
            api_token=credentials["api_token"], username=credentials["username"], **opts
        ),
    )
    registry.register(
        "lambda_cloud",
        lambda credentials, **opts: LambdaCloudProvider(
            api_key=credentials["api_key"], **opts
        ),
    )
    registry.register(
        "local_pc",
        lambda credentials, **opts: DockerEngineProvider(
            docker_host=credentials.get("docker_host"),
            allowed_images=set(credentials.get("allowed_images", [])) or None,
            provider_id="local_pc", **opts
        ),
    )
    registry.register(
        "ssh_vps",
        lambda credentials, **opts: DockerEngineProvider(
            docker_host=credentials["docker_host"],
            allowed_images=set(credentials.get("allowed_images", [])) or None,
            provider_id="ssh_vps", **opts
        ),
    )
    registry.register(
        "colab_enterprise",
        lambda credentials, **opts: ColabEnterpriseProvider(
            access_token=credentials["access_token"],
            project_id=credentials["project_id"], region=credentials["region"], **opts
        ),
    )
    registry.register(
        "google_colab",
        lambda credentials, **opts: ColabMCPProvider(
            access_token=credentials["access_token"], **opts
        ),
    )
    registry.register(
        "huggingface_jobs",
        lambda credentials, **opts: HuggingFaceJobsProvider(
            token=credentials["token"], namespace=credentials.get("namespace"), **opts
        ),
    )
    def make_oci(credentials, **opts):
        import oci

        compartment_id = credentials["compartment_id"]
        region = credentials.get("region")
        config = dict(credentials.get("config") or {})
        if region:
            config.setdefault("region", region)
        auth_mode = credentials.get("auth_mode", "api_key")
        if auth_mode == "instance_principal":
            signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        elif auth_mode == "resource_principal":
            signer = oci.auth.signers.get_resource_principals_signer()
        elif auth_mode == "api_key" and credentials.get("private_key_content"):
            signer = oci.signer.Signer(
                credentials["tenancy"], credentials["user"], credentials["fingerprint"],
                None, pass_phrase=credentials.get("pass_phrase"),
                private_key_content=credentials["private_key_content"],
            )
        elif auth_mode == "api_key" and config:
            signer = None
        else:
            raise ValueError("OCI requires API key config/private_key_content or instance/resource principal auth.")
        return OCIDataScienceProvider(
            config=config, compartment_id=compartment_id, signer=signer, **opts
        )

    registry.register("oci", make_oci)
    registry.register(
        "paperspace",
        lambda credentials, **opts: PaperspaceProvider(
            api_token=credentials["api_token"], **opts
        ),
    )
    registry.register(
        "modal",
        lambda credentials, **opts: ModalSandboxProvider(
            token_id=credentials["token_id"], token_secret=credentials["token_secret"],
            app_name=credentials.get("app_name", "omnigrid-compute"), **opts
        ),
    )
    registry.register(
        "runpod",
        lambda credentials, **opts: RunPodProvider(
            api_key=credentials["api_key"], **opts
        ),
    )
    registry.register(
        "vertex_ai",
        lambda credentials, **opts: VertexAIProvider(
            access_token=credentials["access_token"],
            project_id=credentials["project_id"], region=credentials["region"], **opts
        ),
    )
    registry.register(
        "vast_ai",
        lambda credentials, **opts: VastAIProvider(
            api_key=credentials["api_key"], **opts
        ),
    )
    return registry
