"""
数据脱敏工具
用于隐藏敏感信息的部分内容
"""

def mask_api_key(api_key: str, show_length: int = 4) -> str:
    """脱敏API密钥 """
    if not api_key or len(api_key) <= show_length * 2:
        return "***"

    # 显示前4位和后4位
    prefix = api_key[:show_length]
    suffix = api_key[-show_length:]

    return f"{prefix}***{suffix}"


def mask_secret_key(secret_key: str, show_length: int = 4) -> str:
    """脱敏密钥 """
    if not secret_key or len(secret_key) <= show_length * 2:
        return "***"

    # 显示前4位和后4位
    prefix = secret_key[:show_length]
    suffix = secret_key[-show_length:]

    return f"{prefix}***{suffix}"
