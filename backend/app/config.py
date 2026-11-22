
try:
    from pydantic_settings import BaseSettings, SettingsConfigDict  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    from pydantic import BaseSettings  # type: ignore[import-not-found]

    class SettingsConfigDict(dict):
        pass


class Settings(BaseSettings):
    if "model_config" in BaseSettings.__dict__:
        model_config = SettingsConfigDict(
            env_file=".env",
            extra="ignore",
        )
    else:
        class Config:
            env_file = ".env"
            extra = "ignore"

    database_url: str
    storage_path: str = "./data"
    debug: bool = True

    # Only needed by app/fetchers/copernicus.py
    # (not wired to any endpoint yet)
    copernicus_client_id: str | None = None
    copernicus_client_secret: str | None = None
    copernicus_s3_access_key: str | None = None
    copernicus_s3_secret_key: str | None = None


settings = Settings()
