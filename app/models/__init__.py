# Import all models to ensure they are registered with SQLAlchemy
from app.models.models import (
    User, TradingAccount, TradingSymbol, Order, SystemConfig
)
from app.models.user_favorites import UserFavorite
from app.models.kol_favorite import KolFavorite
from app.models.hyperliquid_models import (
    HLUser, HLWallet, HLUserWallet, HLWalletAuthStatus, HLWalletActivationJob,
    HLWalletActivationEvent, HLCopyConfig, HLCopyPosition, HLCopyTrade,
    HLOrder, HLTrade, HLTransfer, BinanceKolAccount, KolApplication,
    GateKolAccount, BinancePortfolioData
)
from app.models.hyperliquid_premium import (
    HLPremiumPlan, HLPremiumConfig, HLPremiumOrder, HLMembershipFeature
)
from app.models.risk_config import AccountRiskConfig, RiskTriggerHistory
from app.kelly.models import agent as kelly_agent_models
from app.kelly.models import execution as kelly_execution_models
from app.kelly.models import portfolio as kelly_portfolio_models
from app.kelly.models import revision as kelly_revision_models
from app.kelly.models import runtime as kelly_runtime_models
from app.kelly.models import strategy as kelly_strategy_models
from app.kelly.models import task as kelly_task_models
from app.kelly.models import watchlist as kelly_watchlist_models
from app.kelly.models import wallet as kelly_wallet_models
