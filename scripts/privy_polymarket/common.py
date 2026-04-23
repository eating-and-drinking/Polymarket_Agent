from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / '.env')


@dataclass
class VerifyConfig:
    privy_app_id: str = os.getenv('PRIVY_APP_ID', '')
    privy_app_secret: str = os.getenv('PRIVY_APP_SECRET', '')
    privy_api_base_url: str = os.getenv('PRIVY_API_BASE_URL', 'https://api.privy.io')
    privy_wallet_id: str = os.getenv('PRIVY_WALLET_ID', '')
    privy_wallet_address: str = os.getenv('PRIVY_WALLET_ADDRESS', '')
    privy_authorization_private_key: str = os.getenv('PRIVY_AUTHORIZATION_PRIVATE_KEY', '')

    polymarket_funder_address: str = os.getenv('POLYMARKET_FUNDER_ADDRESS', '')
    polymarket_signature_type: str = os.getenv('POLYMARKET_SIGNATURE_TYPE', '2')
    polymarket_bridge_url: str = os.getenv('POLYMARKET_BRIDGE_URL', 'https://bridge.polymarket.com')
    polymarket_clob_url: str = os.getenv('POLYMARKET_CLOB_URL', 'https://clob.polymarket.com')
    polygon_rpc_url: str = os.getenv('POLYGON_RPC_URL', '')
    polymarket_collateral_address: str = os.getenv('POLYMARKET_COLLATERAL_ADDRESS', '0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174')
    polymarket_allowance_spender: str = os.getenv('POLYMARKET_ALLOWANCE_SPENDER', '')

    polymarket_api_key: str = os.getenv('POLYMARKET_API_KEY', '')
    polymarket_api_secret: str = os.getenv('POLYMARKET_API_SECRET', '')
    polymarket_api_passphrase: str = os.getenv('POLYMARKET_API_PASSPHRASE', '')
    polymarket_market_id: str = os.getenv('POLYMARKET_MARKET_ID', '')
    polymarket_token_id: str = os.getenv('POLYMARKET_TOKEN_ID', '')


def get_config() -> VerifyConfig:
    return VerifyConfig()


def section(title: str) -> None:
    print(f'\n=== {title} ===')


def info(label: str, value: object) -> None:
    print(f'[INFO] {label}: {value}')


def success(message: str) -> None:
    print(f'[PASS] {message}')


def warn(message: str) -> None:
    print(f'[WARN] {message}')


def fail(message: str, exit_code: int = 1) -> None:
    print(f'[FAIL] {message}')
    raise SystemExit(exit_code)


def require(value: Optional[str], name: str) -> str:
    if not value:
        fail(f'缺少必需环境变量: {name}')
    return value
