"""服务配置。只引用密钥文件路径，配置对象中不出现密钥明文。"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 入口与时区
    public_origin: str = "http://localhost:8080"
    tz: str = "Asia/Shanghai"

    # 存储
    database_url: str = "postgresql+psycopg://atlas:atlas_dev_only@127.0.0.1:5440/atlas"
    artifact_root: str = "var/artifacts"

    # 会话与安全（M01 默认值）
    session_idle_seconds: int = 24 * 3600
    session_absolute_seconds: int = 7 * 24 * 3600
    reauth_window_seconds: int = 600
    rate_limit_max_failures: int = 5
    rate_limit_window_seconds: int = 15 * 60

    # 后续工单集成占位（脱敏展示用，W04/W06/W09 消费）
    spark_base_url: str = ""
    spark_model: str = ""
    kb_endpoint: str = ""
    executor_endpoint: str = ""

    log_level: str = "INFO"
