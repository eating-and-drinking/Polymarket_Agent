#!/bin/bash

# 钱包历史战绩同步脚本 - 直接API访问版本
# 用于定期同步钱包历史交易数据到 history_performance 字段
# 不再需要 FlareSolverr 或浏览器
# 
# 使用方法：
# ./hyper_sync_wallet_history_flaresolverr_linux.sh           # 前台运行
# ./hyper_sync_wallet_history_flaresolverr_linux.sh --daemon  # 后台运行
# ./hyper_sync_wallet_history_flaresolverr_linux.sh --status  # 查看状态
# ./hyper_sync_wallet_history_flaresolverr_linux.sh --log     # 查看日志
# ./hyper_sync_wallet_history_flaresolverr_linux.sh --stop    # 停止后台运行

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 文件路径定义
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"
LOG_FILE="$PROJECT_ROOT/logs/wallet_history_sync.log"
PID_FILE="$PROJECT_ROOT/logs/wallet_history_sync.pid"

# 确保日志目录存在
mkdir -p "$(dirname "$LOG_FILE")"

# 日志函数 - 支持同时输出到终端和文件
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
            return 0  # 进程在运行
        else
            rm -f "$PID_FILE"  # 清理无效的PID文件
            return 1  # 进程不在运行
        fi
    fi
    return 1  # PID文件不存在
}

# 显示状态
show_status() {
    echo "=== 钱包历史战绩同步状态 ==="
    
    if check_running; then
        local pid=$(cat "$PID_FILE")
        echo -e "${GREEN}✅ 同步进程正在运行 (PID: $pid)${NC}"
        
        # 显示进程信息
        ps -p "$pid" -o pid,ppid,etime,cmd 2>/dev/null || echo "进程信息获取失败"
        
        # 显示最近日志
        if [ -f "$LOG_FILE" ]; then
            echo -e "\n📋 最近日志 (最后10行):"
            tail -n 10 "$LOG_FILE"
        fi
    else
        echo -e "${RED}❌ 同步进程未运行${NC}"
    fi
    
    # 显示数据库统计
    echo -e "\n📊 数据库统计:"
    show_db_stats
}

# 显示数据库统计信息
show_db_stats() {
    local total_count=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM hl_wallets WHERE is_active = true;" 2>/dev/null | tr -d ' ')
    local synced_count=$(docker exec binance_postgres psql -U postgres -d binance_trading -t -c "SELECT COUNT(*) FROM hl_wallets WHERE history_performance != '[]'::jsonb AND is_active = true;" 2>/dev/null | tr -d ' ')
    local empty_count=$((total_count - synced_count))
    
    if [ "$total_count" != "" ]; then
        echo "   - 总活跃钱包: $total_count"
        echo "   - 已有数据: $synced_count"
        echo "   - 待同步: $empty_count"
        echo "   - 完成率: $(echo "scale=1; $synced_count * 100 / $total_count" | bc 2>/dev/null || echo "计算失败")%"
    else
        echo "   - 数据库连接失败或无数据"
    fi
}

# 查看日志
show_log() {
    if [ -f "$LOG_FILE" ]; then
        echo "=== 钱包历史战绩同步日志 ==="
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
        echo "🛑 停止同步进程 (PID: $pid)"
        
        # 发送TERM信号
        kill -TERM "$pid" 2>/dev/null
        
        # 等待进程退出
        for i in {1..10}; do
            if ! kill -0 "$pid" 2>/dev/null; then
                rm -f "$PID_FILE"
                echo -e "${GREEN}✅ 进程已停止${NC}"
                return 0
            fi
            sleep 1
        done
        
        # 强制杀死
        echo "⚠️  强制终止进程"
        kill -KILL "$pid" 2>/dev/null
        rm -f "$PID_FILE"
        echo -e "${GREEN}✅ 进程已强制停止${NC}"
    else
        echo "❌ 没有运行中的同步进程"
        exit 1
    fi
}

# 处理命令行参数
case "$1" in
    --daemon|-d)
        if check_running; then
            echo "❌ 同步进程已在运行，请先停止或查看状态"
            exit 1
        fi
        echo "🚀 启动后台同步进程..."
        # 后台运行此脚本，使用特殊标记，使用绝对路径
        SCRIPT_PATH="$(realpath "$0")"
        NOHUP_MODE=1 nohup "$SCRIPT_PATH" > "$LOG_FILE" 2>&1 &
        echo $! > "$PID_FILE"
        echo -e "${GREEN}✅ 后台同步已启动 (PID: $!)${NC}"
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
        echo "钱包历史战绩同步脚本 - 直接API访问"
        echo ""
        echo "使用方法:"
        echo "  $0              # 前台运行同步"
        echo "  $0 --daemon|-d  # 后台运行同步"
        echo "  $0 --status|-s  # 查看运行状态"
        echo "  $0 --log|-l     # 实时查看日志"
        echo "  $0 --stop|-x    # 停止后台运行"
        echo "  $0 --help|-h    # 显示帮助"
        exit 0
        ;;
esac

log_info "🚀 === 直接API访问模式钱包历史战绩同步开始 ==="

# PID管理逻辑
if [ -n "$NOHUP_MODE" ]; then
    # nohup后台实例：直接使用现有PID文件，不进行重复检查
    log_info "后台实例启动 (PID: $$)"
elif [ "$1" != "--daemon" ] && [ "$1" != "-d" ]; then
    # 前台运行，检查是否有其他实例在运行
    if check_running; then
        log_error "❌ 已有同步进程在运行，请先停止或使用 --status 查看状态"
        exit 1
    fi
    # 前台运行时记录PID，方便管理
    echo $$ > "$PID_FILE"
fi

# 设置退出时清理PID文件
cleanup() {
    if [ -f "$PID_FILE" ] && [ "$(cat "$PID_FILE")" == "$$" ]; then
        rm -f "$PID_FILE"
    fi
    log_info "=== 钱包历史战绩同步结束 ==="
}
trap cleanup EXIT

# 1. 检查项目路径
if [ -z "$PROJECT_ROOT" ]; then
    PROJECT_ROOT="/opt/binance-trading"
    if [ ! -d "$PROJECT_ROOT" ]; then
        PROJECT_ROOT="$(pwd)"
    fi
fi

log_info "项目路径: $PROJECT_ROOT"
cd "$PROJECT_ROOT"

# 3. 检查后端容器是否运行
if ! docker exec binance_backend python --version > /dev/null 2>&1; then
    log_error "后端容器 binance_backend 未运行，请先启动"
    exit 1
fi

# 4. 检查数据库连接
log_info "检查数据库连接"
if ! docker exec binance_postgres psql -U postgres -d binance_trading -c "SELECT 1;" > /dev/null 2>&1; then
    log_error "数据库连接失败，请检查 PostgreSQL 服务"
    exit 1
fi

# 5. 运行历史战绩同步
log_info "开始钱包历史战绩同步"
log_info "目标: 获取活跃钱包的历史交易数据"

# 分批模式
BATCH_ARGS=""
if [ "$1" == "--cron" ]; then
    DAY_OF_YEAR=$(date +%j)
    SYNC_BATCH=$(( (DAY_OF_YEAR - 1) % 5 ))
    SYNC_TOTAL_BATCHES=5
    log_info "定时任务模式: 第 $((SYNC_BATCH + 1))/$SYNC_TOTAL_BATCHES 批 (今天是第 $DAY_OF_YEAR 天)"
fi

if [ -n "$SYNC_BATCH" ] && [ -n "$SYNC_TOTAL_BATCHES" ]; then
    BATCH_ARGS="--batch $SYNC_BATCH --total-batches $SYNC_TOTAL_BATCHES"
    log_info "分批模式: 第 $((SYNC_BATCH + 1))/$SYNC_TOTAL_BATCHES 批"
fi

docker exec binance_backend python /app/scripts/sync_wallet_history_flaresolverr.py $BATCH_ARGS
EXIT_CODE=$?

# 7. 结果处理
if [ $EXIT_CODE -eq 0 ]; then
    log_info "✅ 历史战绩同步成功完成"
    
    # 统计同步结果
    show_db_stats
else
    log_error "❌ 历史战绩同步失败 (退出码: $EXIT_CODE)"
fi

# 清理函数会在EXIT trap中调用
exit $EXIT_CODE
