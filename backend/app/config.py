from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./twiggy.db"
    jwt_secret: str = "dev-twiggy-genie-secret-change-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7  # 7 days

    order_sim_step_seconds: int = 12
    confirmation_ttl_minutes: int = 5
    high_value_order_threshold: int = 2000
    delivery_fee_flat: int = 30

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    fastllm_api_key: str = ""
    fastllm_base_url: str = "https://api.fastllm.ai/v1"

    cors_origins: str = "http://localhost:3000"
    data_dir: str = str(Path(__file__).resolve().parents[2] / "data")

    @property
    def sqlalchemy_database_url(self) -> str:
        url = self.database_url
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+psycopg2://", 1)
        return url

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
