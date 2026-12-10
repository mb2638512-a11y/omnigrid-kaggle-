from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "OMNIGRID Kaggle API"
    environment: str = "development"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
app = FastAPI(title=settings.app_name, version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "omnigrid-api", "phase": "kaggle-foundation"}


@app.get("/api/v1/kaggle/status")
async def kaggle_status():
    # Deliberately reports configuration only. A real credential verification
    # adapter will be added after confirming the supported Kaggle API surface.
    import os

    configured = bool(os.getenv("KAGGLE_USERNAME") and os.getenv("KAGGLE_KEY"))
    return {
        "provider": "kaggle",
        "credential_configured": configured,
        "connection": "not_verified",
        "capabilities": {
            "account_diagnostics": "planned",
            "notebook_operations": "unverified",
            "session_lifecycle": "unverified",
            "quota_visibility": "unknown",
        },
        "message": "Configure server-side credentials; supported operations are being verified.",
    }
