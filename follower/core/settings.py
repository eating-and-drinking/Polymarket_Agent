"""核心配置"""

import os
import socket
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


FOLLOWER_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    """应用配置"""

    model_config = SettingsConfigDict(
        env_file=FOLLOWER_ENV_FILE,
        env_file_encoding="utf-8",
    )

    # 应用
    APP_NAME: str = "follower"
    DEBUG: bool = False

    # 实例ID (用于分布式锁标识)
    FOLLOWER_INSTANCE_ID: str = os.getenv(
        "FOLLOWER_INSTANCE_ID", f"follower-{socket.gethostname()}-{os.getpid()}"
    )

    # FastAPI 地址 (用于获取 KOL 列表)
    FASTAPI_BASE_URL: str = os.getenv("FASTAPI_BASE_URL", "http://localhost:8000")

    # Follower API 认证密钥 (必须与 FastAPI 配置一致)
    FOLLOWER_API_KEY: str = os.getenv(
        "FOLLOWER_API_KEY", "follower-secret-key-change-in-production"
    )

    # Redis
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_PASSWORD: str = os.getenv("REDIS_PASSWORD", "")
    REDIS_DB: int = int(os.getenv("REDIS_DB", "0"))

    @property
    def REDIS_URL(self) -> str:
        """按字段安全拼接 Redis URL，避免密码中的特殊字符破坏连接串"""
        redis_url_override = os.getenv("REDIS_URL", "")
        if redis_url_override:
            return redis_url_override
        if self.REDIS_PASSWORD:
            password = quote_plus(self.REDIS_PASSWORD)
            return f"redis://:{password}@{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    # Hyperliquid
    HYPERLIQUID_WS_URL: str = os.getenv("HYPERLIQUID_WS_URL", "wss://api.hyperliquid.xyz/ws")
    HYPERLIQUID_INFO_URL: str = os.getenv(
        "HYPERLIQUID_INFO_URL", "https://api.hyperliquid.xyz/info"
    )

    # Binance
    BINANCE_WS_URL: str = os.getenv("BINANCE_WS_URL", "wss://stream.binance.com:9443/ws")
    BINANCE_WS_TESTNET_URL: str = os.getenv(
        "BINANCE_WS_TESTNET_URL", "wss://fstream.binancefuture.com/ws"
    )
    # 现货 API
    BINANCE_INFO_URL: str = os.getenv("BINANCE_INFO_URL", "https://api.binance.com")
    # 期货 API (生产)
    BINANCE_FUTURES_INFO_URL: str = os.getenv(
        "BINANCE_FUTURES_INFO_URL", "https://fapi.binance.com"
    )
    # 期货 API (测试网)
    BINANCE_FUTURES_TESTNET_INFO_URL: str = os.getenv(
        "BINANCE_FUTURES_TESTNET_INFO_URL", "https://testnet.binancefuture.com"
    )

    # 统一代理设置 (所有外部 API 共用)
    # 是否使用代理 (false=直连，true=使用下面配置的代理)
    USE_PROXY: bool = os.getenv("USE_PROXY", "false").lower() == "true"
    HTTP_PROXY: str = os.getenv("HTTP_PROXY", "")
    HTTPS_PROXY: str = os.getenv("HTTPS_PROXY", "")

    # 日志
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    LOG_FILE: str = os.getenv("LOG_FILE", "")


@lru_cache
def get_settings() -> Settings:
    """获取配置单例"""
    return Settings()
