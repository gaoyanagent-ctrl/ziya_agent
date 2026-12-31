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

    # W04 模型网关（受信配置；密钥只以文件路径出现，配置中无明文）
    model_providers_config: str = "deploy/model-providers.json"
    model_routing_log_path: str = "var/model-routing-log.jsonl"
    # 真实搜索和测试夹具分开配置，缺省禁用外发。
    agent_search_url: str = ""
    agent_search_token_file: str = ""
    research_recordings_path: str = ""

    # W06 拾页知识源（密钥只以文件路径出现，配置中无明文；未配置 → 诚实拒绝）
    spark_base_url: str = ""
    spark_model: str = ""
    kb_endpoint: str = ""
    kb_token_file: str = ""
    executor_endpoint: str = ""

    log_level: str = "INFO"
