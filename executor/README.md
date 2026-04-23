# Executor Service

`executor` 是 Kelly 的 execution plane 服务。

当前已具备：

- 独立 FastAPI 入口
- 独立 settings
- 基础 logging
- `/healthz`
- `/readyz`
- internal execution API
- execution account/task 持久化
- command / runtime / provider 主链
- callback / replay / retry / dead-letter
- executor -> Kelly 集成测试
- 真实 Postgres integration tests
- live app + real DB smoke tests

当前仍缺：

- 真实外部 Polymarket / Privy 凭证联调
- 部署级进程编排、监控告警、运行手册
- 更成熟的 reconcile / cleanup / backoff 策略

## 本地运行

```bash
uvicorn executor.main:app --host 0.0.0.0 --port 8010
```

先复制环境样例：

```bash
cp executor/.env.example executor/.env
```

## 配置

配置优先从 `executor/.env` 读取，也支持同名环境变量。

当前最重要的字段：

- `EXECUTOR_HOST`
- `EXECUTOR_PORT`
- `EXECUTOR_INTERNAL_API_KEY`
- `KELLY_BASE_URL`
- `KELLY_CALLBACK_API_KEY`
- `EXECUTOR_DB_URL`
- `EXECUTOR_REDIS_URL`

## 本地 smoke

统一 smoke 入口：

```bash
./scripts/run_kelly_executor_smoke.sh
```

如果要显式指定数据库：

```bash
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/payglancer_test ./scripts/run_kelly_executor_smoke.sh
```

如果 Kelly 和 executor 已作为真实进程跑起来，可以直接打 live HTTP 请求：

```bash
python scripts/kelly_executor_request_smoke.py --executor-base-url http://127.0.0.1:8010
```
