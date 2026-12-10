from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "OMNIGRID Kaggle API"
    environment: str = Field(default="development", validation_alias="OMNIGRID_ENV")
    api_access_token: str | None = Field(default=None, validation_alias="OMNIGRID_API_ACCESS_TOKEN")
    database_url: str | None = Field(default=None, validation_alias="DATABASE_URL")
    database_path: str = Field(default="./data/omnigrid.sqlite3", validation_alias="DATABASE_PATH")
    kaggle_cli_path: str = "kaggle"
    kaggle_command_timeout_seconds: int = 45
    kaggle_api_token: str | None = None
    kaggle_username: str | None = None
    kaggle_key: str | None = None
    cors_origins: str = "http://localhost:3000"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]


settings = Settings()
