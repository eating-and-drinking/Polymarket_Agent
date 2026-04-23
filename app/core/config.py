"""
核心配置模块

按功能模块分组管理应用配置，所有配置项均在代码中实际使用。
配置值优先从环境变量读取，未设置则使用默认值。
"""

from typing import List
from urllib.parse import quote_plus

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """
    应用主配置类
    所有配置项按功能模块分组，并在代码中实际使用。
    """

    # ========== 应用基础配置 ==========
    """应用名称，用于标识和日志"""
    APP_NAME: str = "王者归来"

    """应用版本号，用于API响应"""
    APP_VERSION: str = "1.0.0"

    """调试模式：True 开发环境，False 生产环境"""
    DEBUG: bool = True

    """日志级别：DEBUG, INFO, WARNING, ERROR"""
    LOG_LEVEL: str = "INFO"

    """运行环境：development, staging, production"""
    ENVIRONMENT: str = "development"

    """服务器监听地址"""
    HOST: str = "0.0.0.0"

    """服务器监听端口"""
    PORT: int = 8000

    """前端 URL，用于 CORS 配置"""
    FRONTEND_URL: str = "http://localhost:3001"

    # ========== PostgreSQL 数据库配置 ==========
    """数据库名称"""
    POSTGRES_DB: str = "binance_trading"

    """数据库用户名"""
    POSTGRES_USER: str = "postgres"

    """数据库密码"""
    POSTGRES_PASSWORD: str = "postgres"

    """数据库主机地址"""
    POSTGRES_HOST: str = "localhost"

    """数据库端口"""
    POSTGRES_PORT: int = 5432

    # ========== Redis 缓存配置 ==========
    """Redis 主机地址"""
    REDIS_HOST: str = "localhost"

    """Redis 端口"""
    REDIS_PORT: int = 6379

    """Redis 密码（空字符串表示无密码）"""
    REDIS_PASSWORD: str = ""

    """Redis 数据库编号"""
    REDIS_DB: int = 0

    """Kelly smart/leaderboard 定时刷新间隔（秒），默认 3 小时"""
    KELLY_SMART_REFRESH_SECONDS: int = 3 * 60 * 60

    """Kelly -> UK execution 内部服务基地址"""
    KELLY_UK_EXECUTION_BASE_URL: str = ""

    """Kelly -> UK execution 内部 API key"""
    KELLY_UK_EXECUTION_API_KEY: str = ""

    """UK -> Kelly callback 内部 API key"""
    KELLY_UK_CALLBACK_API_KEY: str = ""

    # ========== JWT 认证配置 ==========
    """JWT 签名密钥，必须至少 32 字符（生产环境必须修改）"""
    SECRET_KEY: str

    """JWT 加密算法"""
    ALGORITHM: str = "HS256"

    """访问令牌过期时间（分钟），默认 30 天"""
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 43200

    """每个用户最大活跃会话数"""
    MAX_ACTIVE_SESSIONS_PER_USER: int = 2

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v):
        """验证 SECRET_KEY 长度"""
        if len(v) < 32:
            raise ValueError("SECRET_KEY 长度必须至少 32 个字符")
        return v

    # ========== 币安 API 配置 ==========
    """币安期货 API 主网地址"""
    BINANCE_API_BASE_URL: str = "https://fapi.binance.com"

    """币安期货 API 测试网地址"""
    BINANCE_TESTNET_URL: str = "https://testnet.binancefuture.com"

    """币安 WebSocket 主网地址"""
    BINANCE_WS_BASE_URL: str = "wss://fstream.binance.com"

    """币安 WebSocket 测试网地址"""
    BINANCE_TESTNET_WS_URL: str = "wss://testnet.binancefuture.com/ws-fapi/v1"

    """默认监控的交易对"""
    DEFAULT_SYMBOL: str = "OGUSDT"

    # ========== 币安监控服务配置 ==========
    """币安监控服务是否使用测试网（True=测试网，False=生产网）"""
    BINANCE_MONITOR_TESTNET: bool = False

    """币安监控 WebSocket 端点（生产网）"""
    BINANCE_MONITOR_WS_URL: str = "wss://fstream.binance.com/ws"

    """币安监控 WebSocket 端点（测试网）"""
    BINANCE_MONITOR_WS_TESTNET_URL: str = "wss://fstream.binancefuture.com/ws"

    """币安监控 REST API 端点（生产网）"""
    BINANCE_MONITOR_REST_URL: str = "https://fapi.binance.com"

    """币安监控 REST API 端点（测试网）"""
    BINANCE_MONITOR_REST_TESTNET_URL: str = "https://testnet.binancefuture.com"

    """币安 Spot 监控 WebSocket 端点（生产网）"""
    BINANCE_MONITOR_SPOT_WS_URL: str = "wss://stream.binance.com:9443/ws"

    """币安 Spot 监控 WebSocket 端点（测试网）"""
    BINANCE_MONITOR_SPOT_WS_TESTNET_URL: str = "wss://testnet.binance.vision/ws"

    """币安 Spot 监控 REST API 端点（生产网）"""
    BINANCE_MONITOR_SPOT_REST_URL: str = "https://api.binance.com"

    """币安 Spot 监控 REST API 端点（测试网）"""
    BINANCE_MONITOR_SPOT_REST_TESTNET_URL: str = "https://testnet.binance.vision"

    """币安监控 listenKey 有效期（秒）"""
    BINANCE_MONITOR_LISTENKEY_VALIDITY: int = 3600

    """币安监控心跳间隔（秒）"""
    BINANCE_MONITOR_HEARTBEAT_INTERVAL: int = 60

    """币安监控 PONG 超时时间（秒），服务器每3分钟ping，需在10分钟内回复"""
    BINANCE_MONITOR_PONG_TIMEOUT: int = 600

    """币安监控 Ping 间隔（秒），每30秒发送一次ping保持连接"""
    BINANCE_MONITOR_PING_INTERVAL: int = 30

    """币安监控重连延迟配置（秒）"""
    BINANCE_MONITOR_RECONNECT_DELAYS: str = "5,10,20,40,60"

    # ========== 加密配置 ==========
    """加密服务主密钥，用于加密用户的 API 密钥等敏感数据"""
    ENCRYPTION_KEY: str = "default_encryption_key_change_in_production"

    # ========== 邮件服务配置 ==========
    """是否启用邮件发送（False=仅日志输出）"""
    EMAIL_ENABLED: bool = False

    """SMTP 服务器地址"""
    EMAIL_SMTP_HOST: str = "smtp.gmail.com"

    """SMTP 服务器端口"""
    EMAIL_SMTP_PORT: int = 587

    """SMTP 用户名"""
    EMAIL_SMTP_USER: str = ""

    """SMTP 密码"""
    EMAIL_SMTP_PASSWORD: str = ""

    """发件人邮箱"""
    EMAIL_FROM_EMAIL: str = "noreply@example.com"

    """发件人名称"""
    EMAIL_FROM_NAME: str = "王者归来"

    """是否使用 TLS"""
    EMAIL_USE_TLS: bool = True

    # ========== Coinift（币印）配置 ==========
    """币印功能开关"""
    COINIFT_ENABLED: bool = True

    """币印登录邮箱"""
    COINIFT_EMAIL: str = ""

    """币印登录密码"""
    COINIFT_PASSWORD: str = ""

    """币印 Cookie 缓存天数（过期前刷新）"""
    COINIFT_COOKIE_CACHE_DAYS: int = 6

    # ========== CORS 跨域配置 ==========
    """允许的跨域来源列表，生产环境应限制具体域名"""
    CORS_ORIGINS: List[str] = ["*"]

    # ========== 头像上传配置 ==========
    """头像上传目录"""
    AVATAR_UPLOAD_DIR: str = "uploads/avatars"

    """头像最大文件大小（字节），默认 5MB"""
    AVATAR_MAX_SIZE: int = 5 * 1024 * 1024

    """允许的头像文件类型"""
    AVATAR_ALLOWED_TYPES: set = {"image/jpeg", "image/png", "image/webp"}

    # ========== 错误报警配置 ==========
    """错误报警收件人邮箱（为空则不发送报警，多个邮箱用逗号分隔）"""
    ALERT_EMAIL: str = ""

    """同一错误报警冷却时间（秒），防止频繁发送"""
    ALERT_COOLDOWN_SECONDS: int = 300

    # ========== Faster100x API 配置 ==========
    """wallet_analysis API token，逗号分隔，用于历史战绩懒加载轮换"""
    FASTER100X_API_TOKENS: str = ""

    # ========== 日志配置 ==========
    """日志文件路径"""
    LOG_FILE_PATH: str = "logs/app.log"

    """单个日志文件最大大小"""
    LOG_MAX_SIZE: str = "10MB"

    """保留的日志文件数量"""
    LOG_BACKUP_COUNT: int = 3

    # ========== Follower 服务配置 ==========
    """Follower 服务 API 密钥，用于服务间认证"""
    FOLLOWER_API_KEY: str = "follower-secret-key-change-in-production"

    # ========== 会员配置 ==========
    """会员标准版价格（整数 USDT）"""
    PREMIUM_STANDARD_PRICE: int = 31

    """会员高级版价格（整数 USDT）"""
    PREMIUM_ADVANCED_PRICE: int = 168

    # ========== Privy 配置 ==========
    """Privy 应用 ID"""
    PRIVY_APP_ID: str = ""

    """Privy 应用 Secret"""
    PRIVY_APP_SECRET: str = ""

    """Privy API 基础地址"""
    PRIVY_API_BASE_URL: str = "https://api.privy.io"

    """Privy JWKS 地址，用于校验前端 access token；为空时按 APP_ID 自动拼接"""
    PRIVY_JWKS_URL: str = ""

    """Privy 授权签名使用的 key ID（当前流程预留，可先留空）"""
    PRIVY_AUTHORIZATION_KEY_ID: str = ""

    """Privy 授权签名使用的私钥"""
    PRIVY_AUTHORIZATION_PRIVATE_KEY: str = ""

    """Privy Session Signer 标识（前端授权和后端校验都会用到）"""
    PRIVY_SESSION_SIGNER_ID: str = ""

    # ========== Kelly Onboarding 配置 ==========
    """是否启用 Kelly onboarding 后台 worker"""
    KELLY_ONBOARDING_ENABLED: bool = True

    """Kelly onboarding 轮询间隔（秒），当前用于 worker 节奏配置"""
    KELLY_ONBOARDING_POLL_INTERVAL_SECONDS: int = 10

    """Kelly onboarding 重试间隔（秒）"""
    KELLY_ONBOARDING_RETRY_INTERVAL_SECONDS: int = 30

    # ========== Kelly Agent 配置 ==========
    """Kelly Agent 使用的模型提供商"""
    KELLY_AGENT_PROVIDER: str = "anthropic"

    """Kelly Agent API Key；为空表示未配置"""
    KELLY_AGENT_API_KEY: str = ""

    """Kelly Agent 自定义 Base URL；为空表示使用 SDK 默认值"""
    KELLY_AGENT_BASE_URL: str = ""

    """Kelly Agent 默认模型名"""
    KELLY_AGENT_MODEL: str = "claude-opus-4-6"

    """Kelly Agent 单次回复最大 token 数"""
    KELLY_AGENT_MAX_TOKENS: int = 1200

    """Kelly Agent 工作区根目录；为空时自动推断"""
    KELLY_AGENT_WORKSPACE_ROOT: str = ""

    """开发模式跳过 Kelly Agent 认证（仅本地调试用，生产环境必须为 False）"""
    KELLY_AGENT_DEV_BYPASS_AUTH: bool = False
    # ========== Kelly Telegram 通知配置 ==========
    """Kelly Telegram bot token；为空时 Telegram 投递会失败并进入失败/重试链路"""
    KELLY_TELEGRAM_BOT_TOKEN: str = ""

    """Kelly Telegram Bot API 基础地址"""
    KELLY_TELEGRAM_API_BASE_URL: str = "https://api.telegram.org"

    """Kelly Telegram 通知请求超时（秒）"""
    KELLY_TELEGRAM_TIMEOUT_SECONDS: float = 10.0

    """是否启用 Kelly 通知投递后台 worker"""
    KELLY_NOTIFICATION_WORKER_ENABLED: bool = True

    """Kelly 通知投递 worker 轮询间隔（秒）"""
    KELLY_NOTIFICATION_POLL_INTERVAL_SECONDS: int = 15

    """Kelly 通知投递 worker 每轮处理的最大 delivery 数量"""
    KELLY_NOTIFICATION_BATCH_SIZE: int = 50

    # ========== Hyperliquid 资金钱包配置 ==========
    """Builder 地址"""
    HYPERLIQUID_BUILDER_ADDRESS: str = ""

    """Builder Fee 费率，单位百分比，0.05 表示 0.05%"""
    HYPERLIQUID_BUILDER_FEE_RATE: float

    """Hyperliquid 推荐码"""
    HYPERLIQUID_REFERRAL_CODE: str = ""

    """Arbitrum 到 Hyperliquid 的桥接地址"""
    HYPERLIQUID_BRIDGE_ADDRESS: str = ""

    """Arbitrum 主网 RPC 地址"""
    ARBITRUM_RPC_URL: str = "https://arb1.arbitrum.io/rpc"

    """Arbitrum Sepolia RPC 地址"""
    ARBITRUM_SEPOLIA_RPC_URL: str = "https://sepolia-rollup.arbitrum.io/rpc"

    """Arbitrum 主网 USDC 合约地址"""
    USDC_CONTRACT_ADDRESS: str = "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"

    """Arbitrum Sepolia USDC 合约地址"""
    USDC_SEPOLIA_ADDRESS: str = "0x75faf114eafb1BDbe2F0316DF893fd58CE46AA4d"

    """Agent 钱包私钥加密密钥"""
    AGENT_WALLET_ENCRYPTION_KEY: str = ""

    """是否使用测试网配置"""
    USE_TESTNET: bool = False

    @model_validator(mode="after")
    def fill_privy_jwks_url(self):
        """未显式配置时，根据 PRIVY_APP_ID 自动生成 app 专属 JWKS 地址。"""
        if not self.PRIVY_JWKS_URL and self.PRIVY_APP_ID:
            self.PRIVY_JWKS_URL = f"https://auth.privy.io/api/v1/apps/{self.PRIVY_APP_ID}/jwks.json"
        return self

    model_config = {
        "extra": "ignore",  # 允许额外的环境变量
        "env_file": ".env",
        "case_sensitive": True,
    }


# ========== 全局配置实例 ==========
settings = Settings()  # type: ignore


# ========== 数据库连接 URL ==========
DATABASE_URL = (
    f"postgresql://{settings.POSTGRES_USER}:{quote_plus(settings.POSTGRES_PASSWORD)}"
    f"@{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/{settings.POSTGRES_DB}"
)


# ========== Redis 连接 URL ==========
if settings.REDIS_PASSWORD:
    REDIS_URL = (
        f"redis://:{quote_plus(settings.REDIS_PASSWORD)}"
        f"@{settings.REDIS_HOST}:{settings.REDIS_PORT}/{settings.REDIS_DB}"
    )
else:
    REDIS_URL = f"redis://{settings.REDIS_HOST}:{settings.REDIS_PORT}/{settings.REDIS_DB}"
