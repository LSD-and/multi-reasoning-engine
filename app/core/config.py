"""全局配置：全部通过 DEBATE_ 前缀的环境变量或 .env 注入。"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="DEBATE_",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "AGON 多 AI 辩论引擎"
    env: str = "dev"

    # 默认 SQLite 单机可跑；compose 中覆盖为 PostgreSQL
    database_url: str = "sqlite+aiosqlite:///./data/debate.db"
    sql_echo: bool = False
    cors_origins: str = "*"

    default_provider: str = "mock"
    max_rounds_default: int = 2
    max_rounds_limit: int = 5
    convergence_threshold: float = 0.95

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout: float = 60.0
    llm_max_tokens: int = 16384

    sse_poll_interval: float = 0.35
    # 运行超过该秒数没有任何心跳，才判定为残留任务（支持多副本重启）
    stale_run_seconds: int = 300

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url.strip() and self.llm_model.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
