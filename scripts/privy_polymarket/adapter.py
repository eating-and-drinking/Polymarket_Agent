from __future__ import annotations

import os
from dataclasses import dataclass

import httpx
from eth_account.messages import _hash_eip191_message, encode_defunct
from hexbytes import HexBytes

from app.services.privy.wallet_service import PrivyWalletService


@dataclass
class PrivyRemoteSignerAdapter:
    wallet_id: str
    wallet_address: str
    chain_id: int = 137
    service: PrivyWalletService | None = None

    def __post_init__(self) -> None:
        self.wallet_address = self.wallet_address.lower()
        if self.service is None:
            self.service = PrivyWalletService()

    def address(self) -> str:
        return self.wallet_address

    def get_chain_id(self) -> int:
        return self.chain_id

    def sign(self, message_hash: str) -> str:
        return self._sign_raw_hash_sync(message_hash)

    def sign_eip712_struct_hash(self, message_hash: str) -> str:
        signable = encode_defunct(HexBytes(message_hash))
        prefixed_hash = _hash_eip191_message(signable)
        return self._sign_raw_hash_sync('0x' + prefixed_hash.hex())

    def _sign_raw_hash_sync(self, message_hash: str) -> str:
        assert self.service is not None
        self.service._validate_config()
        url = f"{self.service.base_url}/v1/wallets/{self.wallet_id}/rpc"
        body = {
            'method': 'secp256k1_sign',
            'params': {
                'hash': message_hash,
            },
        }
        headers = self.service._build_headers(method='POST', url=url, body=body)

        http_proxy = os.getenv('PRIVY_HTTP_PROXY', '').strip() or None
        https_proxy = os.getenv('PRIVY_HTTPS_PROXY', '').strip() or None
        proxy = https_proxy or http_proxy or None

        with httpx.Client(timeout=20.0, http2=False, proxy=proxy, trust_env=False) as client:
            response = client.post(url, headers=headers, json=body)
            response.raise_for_status()
            result = response.json()

        signature_data = result.get('data') if isinstance(result, dict) else None
        if isinstance(signature_data, dict):
            signature = signature_data.get('signature')
        else:
            signature = signature_data or result.get('signature') or result.get('result')
        if not isinstance(signature, str) or not signature.startswith('0x'):
            raise ValueError('Privy secp256k1_sign 返回异常')
        return signature
