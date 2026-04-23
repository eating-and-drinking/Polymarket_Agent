"""Settings 模块测试"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch


def test_default_settings():
    """测试默认配置"""
    # 清除缓存以获取新实例
    from backend.follower.core.settings import get_settings

    get_settings.cache_clear()

    settings = get_settings()

    assert settings.APP_NAME == "follower"
    assert settings.FOLLOWER_INSTANCE_ID is not None
    assert "follower-" in settings.FOLLOWER_INSTANCE_ID
    assert settings.FASTAPI_BASE_URL == "http://localhost:8000"
    assert settings.REDIS_URL == "redis://localhost:6379/0"
    assert settings.LOG_LEVEL == "INFO"


def test_env_override():
    """测试环境变量覆盖"""
    # 清除缓存
    from backend.follower.core.settings import get_settings

    get_settings.cache_clear()

    with patch.dict(
        os.environ,
        {
            "FOLLOWER_INSTANCE_ID": "test-instance-001",
            "FASTAPI_BASE_URL": "http://fastapi:8000",
            "REDIS_URL": "redis://redis:6379/1",
            "LOG_LEVEL": "DEBUG",
        },
    ):
        settings = get_settings()

        assert settings.FOLLOWER_INSTANCE_ID == "test-instance-001"
        assert settings.FASTAPI_BASE_URL == "http://fastapi:8000"
        assert settings.REDIS_URL == "redis://redis:6379/1"
        assert settings.LOG_LEVEL == "DEBUG"


def test_hyperliquid_defaults():
    """测试 Hyperliquid 默认配置"""
    from backend.follower.core.settings import get_settings

    get_settings.cache_clear()

    settings = get_settings()

    assert settings.HYPERLIQUID_WS_URL == "wss://api.hyperliquid.xyz/ws"
    assert settings.HYPERLIQUID_INFO_URL == "https://api.hyperliquid.xyz/info"


def test_binance_defaults():
    """测试 Binance 默认配置"""
    from backend.follower.core.settings import get_settings

    get_settings.cache_clear()

    settings = get_settings()

    assert settings.BINANCE_WS_URL == "wss://stream.binance.com:9443/ws"
    assert settings.BINANCE_INFO_URL == "https://api.binance.com"


def test_instance_id_format():
    """测试实例 ID 格式"""
    from backend.follower.core.settings import get_settings

    get_settings.cache_clear()

    settings = get_settings()

    # 应该包含 hostname 和 pid
    assert "-" in settings.FOLLOWER_INSTANCE_ID


def test_loads_env_from_follower_directory_not_process_cwd():
    """测试从 follower 目录加载 .env，而不是进程当前目录"""
    project_root = Path(__file__).resolve().parents[4]
    trading_root = project_root.parent
    env_path = project_root / "follower" / ".env"
    original_env = env_path.read_text(encoding="utf-8") if env_path.exists() else None
    sentinel_url = "http://env-from-follower-dir:8999"
    script = (
        "from backend.follower.core.settings import Settings; "
        "print(Settings().FASTAPI_BASE_URL)"
    )

    try:
        env_path.write_text(
            "FOLLOWER_API_KEY=test-follower-key\n"
            f"FASTAPI_BASE_URL={sentinel_url}\n",
            encoding="utf-8",
        )

        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=trading_root,
            env={"PYTHONPATH": str(trading_root)},
            capture_output=True,
            text=True,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == sentinel_url
    finally:
        if original_env is None:
            env_path.unlink(missing_ok=True)
        else:
            env_path.write_text(original_env, encoding="utf-8")


def test_singleton():
    """测试单例模式"""
    from backend.follower.core.settings import get_settings

    get_settings.cache_clear()

    settings1 = get_settings()
    settings2 = get_settings()

    assert settings1 is settings2
