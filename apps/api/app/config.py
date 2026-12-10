from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "OMNIGRID Kaggle API"
    environment: str = Field(default="development", validation_alias="OMNIGRID_ENV")
    api_access_token: str | None = Field(default=None, validation_alias="OMNIGRID_API_ACCESS_TOKEN")
    database_url: str | None = Field(default=None, validation_alias="DATABASE_URL")
    database_path: str = Field(default="./data/omnigrid.sqlite3", validation_alias="DATABASE_PATH")
    llm_base_url: str | None = Field(default=None, validation_alias="OMNIGRID_LLM_BASE_URL")
    llm_model: str | None = Field(default=None, validation_alias="OMNIGRID_LLM_MODEL")
    llm_api_key: str | None = Field(default=None, validation_alias="OMNIGRID_LLM_API_KEY")
    llm_timeout_seconds: int = Field(default=90, ge=5, le=600, validation_alias="OMNIGRID_LLM_TIMEOUT_SECONDS")
    kaggle_cli_path: str = "kaggle"
    kaggle_command_timeout_seconds: int = 45
    kaggle_dispatch_enabled: bool = Field(default=False, validation_alias="OMNIGRID_KAGGLE_DISPATCH_ENABLED")
    kaggle_auto_dispatch_enabled: bool = Field(default=False, validation_alias="OMNIGRID_KAGGLE_AUTO_DISPATCH_ENABLED")
    kaggle_cpu_template_id: str | None = Field(default=None, validation_alias="KAGGLE_CPU_TEMPLATE_ID")
    kaggle_gpu_template_id: str | None = Field(default=None, validation_alias="KAGGLE_GPU_TEMPLATE_ID")
    kaggle_tpu_template_id: str | None = Field(default=None, validation_alias="KAGGLE_TPU_TEMPLATE_ID")
    kaggle_checkpointing_enabled: bool = Field(default=False, validation_alias="OMNIGRID_KAGGLE_CHECKPOINTING_ENABLED")
    kaggle_checkpoint_interval_seconds: int = Field(default=300, validation_alias="KAGGLE_CHECKPOINT_INTERVAL_SECONDS")
    kaggle_checkpoint_upload_ttl_seconds: int = Field(default=86400, validation_alias="KAGGLE_CHECKPOINT_UPLOAD_TTL_SECONDS")
    kaggle_kernel_template_root: str | None = Field(default=None, validation_alias="KAGGLE_KERNEL_TEMPLATE_ROOT")
    kaggle_kernel_owner: str | None = Field(default=None, validation_alias="KAGGLE_KERNEL_OWNER")
    kaggle_gpu_accelerator: str | None = Field(default=None, validation_alias="KAGGLE_GPU_ACCELERATOR")
    kaggle_tpu_accelerator: str | None = Field(default=None, validation_alias="KAGGLE_TPU_ACCELERATOR")
    kaggle_max_cpu_gpu_minutes: int = Field(default=720, validation_alias="KAGGLE_MAX_CPU_GPU_MINUTES")
    kaggle_max_tpu_minutes: int = Field(default=540, validation_alias="KAGGLE_MAX_TPU_MINUTES")
    artifact_s3_endpoint_url: str | None = Field(default=None, validation_alias="OMNIGRID_ARTIFACT_ENDPOINT_URL")
    artifact_public_endpoint_url: str | None = Field(default=None, validation_alias="OMNIGRID_ARTIFACT_PUBLIC_ENDPOINT_URL")
    artifact_s3_access_key: str | None = Field(default=None, validation_alias="OMNIGRID_ARTIFACT_ACCESS_KEY")
    artifact_s3_secret_key: str | None = Field(default=None, validation_alias="OMNIGRID_ARTIFACT_SECRET_KEY")
    artifact_s3_bucket: str = Field(default="omnigrid-artifacts", validation_alias="OMNIGRID_ARTIFACT_BUCKET")
    artifact_s3_region: str = Field(default="us-east-1", validation_alias="OMNIGRID_ARTIFACT_REGION")
    artifact_max_file_bytes: int = Field(default=536870912, validation_alias="OMNIGRID_ARTIFACT_MAX_FILE_BYTES")
    kaggle_api_token: str | None = None
    kaggle_username: str | None = None
    kaggle_key: str | None = None
    cors_origins: str = "http://localhost:3000"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]


settings = Settings()
