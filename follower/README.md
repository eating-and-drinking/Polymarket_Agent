# Follower Service

跟单服务 - 独立运行的 WebSocket 监控和订单执行服务

## 功能特性

- **多交易所支持**: Hyperliquid、Binance
- **WebSocket 实时监控**: 使用自定义 WebSocket 实现 multiplexing
- **信号处理**: 自动过滤和路由交易信号
- **熔断机制**: 防止级联故障
- **Redis Pub/Sub**: 与 FastAPI 实时通信
- **CCXT 执行**: 统一的订单执行接口

## 架构

```
┌─────────────────────────────────────────────────────────────┐
│                      Follower Service                        │
│                                                              │
│  ┌─────────────┐    ┌──────────────┐    ┌─────────────────┐ │
│  │   Monitor   │───▶│    Signal    │───▶│    Executor     │ │
│  │  (WebSocket)│    │  Processor   │    │     (CCXT)      │ │
│  └─────────────┘    └──────────────┘    └─────────────────┘ │
│         │                   │                                  │
│         ▼                   ▼                                  │
│  ┌─────────────┐    ┌──────────────┐                          │
│  │   Redis     │    │   Circuit    │                          │
│  │  Pub/Sub    │    │   Breaker    │                          │
│  └─────────────┘    └──────────────┘                          │
└─────────────────────────────────────────────────────────────┘
         │                    │
         ▼                    ▼
┌─────────────────┐    ┌─────────────┐
│     FastAPI     │    │  PostgreSQL  │
│   (Main API)    │    │   (Shared)   │
└─────────────────┘    └─────────────┘
```

## 目录结构

```
follower/
├── main.py                 # 服务入口
├── core/                   # 核心组件
│   ├── settings.py        # 配置管理
│   ├── database.py        # 数据库连接
│   ├── redis.py           # Redis 连接
│   └── logging.py         # 日志配置
├── monitor/                # WebSocket 监控
│   ├── base.py           # 基类
│   ├── hyperliquid.py    # Hyperliquid 监控
│   └── binance.py        # Binance 监控
├── engine/                 # 信号处理
│   ├── signal_processor.py
│   └── circuit_breaker.py
├── executor/               # 订单执行
│   ├── base.py
│   ├── binance.py
│   └── hyperliquid.py
├── models/                 # 数据模型
│   └── kol.py
├── schemas/                # Pydantic 模型
│   └── kol.py
└── tests/                  # 测试
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env 配置数据库和 Redis
```

### 3. 运行服务

```bash
# 开发环境
python main.py

# Docker Compose
docker-compose up -d
```

## 配置说明

### 环境变量

| 变量名 | 描述 | 默认值 |
|--------|------|--------|
| `DATABASE_URL` | PostgreSQL 连接地址 | `postgresql+asyncpg://user:password@localhost:5432/trading` |
| `REDIS_URL` | Redis 连接地址 | `redis://localhost:6379/0` |
| `HYPERLIQUID_WS_URL` | Hyperliquid WebSocket URL | `wss://api.hyperliquid.xyz/interaction` |
| `HYPERLIQUID_INFO_URL` | Hyperliquid Info API URL | `https://api.hyperliquid.xyz/info` |
| `BINANCE_WS_URL` | Binance WebSocket URL | `wss://stream.binance.com:9443/ws` |
| `BINANCE_INFO_URL` | Binance Info API URL | `https://api.binance.com` |
| `LOG_LEVEL` | 日志级别 | `INFO` |

## Redis Pub/Sub 消息格式

### 订阅频道

- `kol:config:{kol_id}` - KOL 配置更新
- `kol:trade:signal` - 交易信号
- `service:status` - 服务状态

### 消息格式

```json
{
  "type": "config_update",
  "kol_id": 123,
  "data": {
    "copy_ratio": 0.1,
    "whitelist_coins": ["BTC", "ETH"]
  }
}
```

## 熔断器配置

| 参数 | 描述 | 默认值 |
|------|------|--------|
| `failure_threshold` | 失败次数阈值 | 5 |
| `recovery_timeout` | 恢复超时(秒) | 60 |

## 开发

### 运行测试

```bash
pytest tests/ -v
```

### 代码格式

```bash
black .
ruff check .
mypy .
```

## 许可证

MIT
