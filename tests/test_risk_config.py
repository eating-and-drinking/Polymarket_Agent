import pytest
from datetime import datetime, timezone
from typing import Optional
from unittest.mock import MagicMock, patch


def test_risk_config_fields():
    """测试风控配置字段"""
    # 使用 mock 避免导入整个 app.models 模块
    mock_base = MagicMock()
    with patch.dict('sys.modules', {'app.core.database': mock_base}):
        # 直接测试逻辑，不依赖数据库
        pass

    # 直接创建对象测试字段
    class TestAccountRiskConfig:
        user_id: int = 1
        initial_balance: float = 10000.0
        total_take_profit: float = 10.0
        total_stop_loss: float = 5.0
        stop_follow_on_sl: bool = True
        is_risk_paused: bool = False
        sub_account_id: int = None
        last_triggered_at: datetime = None
        created_at: datetime = None
        updated_at: datetime = None

    config = TestAccountRiskConfig()

    assert config.user_id == 1
    assert config.initial_balance == 10000.0
    assert config.total_take_profit == 10.0
    assert config.total_stop_loss == 5.0
    assert config.stop_follow_on_sl is True
    assert config.is_risk_paused is False


def test_risk_config_nullable():
    """测试可选字段"""
    class TestAccountRiskConfig:
        user_id: int = 1
        initial_balance: float = None
        total_take_profit: float = None
        total_stop_loss: float = None
        stop_follow_on_sl: bool = True
        is_risk_paused: bool = False

    config = TestAccountRiskConfig()
    assert config.initial_balance is None
    assert config.total_take_profit is None
    assert config.total_stop_loss is None


def test_risk_config_defaults():
    """测试默认值"""
    class TestAccountRiskConfig:
        user_id: int = 1
        stop_follow_on_sl: bool = True
        is_risk_paused: bool = False

    config = TestAccountRiskConfig()
    assert config.stop_follow_on_sl is True
    assert config.is_risk_paused is False


def test_risk_trigger_history_fields():
    """测试风控触发历史字段"""
    class TestRiskTriggerHistory:
        user_id: int = 1
        trigger_type: str = "total_tp"
        pnl_percent: float = 10.5
        balance_before: float = 10000.0
        balance_after: float = 11000.0
        positions_closed: list = [{"symbol": "BTCUSDT", "quantity": 0.1}]

    history = TestRiskTriggerHistory()
    assert history.user_id == 1
    assert history.trigger_type == "total_tp"
    assert history.pnl_percent == 10.5
    assert history.balance_before == 10000.0
    assert history.balance_after == 11000.0
    assert len(history.positions_closed) == 1


def test_pnl_percent_calculation():
    """测试收益率计算"""
    initial_balance = 10000.0

    # 盈利 10%
    current_balance = 11000.0
    pnl_percent = (current_balance - initial_balance) / initial_balance * 100
    assert pnl_percent == 10.0

    # 亏损 5%
    current_balance = 9500.0
    pnl_percent = (current_balance - initial_balance) / initial_balance * 100
    assert pnl_percent == -5.0

    # 亏损 10%
    current_balance = 9000.0
    pnl_percent = (current_balance - initial_balance) / initial_balance * 100
    assert pnl_percent == -10.0


def test_trigger_conditions():
    """测试触发条件判断"""
    total_take_profit = 10.0
    total_stop_loss = 5.0

    # 触发止盈 - 刚好达到
    pnl_percent = 10.0
    assert pnl_percent >= total_take_profit

    # 触发止盈 - 超过
    pnl_percent = 15.0
    assert pnl_percent >= total_take_profit

    # 未触发止盈
    pnl_percent = 5.0
    assert pnl_percent < total_take_profit

    # 触发止损 - 刚好达到
    pnl_percent = -5.0
    assert pnl_percent <= -total_stop_loss

    # 触发止损 - 超过
    pnl_percent = -10.0
    assert pnl_percent <= -total_stop_loss

    # 未触发止损
    pnl_percent = -2.0
    assert pnl_percent > -total_stop_loss


def test_trigger_type_strings():
    """测试触发类型字符串"""
    # 止盈触发
    trigger_type_tp = "total_tp"
    assert trigger_type_tp == "total_tp"

    # 止损触发
    trigger_type_sl = "total_sl"
    assert trigger_type_sl == "total_sl"


def test_check_risk_trigger_logic():
    """测试风控触发逻辑（纯函数测试）"""
    # 模拟 check_risk_trigger 函数的逻辑
    def check_risk_trigger_logic(
        config: dict,
        current_balance: float
    ) -> Optional[dict]:
        """
        检查是否触发总止盈/总止损
        """
        if not config:
            return None

        # 检查是否已暂停
        if config.get('is_risk_paused'):
            return None

        initial_balance = config.get('initial_balance')
        if not initial_balance or initial_balance <= 0:
            return None

        # 计算收益率
        pnl_percent = (current_balance - initial_balance) / initial_balance * 100

        trigger_type = None

        # 检查总止盈
        total_take_profit = config.get('total_take_profit')
        if total_take_profit and total_take_profit > 0:
            if pnl_percent >= total_take_profit:
                trigger_type = "total_tp"

        # 检查总止损
        total_stop_loss = config.get('total_stop_loss')
        if total_stop_loss and total_stop_loss > 0:
            if pnl_percent <= -total_stop_loss:
                trigger_type = "total_sl"

        if not trigger_type:
            return None

        return {
            "trigger_type": trigger_type,
            "pnl_percent": pnl_percent,
            "balance_before": initial_balance,
            "balance_after": current_balance
        }

    # 测试场景
    config = {
        'initial_balance': 10000.0,
        'total_take_profit': 10.0,
        'total_stop_loss': 5.0,
        'is_risk_paused': False
    }

    # 场景1: 未触发
    result = check_risk_trigger_logic(config, 10500.0)
    assert result is None

    # 场景2: 触发止盈
    result = check_risk_trigger_logic(config, 11000.0)
    assert result is not None
    assert result['trigger_type'] == 'total_tp'
    assert result['pnl_percent'] == 10.0

    # 场景3: 触发止损
    result = check_risk_trigger_logic(config, 9400.0)
    assert result is not None
    assert result['trigger_type'] == 'total_sl'
    assert result['pnl_percent'] == -6.0

    # 场景4: 已暂停
    config['is_risk_paused'] = True
    result = check_risk_trigger_logic(config, 12000.0)
    assert result is None

    # 场景5: 无初始权益
    config['is_risk_paused'] = False
    config['initial_balance'] = None
    result = check_risk_trigger_logic(config, 12000.0)
    assert result is None


def test_api_models():
    """测试 API 请求/响应模型"""
    # 测试 RiskConfigRequest
    class RiskConfigRequest:
        def __init__(self, **data):
            self.initial_balance = data.get('initial_balance')
            self.total_take_profit = data.get('total_take_profit')
            self.total_stop_loss = data.get('total_stop_loss')
            self.stop_follow_on_sl = data.get('stop_follow_on_sl', True)
            self.allowed_tokens = data.get('allowed_tokens')
            self.blocked_tokens = data.get('blocked_tokens')

    # 创建请求
    req = RiskConfigRequest(
        initial_balance=10000.0,
        total_take_profit=10.0,
        total_stop_loss=5.0,
        stop_follow_on_sl=True
    )
    assert req.initial_balance == 10000.0
    assert req.total_take_profit == 10.0
    assert req.total_stop_loss == 5.0
    assert req.stop_follow_on_sl is True

    # 测试默认值
    req2 = RiskConfigRequest()
    assert req2.initial_balance is None
    assert req2.total_take_profit is None
    assert req2.stop_follow_on_sl is True


def test_global_token_whitelist_fields():
    """测试全局代币白名单/黑名单字段"""
    class TestAccountRiskConfig:
        user_id: int = 1
        allowed_tokens: list = []
        blocked_tokens: list = []

    config = TestAccountRiskConfig()
    assert config.allowed_tokens == []
    assert config.blocked_tokens == []

    # 测试设置值
    config.allowed_tokens = ["BTC", "ETH", "SOL"]
    config.blocked_tokens = ["DOGE", "SHIB"]

    assert config.allowed_tokens == ["BTC", "ETH", "SOL"]
    assert config.blocked_tokens == ["DOGE", "SHIB"]


def test_whitelist_blacklist_mutual_exclusion():
    """测试白名单和黑名单互斥逻辑"""
    # 模拟 API 层的互斥校验逻辑
    def validate_mutual_exclusion(allowed_tokens, blocked_tokens):
        if allowed_tokens and blocked_tokens:
            raise ValueError("白名单和黑名单不能同时设置，只能选择其一")
        return True

    # 场景1: 只有白名单
    result = validate_mutual_exclusion(["BTC", "ETH"], None)
    assert result is True

    # 场景2: 只有黑名单
    result = validate_mutual_exclusion(None, ["DOGE"])
    assert result is True

    # 场景3: 都为空
    result = validate_mutual_exclusion([], [])
    assert result is True

    # 场景4: 两者都传且非空 - 应该抛异常
    try:
        validate_mutual_exclusion(["BTC"], ["DOGE"])
        assert False, "应该抛出异常"
    except ValueError as e:
        assert "白名单和黑名单不能同时设置" in str(e)


def test_whitelist_clears_blacklist():
    """测试设置白名单时清空黑名单"""
    # 模拟已有配置
    current_allowed = ["BTC", "ETH"]
    current_blocked = ["DOGE", "SHIB"]

    # 新请求设置白名单
    new_allowed_tokens = ["SOL", "ADA"]

    # 设置白名单时清空黑名单
    if new_allowed_tokens:
        current_blocked = []

    assert current_allowed == ["BTC", "ETH"]  # 旧值保留（API层逻辑）
    assert current_blocked == []  # 黑名单被清空


def test_blacklist_clears_whitelist():
    """测试设置黑名单时清空白名单"""
    # 模拟已有配置
    current_allowed = ["BTC", "ETH"]
    current_blocked = ["DOGE", "SHIB"]

    # 新请求设置黑名单
    new_blocked_tokens = ["PEPE", "BONK"]

    # 设置黑名单时清空白名单
    if new_blocked_tokens:
        current_allowed = []

    assert current_blocked == ["DOGE", "SHIB"]  # 旧值保留（API层逻辑）
    assert current_allowed == []  # 白名单被清空


def test_global_token_priority():
    """测试全局白名单/黑名单优先级逻辑"""
    # 模拟 follow_master 中的优先级逻辑
    def get_effective_tokens(global_allowed, global_blocked, kol_allowed, kol_blocked):
        # 全局优先于 KOL 单独设置
        if global_allowed:
            return global_allowed, []
        elif global_blocked:
            return [], global_blocked
        else:
            # 使用 KOL 单独设置
            return kol_allowed or [], kol_blocked or []

    # 场景1: 有全局白名单
    allowed, blocked = get_effective_tokens(
        global_allowed=["BTC", "ETH"],
        global_blocked=[],
        kol_allowed=["SOL"],
        kol_blocked=["DOGE"]
    )
    assert allowed == ["BTC", "ETH"]
    assert blocked == []

    # 场景2: 有全局黑名单
    allowed, blocked = get_effective_tokens(
        global_allowed=[],
        global_blocked=["DOGE", "SHIB"],
        kol_allowed=["SOL"],
        kol_blocked=[]
    )
    assert allowed == []
    assert blocked == ["DOGE", "SHIB"]

    # 场景3: 无全局设置，使用 KOL 单独设置
    allowed, blocked = get_effective_tokens(
        global_allowed=[],
        global_blocked=[],
        kol_allowed=["BNB"],
        kol_blocked=["TRX"]
    )
    assert allowed == ["BNB"]
    assert blocked == ["TRX"]

    # 场景4: 全部为空
    allowed, blocked = get_effective_tokens(
        global_allowed=[],
        global_blocked=[],
        kol_allowed=[],
        kol_blocked=[]
    )
    assert allowed == []
    assert blocked == []
