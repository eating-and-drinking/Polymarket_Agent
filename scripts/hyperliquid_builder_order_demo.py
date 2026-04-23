import argparse
import asyncio
import json
import time
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from typing import Any

from eth_account import Account
from eth_account.messages import encode_typed_data
from sqlalchemy import select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.hyperliquid_models import HLUserWallet
from app.services.hyperliquid.api.hyperliquid_api_client import get_hyperliquid_client
from app.services.hyperliquid.funding.action_service import HyperliquidFundingActionService
from app.services.hyperliquid.funding.agent_key_service import AgentKeyService


class BuilderOrderDemoService:
    """最小 Hyperliquid 下单 demo，用于验证 builder 分佣。"""

    def __init__(self) -> None:
        self.api_client = get_hyperliquid_client(use_testnet=settings.USE_TESTNET)
        self.agent_key_service = AgentKeyService()
        self.action_service = HyperliquidFundingActionService(
            api_client=self.api_client,
        )

    async def place_order(
        self,
        wallet_address: str,
        coin: str,
        side: str,
        size: Decimal,
        slippage_percent: Decimal,
        price: Decimal | None,
    ) -> dict[str, Any]:
        wallet = await self._load_wallet(wallet_address)
        agent_private_key = self._get_agent_private_key(wallet)
        asset_index, sz_decimals = await self._resolve_perp_asset_index(coin)
        mid_price = await self._get_mid_price(coin)
        order_price = price or self._build_ioc_price(
            mid_price=mid_price,
            side=side,
            slippage_percent=slippage_percent,
        )

        builder_address = settings.HYPERLIQUID_BUILDER_ADDRESS.strip().lower()
        if not builder_address:
            raise ValueError("未配置 HYPERLIQUID_BUILDER_ADDRESS")

        builder_fee_tenths_bps = int(
            HyperliquidFundingActionService.percent_to_tenths_of_bps_str(
                settings.HYPERLIQUID_BUILDER_FEE_RATE
            )
        )

        nonce = int(time.time() * 1000)
        action = {
            "type": "order",
            "orders": [
                {
                    "a": asset_index,
                    "b": side.lower() == "buy",
                    "p": self._format_perp_price(order_price, sz_decimals=sz_decimals, side=side),
                    "s": self._format_decimal(size, max_decimals=6),
                    "r": False,
                    "t": {"limit": {"tif": "Ioc"}},
                }
            ],
            "grouping": "na",
            "builder": {
                "b": builder_address,
                "f": builder_fee_tenths_bps,
            },
        }

        typed_data = self.action_service._build_l1_typed_data(action=action, nonce=nonce)
        signature_hex = self._sign_l1_typed_data(agent_private_key=agent_private_key, typed_data=typed_data)
        response = await self.api_client.post_exchange_action(
            action=action,
            nonce=nonce,
            signature=self.action_service._split_signature(signature_hex),
        )

        return {
            "wallet_address": wallet.wallet_address,
            "agent_address": wallet.agent_address,
            "coin": coin.upper(),
            "side": side.lower(),
            "asset_index": asset_index,
            "mid_price": str(mid_price),
            "order_price": str(order_price),
            "size": str(size),
            "builder_address": builder_address,
            "builder_fee_tenths_bps": builder_fee_tenths_bps,
            "nonce": nonce,
            "exchange_response": response,
            "builder_fills_url": self._build_builder_fills_url(builder_address),
        }

    async def _load_wallet(self, wallet_address: str) -> HLUserWallet:
        async with AsyncSessionLocal() as db:
            res = await db.execute(
                select(HLUserWallet).where(HLUserWallet.wallet_address == wallet_address).limit(1)
            )
            wallet = res.scalar_one_or_none()
        if wallet is None:
            raise ValueError(f"未找到资金钱包: {wallet_address}")
        if not (wallet.agent_address or "").strip():
            raise ValueError(f"资金钱包缺少 agent_address: {wallet_address}")
        if not (wallet.agent_private_key_encrypted or "").strip():
            raise ValueError(f"资金钱包缺少 agent_private_key_encrypted: {wallet_address}")
        return wallet

    def _get_agent_private_key(self, wallet: HLUserWallet) -> str:
        encrypted = (wallet.agent_private_key_encrypted or "").strip()
        private_key = self.agent_key_service.decrypt_private_key(encrypted)
        signer = Account.from_key(private_key)
        if signer.address.lower() != str(wallet.agent_address or "").strip().lower():
            raise ValueError("解密后的 agent 私钥与数据库中的 agent_address 不匹配")
        return private_key

    async def _resolve_perp_asset_index(self, coin: str) -> tuple[int, int]:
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
                return index, int(item.get("szDecimals", 0))
        raise ValueError(f"未找到永续币种: {coin}")

    async def _get_mid_price(self, coin: str) -> Decimal:
        mids = await self.api_client.get_all_mids()
        if not isinstance(mids, dict):
            raise ValueError("获取 Hyperliquid 中间价失败")
        raw = mids.get(coin.upper())
        if raw is None:
            raise ValueError(f"未找到 {coin} 的中间价")
        return Decimal(str(raw))

    @staticmethod
    def _build_ioc_price(mid_price: Decimal, side: str, slippage_percent: Decimal) -> Decimal:
        factor = Decimal("1") + (slippage_percent / Decimal("100"))
        if side.lower() == "buy":
            return mid_price * factor
        return mid_price / factor

    @staticmethod
    def _format_decimal(value: Decimal, max_decimals: int) -> str:
        quantizer = Decimal("1").scaleb(-max_decimals)
        normalized = value.quantize(quantizer, rounding=ROUND_DOWN).normalize()
        text = format(normalized, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"

    @staticmethod
    def _format_perp_price(value: Decimal, sz_decimals: int, side: str) -> str:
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

    @staticmethod
    def _build_builder_fills_url(builder_address: str) -> str:
        day = time.strftime("%Y%m%d", time.gmtime())
        return (
            "https://stats-data.hyperliquid.xyz/"
            f"{'Testnet' if settings.USE_TESTNET else 'Mainnet'}/builder_fills/"
            f"{builder_address.lower()}/{day}.csv.lz4"
        )

    @staticmethod
    def _sign_l1_typed_data(agent_private_key: str, typed_data: dict[str, Any]) -> str:
        signable = encode_typed_data(full_message=typed_data)
        signed = Account.sign_message(signable, private_key=agent_private_key)
        return signed.signature.hex()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Hyperliquid Builder Fee 下单 Demo")
    parser.add_argument("--wallet-address", required=True, help="资金钱包地址")
    parser.add_argument("--coin", default="ETH", help="永续币种，例如 ETH / BTC")
    parser.add_argument("--side", choices=["buy", "sell"], default="buy", help="下单方向")
    parser.add_argument("--size", required=True, help="下单数量，例如 0.01")
    parser.add_argument(
        "--slippage-percent",
        default="3",
        help="IOC 价格相对中间价的滑点百分比，默认 3",
    )
    parser.add_argument(
        "--price",
        default="",
        help="可选，显式指定委托价格；为空时按中间价和滑点自动生成 IOC 价格",
    )
    return parser.parse_args()


async def async_main() -> None:
    args = parse_args()
    service = BuilderOrderDemoService()
    result = await service.place_order(
        wallet_address=args.wallet_address.strip(),
        coin=args.coin.strip(),
        side=args.side.strip().lower(),
        size=Decimal(str(args.size)),
        slippage_percent=Decimal(str(args.slippage_percent)),
        price=Decimal(str(args.price)) if args.price else None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(async_main())
