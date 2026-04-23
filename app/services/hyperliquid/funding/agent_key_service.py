import base64
from dataclasses import dataclass
from hashlib import sha256

from cryptography.fernet import Fernet
from eth_account import Account

from app.core.config import settings


@dataclass
class AgentKeyBundle:
    """Agent Key 生成结果。"""

    agent_address: str
    private_key: str
    private_key_encrypted: str


class AgentKeyService:
    """Agent Key 生成与加解密服务。"""

    def __init__(self, encryption_key: str | None = None):
        raw_key = encryption_key or settings.AGENT_WALLET_ENCRYPTION_KEY
        if not raw_key or not raw_key.strip():
            raise ValueError("未配置 AGENT_WALLET_ENCRYPTION_KEY")
        self.cipher = Fernet(self._build_fernet_key(raw_key))

    def generate_bundle(self) -> AgentKeyBundle:
        """生成 Agent Key，并返回地址和加密后的私钥。"""
        account = Account.create()
        private_key = f"0x{account.key.hex()}"
        return AgentKeyBundle(
            agent_address=account.address,
            private_key=private_key,
            private_key_encrypted=self.encrypt_private_key(private_key),
        )

    def encrypt_private_key(self, private_key: str) -> str:
        """加密 Agent 私钥。"""
        return self.cipher.encrypt(private_key.encode("utf-8")).decode("utf-8")

    def decrypt_private_key(self, encrypted_private_key: str) -> str:
        """解密 Agent 私钥。"""
        return self.cipher.decrypt(encrypted_private_key.encode("utf-8")).decode("utf-8")

    @staticmethod
    def _build_fernet_key(raw_key: str) -> bytes:
        """兼容已是 Fernet Key 或普通字符串的密钥输入。"""
        try:
            decoded = base64.urlsafe_b64decode(raw_key.encode("utf-8"))
            if len(decoded) == 32:
                return raw_key.encode("utf-8")
        except Exception:
            pass

        return base64.urlsafe_b64encode(sha256(raw_key.encode("utf-8")).digest())
