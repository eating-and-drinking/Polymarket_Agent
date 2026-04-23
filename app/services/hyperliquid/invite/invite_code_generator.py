import random
import string

# 邀请码字符集（大写字母 + 数字，避免混淆字符）
INVITE_CODE_CHARS = string.ascii_uppercase.replace('O', '').replace('I', '') + string.digits.replace('0', '').replace('1', '')
INVITE_CODE_LENGTH = 6


def generate_invite_code() -> str:
    """生成6位邀请码

    使用大写字母和数字，排除容易混淆的字符（O、I、0、1）。
    """
    return ''.join(random.choices(INVITE_CODE_CHARS, k=INVITE_CODE_LENGTH))


def validate_invite_code_format(code: str) -> bool:
    """验证邀请码格式

    检查邀请码是否符合格式要求（6位大写字母数字）。
    """
    if not code or len(code) != INVITE_CODE_LENGTH:
        return False

    # 检查是否只包含有效字符
    for char in code:
        if char not in INVITE_CODE_CHARS:
            return False

    return True
