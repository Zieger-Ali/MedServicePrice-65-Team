import os
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # For asyncpg, the URL should start with postgresql+asyncpg://
    DATABASE_URL: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/medservice",
        validation_alias="DATABASE_URL"
    )
    
    USD_TO_KZT_RATE: float = Field(
        default=480.0,
        validation_alias="USD_TO_KZT_RATE"
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()
