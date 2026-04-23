"""
加密服务模块
用于加密/解密敏感信息（如API密钥）
"""
from cryptography.fernet import Fernet
import base64
from hashlib import sha256
import os
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

class EncryptionService:
    """加密服务"""
    
    _instance = None
    
    def __new__(cls):
        """单例模式"""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        # 从环境变量获取主密钥
        master_key = os.getenv('ENCRYPTION_KEY')
        
        if not master_key:
            logger.warning("ENCRYPTION_KEY not set, using default (NOT FOR PRODUCTION)")
            master_key = "default_encryption_key_change_in_production"
        
        # 使用master key派生加密密钥（32字节）
        key = base64.urlsafe_b64encode(
            sha256(master_key.encode()).digest()
        )
        self.cipher = Fernet(key)
        self._initialized = True
        logger.info("EncryptionService initialized")
    
    def encrypt(self, plaintext: str) -> str:
        """加密字符串"""
        if not plaintext:
            return plaintext
        
        try:
            encrypted = self.cipher.encrypt(plaintext.encode())
            return encrypted.decode()
        except Exception as e:
            logger.exception(f"Encryption failed: {e}")
            raise
    
    def decrypt(self, ciphertext: str) -> str:
        """解密字符串"""
        if not ciphertext:
            return ciphertext
        
        try:
            decrypted = self.cipher.decrypt(ciphertext.encode())
            return decrypted.decode()
        except Exception as e:
            logger.exception(f"Decryption failed: {e}")
            raise
    
    def is_encrypted(self, value: str) -> bool:
        """检查字符串是否已加密"""
        if not value:
            return False

        try:
            # Fernet加密的字符串以gAAAAA开头（Base64编码后）
            self.cipher.decrypt(value.encode())
            return True
        except:
            return False

    def decrypt_if_needed(self, value: str) -> str:
        """如果已加密则解密，否则返回原值（简化调用）"""
        if not value:
            return value
        if self.is_encrypted(value):
            return self.decrypt(value)
        return value

# 创建全局实例
encryption_service = EncryptionService()
