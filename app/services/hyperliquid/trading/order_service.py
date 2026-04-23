"""Hyperliquid 链上交易服务 — 基于 Agent Key 签名"""

import time
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from typing import Any, Optional

from eth_account import Account
from eth_account.messages import encode_typed_data

from app.core.config import settings
from app.models.hyperliquid_models import HLUserWallet
from app.services.hyperliquid.api.hyperliquid_api_client import HyperliquidAPIClient, get_hyperliquid_client
from app.services.hyperliquid.funding.action_service import HyperliquidFundingActionService
from app.services.hyperliquid.funding.agent_key_service import AgentKeyService
from app.services.privy.wallet_service import PrivyWalletService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


@dataclass
class OrderResult:
    """Hyperliquid 下单结果"""

    success: bool
    order_id: Optional[int] = None
    status: str = ""
    filled_size: Optional[str] = None
    avg_price: Optional[str] = None
    error: Optional[str] = None
    raw_response: Optional[dict] = None
    tp_order_id: Optional[int] = None
    sl_order_id: Optional[int] = None


@dataclass(frozen=True)
class PerpMarketSpec:
    """永续市场元信息"""

    asset_index: int
    sz_decimals: int
    max_leverage: int
    margin_table_id: Optional[int] = None


class HyperliquidOrderService:
    """Hyperliquid 链上交易服务 — 基于 Agent Key 签名

    职责:
    - 下单 (市价 / 限价 / 触发止盈止损 / TP+SL 组合)
    - 撤单
    - 设置杠杆
    - USDC 现货/永续划转 (用户级签名, Privy RPC)
    """

    def __init__(
        self,
        api_client: Optional[HyperliquidAPIClient] = None,
        agent_key_service: Optional[AgentKeyService] = None,
        action_service: Optional[HyperliquidFundingActionService] = None,
        privy_wallet_service: Optional[PrivyWalletService] = None,
    ):
        self.api_client = api_client or get_hyperliquid_client(use_testnet=settings.USE_TESTNET)
        self.agent_key_service = agent_key_service or AgentKeyService()
        self.action_service = action_service or HyperliquidFundingActionService(api_client=self.api_client)
        self.privy_wallet_service = privy_wallet_service or PrivyWalletService()
        self._min_perp_order_notional_usd = Decimal("10")

    # ------------------------------------------------------------------
    # 公开方法
    # ------------------------------------------------------------------

    async def place_order(
        self,
        wallet: HLUserWallet,
        coin: str,
        side: str,
        size: Decimal,
        price: Optional[Decimal] = None,
        order_type: str = "market",
        reduce_only: bool = False,
        leverage: Optional[int] = None,
        tp_price: Optional[Decimal] = None,
        sl_price: Optional[Decimal] = None,
        slippage_percent: Decimal = Decimal("3"),
        tpsl: Optional[str] = None,
    ) -> OrderResult:
        """下单 — 支持市价/限价/触发/TP+SL 组合

        Args:
            wallet: 用户资金钱包
            coin: 永续币种 (如 ETH, BTC)
            side: 买卖方向 (buy / sell)
            size: 下单数量
            price: 委托价格；市价单可不传，根据中间价+滑点自动生成
            order_type: market / limit / trigger
            reduce_only: 是否只减仓
            leverage: 下单前设置杠杆 (可选)
            tp_price: 止盈触发价
            sl_price: 止损触发价
            slippage_percent: 市价单滑点百分比
            tpsl: 触发单类型 "tp" / "sl"，仅 order_type="trigger" 时使用
        """
        # 1. 获取并校验 agent private key
        agent_private_key = self._get_agent_private_key(wallet)

        # 2. 解析市场元信息
        market_spec = await self._resolve_perp_market_spec(coin)

        # 3. 确定委托价格
        is_buy = side.lower() == "buy"
        if order_type == "market":
            mid_price = await self._get_mid_price(coin)
            order_price = price or self._build_ioc_price(mid_price, side, slippage_percent)
        else:
            if price is None:
                raise ValueError(f"限价/触发单必须指定 price: coin={coin}")
            order_price = price
            mid_price = await self._get_mid_price(coin) if not reduce_only else order_price

        if not reduce_only:
            self._validate_min_perp_order_notional(size=size, order_price=mid_price)
        else:
            mid_price = order_price
        self._validate_leverage(leverage=leverage, market_spec=market_spec, coin=coin)

        # 4. 设置杠杆（如果指定）
        if leverage is not None:
            await self.set_leverage(wallet=wallet, coin=coin, leverage=leverage, market_spec=market_spec)

        trigger_price_str: Optional[str] = None
        if order_type == "trigger":
            trigger_price_str = self._format_perp_price(order_price, sz_decimals=market_spec.sz_decimals, side=side)
            execution_price = self._build_ioc_price(order_price, side, slippage_percent)
            price_str = self._format_perp_price(execution_price, sz_decimals=market_spec.sz_decimals, side=side)
        else:
            price_str = self._format_perp_price(order_price, sz_decimals=market_spec.sz_decimals, side=side)
        size_str = self._format_decimal(size, max_decimals=market_spec.sz_decimals)

        # 4.5 余额检查（reduce_only 平仓单跳过）
        if not reduce_only:
            await self._check_balance(wallet, size, order_price, leverage)

        # 5. 构建 builder fee
        builder_address = settings.HYPERLIQUID_BUILDER_ADDRESS.strip().lower()
        builder_fee_tenths_bps = int(
            HyperliquidFundingActionService.percent_to_tenths_of_bps_str(settings.HYPERLIQUID_BUILDER_FEE_RATE)
        )

        # 6. 构建 action
        if tp_price is not None or sl_price is not None:
            tp_price_str = (
                self._format_perp_price(tp_price, sz_decimals=market_spec.sz_decimals, side=side) if tp_price else None
            )
            sl_price_str = (
                self._format_perp_price(sl_price, sz_decimals=market_spec.sz_decimals, side=side) if sl_price else None
            )
            close_side = "sell" if is_buy else "buy"
            tp_execution_price_str = (
                self._format_perp_price(
                    self._build_ioc_price(tp_price, close_side, slippage_percent),
                    sz_decimals=market_spec.sz_decimals,
                    side=close_side,
                )
                if tp_price
                else None
            )
            sl_execution_price_str = (
                self._format_perp_price(
                    self._build_ioc_price(sl_price, close_side, slippage_percent),
                    sz_decimals=market_spec.sz_decimals,
                    side=close_side,
                )
                if sl_price
                else None
            )
            action = self._build_tpsl_order_action(
                asset_index=market_spec.asset_index,
                is_buy=is_buy,
                price_str=price_str,
                size_str=size_str,
                tp_price_str=tp_price_str,
                sl_price_str=sl_price_str,
                tp_execution_price_str=tp_execution_price_str,
                sl_execution_price_str=sl_execution_price_str,
                builder_address=builder_address,
                builder_fee=builder_fee_tenths_bps,
            )
        else:
            action = self._build_order_action(
                asset_index=market_spec.asset_index,
                is_buy=is_buy,
                price_str=price_str,
                size_str=size_str,
                reduce_only=reduce_only,
                order_type=order_type,
                builder_address=builder_address,
                builder_fee=builder_fee_tenths_bps,
                trigger_price_str=trigger_price_str,
                tpsl=tpsl,
            )

        # 7. 签名 + 提交
        nonce = int(time.time() * 1000)
        response = await self._sign_and_submit_l1(
            agent_private_key=agent_private_key,
            action=action,
            nonce=nonce,
        )

        result = self.parse_exchange_response(response)
        logger.info(
            "下单结果: coin=%s side=%s size=%s order_type=%s success=%s oid=%s",
            coin,
            side,
            size_str,
            order_type,
            result.success,
            result.order_id,
        )
        return result

    async def cancel_order(
        self,
        wallet: HLUserWallet,
        coin: str,
        order_id: int,
    ) -> dict[str, Any]:
        """撤销订单"""
        agent_private_key = self._get_agent_private_key(wallet)
        asset_index, _ = await self._resolve_perp_asset_index(coin)

        action = self._build_cancel_action(asset_index=asset_index, order_id=order_id)
        nonce = int(time.time() * 1000)
        response = await self._sign_and_submit_l1(
            agent_private_key=agent_private_key,
            action=action,
            nonce=nonce,
        )
        logger.info("撤单结果: coin=%s order_id=%s response=%s", coin, order_id, response)
        return response

    async def set_leverage(
        self,
        wallet: HLUserWallet,
        coin: str,
        leverage: int,
        is_cross: bool = True,
        market_spec: Optional[PerpMarketSpec] = None,
    ) -> dict[str, Any]:
        """设置杠杆"""
        agent_private_key = self._get_agent_private_key(wallet)
        resolved_market_spec = market_spec or await self._resolve_perp_market_spec(coin)
        self._validate_leverage(leverage=leverage, market_spec=resolved_market_spec, coin=coin)

        action = self._build_leverage_action(
            asset_index=resolved_market_spec.asset_index,
            leverage=leverage,
            is_cross=is_cross,
        )
        nonce = int(time.time() * 1000)
        response = await self._sign_and_submit_l1(
            agent_private_key=agent_private_key,
            action=action,
            nonce=nonce,
        )
        logger.info("设置杠杆: coin=%s leverage=%s is_cross=%s response=%s", coin, leverage, is_cross, response)
        return response

    async def transfer(
        self,
        wallet: HLUserWallet,
        amount: Decimal,
        to_perp: bool,
    ) -> dict[str, Any]:
        """USDC 现货/永续划转 — 用户级签名 (Privy RPC)"""
        privy_wallet_id = (wallet.privy_wallet_id or "").strip()
        if not privy_wallet_id:
            raise ValueError("资金钱包缺少 privy_wallet_id，无法执行划转")

        amount_str = self._format_decimal(amount, max_decimals=6)
        action = self._build_transfer_action(amount=amount_str, to_perp=to_perp)
        nonce = action["nonce"]

        typed_data = self.action_service._build_user_signed_typed_data(
            primary_type="HyperliquidTransaction:UsdClassTransfer",
            payload_types=[
                {"name": "hyperliquidChain", "type": "string"},
                {"name": "amount", "type": "string"},
                {"name": "toPerp", "type": "bool"},
                {"name": "nonce", "type": "uint64"},
            ],
            action=action,
        )

        signature_hex = await self.privy_wallet_service.sign_typed_data(
            wallet_id=privy_wallet_id,
            typed_data=typed_data,
        )

        response = await self.api_client.post_exchange_action(
            action=action,
            nonce=nonce,
            signature=self.action_service._split_signature(signature_hex),
        )
        logger.info("划转结果: amount=%s to_perp=%s response=%s", amount_str, to_perp, response)
        return response

    # ------------------------------------------------------------------
    # 响应解析
    # ------------------------------------------------------------------

    @staticmethod
    def parse_exchange_response(response: dict[str, Any]) -> OrderResult:
        """解析 Hyperliquid /exchange 响应，返回标准化 OrderResult

        响应格式:
        - 成功: {"status": "ok", "response": {"type": "order", "data": {"statuses": [...]}}}
        - 失败: {"status": "err", "response": "error message"}
        """
        if not isinstance(response, dict):
            return OrderResult(
                success=False,
                status="error",
                error="响应格式无效",
                raw_response=response,
            )

        status = str(response.get("status", "")).lower()
        if status == "err":
            error_msg = str(response.get("response", "未知错误"))
            return OrderResult(
                success=False,
                status="error",
                error=error_msg,
                raw_response=response,
            )

        # 解析 statuses
        resp_data = response.get("response")
        if not isinstance(resp_data, dict):
            return OrderResult(
                success=False,
                status="error",
                error=f"响应中缺少 response 字典: {response}",
                raw_response=response,
            )

        data = resp_data.get("data", {})
        statuses = data.get("statuses", []) if isinstance(data, dict) else []

        if not statuses:
            return OrderResult(
                success=False,
                status="error",
                error="响应中 statuses 为空",
                raw_response=response,
            )

        # 取第一个状态（TP/SL 组合单也用第一个主单状态）
        first = statuses[0]

        # 提取 TP/SL 子单的 order id（statuses[1] = TP, statuses[2] = SL）
        tp_order_id = HyperliquidOrderService._extract_sub_order_id(statuses, 1)
        sl_order_id = HyperliquidOrderService._extract_sub_order_id(statuses, 2)

        if "filled" in first:
            fill = first["filled"]
            return OrderResult(
                success=True,
                order_id=fill.get("oid"),
                status="filled",
                filled_size=str(fill.get("totalSz", "")),
                avg_price=str(fill.get("avgPx", "")),
                raw_response=response,
                tp_order_id=tp_order_id,
                sl_order_id=sl_order_id,
            )

        if "resting" in first:
            rest = first["resting"]
            return OrderResult(
                success=True,
                order_id=rest.get("oid"),
                status="resting",
                raw_response=response,
                tp_order_id=tp_order_id,
                sl_order_id=sl_order_id,
            )

        if "error" in first:
            return OrderResult(
                success=False,
                status="error",
                error=str(first.get("error", "未知错误")),
                raw_response=response,
                tp_order_id=tp_order_id,
                sl_order_id=sl_order_id,
            )

        # 未识别的状态格式
        return OrderResult(
            success=False,
            status="error",
            error=f"未识别的订单状态: {first}",
            raw_response=response,
        )

    @staticmethod
    def _extract_sub_order_id(statuses: list, index: int) -> Optional[int]:
        """从 statuses 列表中提取指定索引的子单 OID

        子单状态可能是 {"filled": {"oid": ...}} 或 {"resting": {"oid": ...}}，
        也可能是错误字符串。提取失败时返回 None，不影响主单解析。
        """
        if index >= len(statuses):
            return None
        entry = statuses[index]
        if not isinstance(entry, dict):
            return None
        for key in ("filled", "resting"):
            if key in entry:
                inner = entry[key]
                if isinstance(inner, dict):
                    return inner.get("oid")
        return None

    # ------------------------------------------------------------------
    # Action 构建
    # ------------------------------------------------------------------

    def _build_order_action(
        self,
        asset_index: int,
        is_buy: bool,
        price_str: str,
        size_str: str,
        reduce_only: bool = False,
        order_type: str = "market",
        builder_address: str = "",
        builder_fee: int = 0,
        trigger_price_str: Optional[str] = None,
        tpsl: Optional[str] = None,
    ) -> dict[str, Any]:
        """构建单个订单 action"""
        if order_type == "trigger":
            order_spec = {
                "a": asset_index,
                "b": is_buy,
                "p": price_str,
                "s": size_str,
                "r": reduce_only,
                "t": {
                    "trigger": {
                        "isMarket": True,
                        "triggerPx": trigger_price_str or price_str,
                        "tpsl": tpsl or "tp",
                    }
                },
            }
        elif order_type == "limit":
            order_spec = {
                "a": asset_index,
                "b": is_buy,
                "p": price_str,
                "s": size_str,
                "r": reduce_only,
                "t": {"limit": {"tif": "Gtc"}},
            }
        else:
            # market (IOC)
            order_spec = {
                "a": asset_index,
                "b": is_buy,
                "p": price_str,
                "s": size_str,
                "r": reduce_only,
                "t": {"limit": {"tif": "Ioc"}},
            }

        action: dict[str, Any] = {
            "type": "order",
            "orders": [order_spec],
            "grouping": "na",
        }
        if builder_address:
            action["builder"] = {
                "b": builder_address,
                "f": builder_fee,
            }
        return action

    def _build_tpsl_order_action(
        self,
        asset_index: int,
        is_buy: bool,
        price_str: str,
        size_str: str,
        tp_price_str: Optional[str] = None,
        sl_price_str: Optional[str] = None,
        tp_execution_price_str: Optional[str] = None,
        sl_execution_price_str: Optional[str] = None,
        builder_address: str = "",
        builder_fee: int = 0,
    ) -> dict[str, Any]:
        """构建 TP/SL 组合订单 action (normalTpSl grouping)"""
        # 主单 — 市价 IOC
        main_order = {
            "a": asset_index,
            "b": is_buy,
            "p": price_str,
            "s": size_str,
            "r": False,
            "t": {"limit": {"tif": "Ioc"}},
        }

        orders = [main_order]

        # TP 单 — 反向触发
        if tp_price_str:
            tp_order = {
                "a": asset_index,
                "b": not is_buy,
                "p": tp_execution_price_str or tp_price_str,
                "s": size_str,
                "r": True,
                "t": {
                    "trigger": {
                        "isMarket": True,
                        "triggerPx": tp_price_str,
                        "tpsl": "tp",
                    }
                },
            }
            orders.append(tp_order)

        # SL 单 — 反向触发
        if sl_price_str:
            sl_order = {
                "a": asset_index,
                "b": not is_buy,
                "p": sl_execution_price_str or sl_price_str,
                "s": size_str,
                "r": True,
                "t": {
                    "trigger": {
                        "isMarket": True,
                        "triggerPx": sl_price_str,
                        "tpsl": "sl",
                    }
                },
            }
            orders.append(sl_order)

        action: dict[str, Any] = {
            "type": "order",
            "orders": orders,
            "grouping": "normalTpsl",
        }
        if builder_address:
            action["builder"] = {
                "b": builder_address,
                "f": builder_fee,
            }
        return action

    @staticmethod
    def _build_cancel_action(asset_index: int, order_id: int) -> dict[str, Any]:
        """构建撤单 action"""
        return {
            "type": "cancel",
            "cancels": [{"a": asset_index, "o": order_id}],
        }

    @staticmethod
    def _build_leverage_action(asset_index: int, leverage: int, is_cross: bool = True) -> dict[str, Any]:
        """构建杠杆设置 action"""
        return {
            "type": "updateLeverage",
            "asset": asset_index,
            "isCross": is_cross,
            "leverage": leverage,
        }

    def _build_transfer_action(self, amount: str, to_perp: bool) -> dict[str, Any]:
        """构建 USDC 划转 action (用户级签名)"""
        nonce = int(time.time() * 1000)
        hyperliquid_chain = "Testnet" if settings.USE_TESTNET else "Mainnet"
        signature_chain_id = (
            HyperliquidFundingActionService.ARBITRUM_SEPOLIA_SIGNATURE_CHAIN_ID
            if settings.USE_TESTNET
            else HyperliquidFundingActionService.ARBITRUM_MAINNET_SIGNATURE_CHAIN_ID
        )
        return {
            "type": "usdClassTransfer",
            "amount": amount,
            "toPerp": to_perp,
            "nonce": nonce,
            "hyperliquidChain": hyperliquid_chain,
            "signatureChainId": hex(signature_chain_id),
        }

    # ------------------------------------------------------------------
    # 签名 & 提交
    # ------------------------------------------------------------------

    async def _sign_and_submit_l1(
        self,
        agent_private_key: str,
        action: dict[str, Any],
        nonce: int,
    ) -> dict[str, Any]:
        """用 Agent Key 签名 L1 typed data 并提交到 /exchange"""
        typed_data = self.action_service._build_l1_typed_data(action=action, nonce=nonce)
        signature_hex = self._sign_l1_typed_data(agent_private_key=agent_private_key, typed_data=typed_data)
        return await self.api_client.post_exchange_action(
            action=action,
            nonce=nonce,
            signature=self.action_service._split_signature(signature_hex),
        )

    @staticmethod
    def _sign_l1_typed_data(agent_private_key: str, typed_data: dict[str, Any]) -> str:
        """使用 agent private key 签名 EIP-712 typed data"""
        signable = encode_typed_data(full_message=typed_data)
        signed = Account.sign_message(signable, private_key=agent_private_key)
        return signed.signature.hex()

    # ------------------------------------------------------------------
    # Agent Key 管理
    # ------------------------------------------------------------------

    def _get_agent_private_key(self, wallet: HLUserWallet) -> str:
        """获取并校验 agent private key"""
        encrypted = (wallet.agent_private_key_encrypted or "").strip()
        if not encrypted:
            raise ValueError(f"资金钱包缺少 agent_private_key_encrypted: {wallet.wallet_address}")

        private_key = self.agent_key_service.decrypt_private_key(encrypted)
        signer = Account.from_key(private_key)
        if signer.address.lower() != str(wallet.agent_address or "").strip().lower():
            raise ValueError(
                f"解密后的 agent 私钥与数据库中的 agent_address 不匹配: "
                f"signer={signer.address}, expected={wallet.agent_address}"
            )
        return private_key

    # ------------------------------------------------------------------
    # 市场数据辅助
    # ------------------------------------------------------------------

    async def _resolve_perp_market_spec(self, coin: str) -> PerpMarketSpec:
        """解析永续合约 asset index、数量精度与杠杆信息"""
        result = await self.api_client.get_meta_and_asset_ctxs()
        universe: list[dict[str, Any]] = []

        if isinstance(result, list) and result:
            meta = result[0] if isinstance(result[0], dict) else {}
            universe = meta.get("universe", []) if isinstance(meta, dict) else []
        elif isinstance(result, dict):
            universe = result.get("universe", [])

        target = coin.upper()
        for index, item in enumerate(universe):
            if str(item.get("name", "")).upper() == target:
                raw_max_leverage = item.get("maxLeverage")
                try:
                    max_leverage = int(raw_max_leverage)
                except (TypeError, ValueError):
                    max_leverage = 50

                raw_margin_table_id = item.get("marginTableId")
                margin_table_id: Optional[int]
                try:
                    margin_table_id = int(raw_margin_table_id) if raw_margin_table_id is not None else None
                except (TypeError, ValueError):
                    margin_table_id = None

                return PerpMarketSpec(
                    asset_index=index,
                    sz_decimals=int(item.get("szDecimals", 0)),
                    max_leverage=max(1, max_leverage),
                    margin_table_id=margin_table_id,
                )
        raise ValueError(f"未找到永续币种: {coin}")

    async def _resolve_perp_asset_index(self, coin: str) -> tuple[int, int]:
        """兼容旧调用：返回 asset index 和 szDecimals"""
        market_spec = await self._resolve_perp_market_spec(coin)
        return market_spec.asset_index, market_spec.sz_decimals

    async def _get_mid_price(self, coin: str) -> Decimal:
        """获取币种中间价"""
        mids = await self.api_client.get_all_mids()
        if not isinstance(mids, dict):
            raise ValueError("获取 Hyperliquid 中间价失败")
        raw = mids.get(coin.upper())
        if raw is None:
            raise ValueError(f"未找到 {coin} 的中间价")
        return Decimal(str(raw))

    async def _check_balance(
        self,
        wallet: HLUserWallet,
        size: Decimal,
        order_price: Decimal,
        leverage: Optional[int],
    ) -> None:
        """下单前检查可用余额是否足够覆盖所需保证金。"""
        if leverage is None:
            logger.info("未显式指定杠杆，跳过本地余额预检查: wallet=%s", wallet.wallet_address)
            return

        try:
            state = await self.api_client.get_clearinghouse_state(wallet.wallet_address)
            withdrawable = Decimal(str(state.get("withdrawable", "0")))
        except Exception as exc:
            logger.warning("余额检查失败，跳过: %s", exc)
            return

        effective_leverage = Decimal(str(leverage))
        required_margin = (size * order_price) / effective_leverage

        if withdrawable < required_margin:
            raise ValueError(
                f"可用余额不足: 需要 {required_margin:.2f} USDC 保证金, "
                f"当前可用 {withdrawable:.2f} USDC"
            )

    def _validate_min_perp_order_notional(self, size: Decimal, order_price: Decimal) -> None:
        """永续订单最小名义价值校验。

        Hyperliquid 官方错误文档中明确约束 MinTradeNtl 为 $10。
        """
        notional = size * order_price
        if notional < self._min_perp_order_notional_usd:
            raise ValueError(f"Order must have minimum value of ${self._min_perp_order_notional_usd}.")

    def _validate_leverage(self, leverage: Optional[int], market_spec: PerpMarketSpec, coin: Optional[str] = None) -> None:
        """校验杠杆范围。

        当前按市场元数据中的 asset 级 maxLeverage 拦截；
        细粒度 tier 限制仍以交易所最终校验为准。
        """
        if leverage is None:
            return

        if leverage < 1:
            raise ValueError("杠杆倍数必须大于等于 1")

        if leverage > market_spec.max_leverage:
            target_coin = coin or str(market_spec.asset_index)
            raise ValueError(
                f"杠杆倍数超出限制: {leverage}x，{target_coin} 最大为 {market_spec.max_leverage}x"
            )

    # ------------------------------------------------------------------
    # 格式化辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _build_ioc_price(mid_price: Decimal, side: str, slippage_percent: Decimal) -> Decimal:
        """根据中间价和滑点构建 IOC 价格"""
        factor = Decimal("1") + (slippage_percent / Decimal("100"))
        if side.lower() == "buy":
            return mid_price * factor
        return mid_price / factor

    @staticmethod
    def _format_decimal(value: Decimal, max_decimals: int) -> str:
        """格式化小数，截断到指定精度"""
        quantizer = Decimal("1").scaleb(-max_decimals)
        normalized = value.quantize(quantizer, rounding=ROUND_DOWN).normalize()
        text = format(normalized, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"

    @staticmethod
    def _format_perp_price(value: Decimal, sz_decimals: int, side: str) -> str:
        """格式化永续合约价格 — 遵循 Hyperliquid 精度规则"""
        max_decimal_places = max(0, 6 - sz_decimals)
        integer_digits = len(str(abs(int(value)))) if abs(value) >= 1 else 0
        sig_decimal_places = max(0, 5 - integer_digits)
        decimals = min(max_decimal_places, sig_decimal_places)
        quantizer = Decimal("1").scaleb(-decimals)
        rounding = ROUND_UP if side.lower() == "buy" else ROUND_DOWN
        normalized = value.quantize(quantizer, rounding=rounding).normalize()
        text = format(normalized, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"
