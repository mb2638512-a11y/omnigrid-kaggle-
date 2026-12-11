from pydantic import BaseModel, Field

class HealthResponse(BaseModel):
    status: str
    service: str
    version: str

class KaggleDiagnostics(BaseModel):
    provider: str = "kaggle"
    cli_installed: bool
    credentials_configured: bool
    authenticated: bool | None = None
    cli_version: str | None = None
    capabilities: dict[str, str]
    message: str
