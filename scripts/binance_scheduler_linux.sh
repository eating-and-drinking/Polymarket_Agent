#!/bin/bash

# KOL 数据爬取定时任务脚本（币安 + Gate）
# 用于定期爬取币安和 Gate 交易员数据
#
# 使用方法：
# ./binance_scheduler_linux.sh              # 前台运行
# ./binance_scheduler_linux.sh --daemon     # 后台运行
# ./binance_scheduler_linux.sh --status     # 查看状态
# ./binance_scheduler_linux.sh --log        # 查看日志
# ./binance_scheduler_linux.sh --stop       # 停止后台运行
#
# Crontab 示例（每天凌晨 1:50 执行，给 Python 脚本留出启动时间）：
# 50 1 * * * /opt/binance-trading/backend/scripts/binance_scheduler_linux.sh >> /opt/binance-trading/logs/kol_scheduler_cron.log 2>&1

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 文件路径定义
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"
LOG_FILE="$PROJECT_ROOT/logs/kol_scheduler.log"
PID_FILE="$PROJECT_ROOT/logs/kol_scheduler.pid"

# 确保日志目录存在
mkdir -p "$(dirname "$LOG_FILE")"

# 日志函数
log_info() {
    local msg="[$(date '+%Y-%m-%d %H:%M:%S')] INFO: $1"
    echo -e "${GREEN}${msg}${NC}"
    echo "$msg" >> "$LOG_FILE"
}

log_warn() {
    local msg="[$(date '+%Y-%m-%d %H:%M:%S')] WARN: $1"
    echo -e "${YELLOW}${msg}${NC}"
    echo "$msg" >> "$LOG_FILE"
}

log_error() {
    local msg="[$(date '+%Y-%m-%d %H:%M:%S')] ERROR: $1"
    echo -e "${RED}${msg}${NC}"
    echo "$msg" >> "$LOG_FILE"
}

# 检查是否已有进程在运行
check_running() {
    if [ -f "$PID_FILE" ]; then
        local pid=$(cat "$PID_FILE")
        if kill -0 "$pid" 2>/dev/null; then
            return 0
        else
            rm -f "$PID_FILE"
            return 1
        fi
    fi
    return 1
}

# 显示数据库统计信息
show_db_stats() {
    echo "  [币安]"
    local b_total=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM binance_portfolio_data;" 2>/dev/null | tr -d ' ')
    local b_active=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM binance_portfolio_data WHERE is_active = true;" 2>/dev/null | tr -d ' ')
    local b_recent=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM binance_portfolio_data WHERE last_scraped_at > NOW() - INTERVAL '1 day';" 2>/dev/null | tr -d ' ')
    if [ -n "$b_total" ]; then
        echo "   - 总交易员: $b_total  活跃: $b_active  24h内更新: $b_recent"
        echo "   - 最后爬取: $(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT MAX(last_scraped_at) FROM binance_portfolio_data;" 2>/dev/null | tr -d ' ')"
    else
        echo "   - 数据库连接失败或无数据"
    fi

    echo "  [Gate]"
    local g_total=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM gate_portfolio_data;" 2>/dev/null | tr -d ' ')
    local g_active=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM gate_portfolio_data WHERE is_active = true;" 2>/dev/null | tr -d ' ')
    local g_recent=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM gate_portfolio_data WHERE last_scraped_at > NOW() - INTERVAL '1 day';" 2>/dev/null | tr -d ' ')
    if [ -n "$g_total" ]; then
        echo "   - 总交易员: $g_total  活跃: $g_active  24h内更新: $g_recent"
        echo "   - 最后爬取: $(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT MAX(last_scraped_at) FROM gate_portfolio_data;" 2>/dev/null | tr -d ' ')"
    else
        echo "   - 数据库连接失败或无数据"
    fi
}

# 显示状态
show_status() {
    echo "=== KOL 数据爬取状态 ==="
    if check_running; then
        local pid=$(cat "$PID_FILE")
        echo -e "${GREEN}✅ 爬虫进程正在运行 (PID: $pid)${NC}"
        ps -p "$pid" -o pid,ppid,etime,cmd 2>/dev/null || echo "进程信息获取失败"
        if [ -f "$LOG_FILE" ]; then
            echo -e "\n📋 最近日志 (最后10行):"
            tail -n 10 "$LOG_FILE"
        fi
    else
        echo -e "${RED}❌ 爬虫进程未运行${NC}"
    fi
    echo -e "\n📊 数据库统计:"
    show_db_stats
}

# 查看日志
show_log() {
    if [ -f "$LOG_FILE" ]; then
        echo "=== KOL 数据爬取日志 ==="
        tail -f "$LOG_FILE"
    else
        echo "❌ 日志文件不存在: $LOG_FILE"
        exit 1
    fi
}

# 停止后台进程
stop_daemon() {
    if check_running; then
        local pid=$(cat "$PID_FILE")
        echo "🛑 停止爬虫进程 (PID: $pid)"
        kill -TERM "$pid" 2>/dev/null
        for i in {1..10}; do
            if ! kill -0 "$pid" 2>/dev/null; then
                rm -f "$PID_FILE"
                echo -e "${GREEN}✅ 进程已停止${NC}"
                return 0
            fi
            sleep 1
        done
        echo "⚠️  强制终止进程"
        kill -KILL "$pid" 2>/dev/null
        rm -f "$PID_FILE"
        echo -e "${GREEN}✅ 进程已强制停止${NC}"
    else
        echo "❌ 没有运行中的爬虫进程"
        exit 1
    fi
}

# 处理命令行参数
case "$1" in
    --daemon|-d)
        if check_running; then
            echo "❌ 爬虫进程已在运行，请先停止或查看状态"
            exit 1
        fi
        echo "🚀 启动后台爬虫进程..."
        SCRIPT_PATH="$(realpath "$0")"
        NOHUP_MODE=1 nohup "$SCRIPT_PATH" > "$LOG_FILE" 2>&1 &
        echo $! > "$PID_FILE"
        echo -e "${GREEN}✅ 后台爬虫已启动 (PID: $!)${NC}"
        echo "💡 使用以下命令查看状态和日志:"
        echo "   $0 -s        # 查看运行状态"
        echo "   $0 -l        # 实时查看日志"
        echo "   $0 -x        # 停止后台运行"
        exit 0
        ;;
    --status|-s)
        show_status
        exit 0
        ;;
    --log|-l)
        show_log
        exit 0
        ;;
    --stop|-x)
        stop_daemon
        exit 0
        ;;
    --help|-h)
        echo "KOL 数据爬取脚本（币安 + Gate）"
        echo ""
        echo "使用方法:"
        echo "  $0              # 前台运行爬虫"
        echo "  $0 --daemon|-d  # 后台运行爬虫"
        echo "  $0 --status|-s  # 查看运行状态"
        echo "  $0 --log|-l     # 实时查看日志"
        echo "  $0 --stop|-x    # 停止后台运行"
        echo "  $0 --help|-h    # 显示帮助"
        echo ""
        echo "Crontab 示例（每天凌晨 1:50 执行）:"
        echo "  50 1 * * * $PROJECT_ROOT/backend/scripts/binance_scheduler_linux.sh >> $PROJECT_ROOT/logs/kol_scheduler_cron.log 2>&1"
        exit 0
        ;;
esac

log_info "🚀 === KOL 数据爬取任务启动（币安 + Gate）==="

# PID 管理
if [ -n "$NOHUP_MODE" ]; then
    log_info "后台实例启动 (PID: $$)"
elif [ "$1" != "--daemon" ] && [ "$1" != "-d" ]; then
    if check_running; then
        log_error "❌ 已有爬虫进程在运行，请先停止或使用 --status 查看状态"
        exit 1
    fi
    echo $$ > "$PID_FILE"
fi

# 退出时清理 PID 文件
cleanup() {
    if [ -f "$PID_FILE" ] && [ "$(cat "$PID_FILE")" == "$$" ]; then
        rm -f "$PID_FILE"
    fi
    log_info "=== KOL 数据爬取任务结束 ==="
}
trap cleanup EXIT

# 1. 确认项目路径
if [ -z "$PROJECT_ROOT" ] || [ ! -d "$PROJECT_ROOT" ]; then
    PROJECT_ROOT="/opt/binance-trading"
    [ ! -d "$PROJECT_ROOT" ] && PROJECT_ROOT="$(pwd)"
fi

log_info "项目路径: $PROJECT_ROOT"
cd "$PROJECT_ROOT"

# 3. 检查数据库连接
log_info "检查数据库连接..."
if ! docker exec binance_postgres psql -U postgres -d binance_trading -c "SELECT 1;" > /dev/null 2>&1; then
    log_error "数据库连接失败，请检查 PostgreSQL 服务"
    exit 1
fi
log_info "数据库连接成功"

# 4. 检查后端容器是否运行
if ! docker exec binance_backend python --version > /dev/null 2>&1; then
    log_error "后端容器 binance_backend 未运行，请先启动"
    exit 1
fi
log_info "后端容器运行正常"

# 5. 运行币安爬虫
log_info "---------- 开始运行币安 KOL 爬虫 ----------"
docker exec binance_backend python /app/scripts/binance_scheduler.py
BINANCE_EXIT=$?

if [ $BINANCE_EXIT -eq 0 ]; then
    log_info "✅ 币安爬虫执行成功"
else
    log_error "❌ 币安爬虫执行失败 (退出码: $BINANCE_EXIT)"
fi

# 6. 运行 Gate 爬虫
log_info "---------- 开始运行 Gate KOL 爬虫 ----------"
docker exec binance_backend python /app/scripts/gate_scheduler.py
GATE_EXIT=$?

if [ $GATE_EXIT -eq 0 ]; then
    log_info "✅ Gate 爬虫执行成功"
else
    log_error "❌ Gate 爬虫执行失败 (退出码: $GATE_EXIT)"
fi

# 7. 汇总结果
log_info "---------- 执行结果汇总 ----------"
show_db_stats

# 任意一个失败则整体返回失败
if [ $BINANCE_EXIT -ne 0 ] || [ $GATE_EXIT -ne 0 ]; then
    log_error "部分爬虫执行失败（币安: $BINANCE_EXIT，Gate: $GATE_EXIT）"
    exit 1
fi

exit 0
