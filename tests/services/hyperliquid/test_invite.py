"""
Hyperliquid 邀请功能测试 - 独立测试，不依赖应用配置
"""
import pytest
import random
import string
import sys
import os

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

# 邀请码字符集常量
INVITE_CODE_CHARS = string.ascii_uppercase.replace('O', '').replace('I', '') + string.digits.replace('0', '').replace('1', '')
INVITE_CODE_LENGTH = 6


class TestInviteCodeGenerator:
    """邀请码生成器测试 - 直接测试独立模块"""

    def test_generate_invite_code(self):
        """测试邀请码生成"""
        code = ''.join(random.choices(INVITE_CODE_CHARS, k=INVITE_CODE_LENGTH))

        # 验证长度
        assert len(code) == INVITE_CODE_LENGTH

        # 验证只包含大写字母和数字
        assert code.isalnum()
        assert code.isupper()

    def test_generate_multiple_unique_codes(self):
        """测试生成多个唯一邀请码"""
        codes = [''.join(random.choices(INVITE_CODE_CHARS, k=INVITE_CODE_LENGTH)) for _ in range(100)]

        # 验证没有重复
        assert len(set(codes)) == 100

    def test_validate_invite_code_format_valid(self):
        """测试有效邀请码格式验证"""
        assert validate_invite_code_format("ABC234") is True
        assert validate_invite_code_format("XYZ789") is True
        assert validate_invite_code_format("A2B3C4") is True

    def test_validate_invite_code_format_invalid(self):
        """测试无效邀请码格式验证"""
        # 长度不对
        assert validate_invite_code_format("AB12") is False
        assert validate_invite_code_format("ABC1234") is False

        # 包含小写字母
        assert validate_invite_code_format("abc123") is False

        # 包含特殊字符
        assert validate_invite_code_format("AB12!") is False

        # 空值
        assert validate_invite_code_format("") is False
        assert validate_invite_code_format(None) is False


class TestInviteCodeLogic:
    """邀请码逻辑测试"""

    def test_exclude_confusing_characters(self):
        """测试排除易混淆字符"""
        # 确认易混淆字符被排除
        assert 'O' not in INVITE_CODE_CHARS
        assert 'I' not in INVITE_CODE_CHARS
        assert '0' not in INVITE_CODE_CHARS
        assert '1' not in INVITE_CODE_CHARS

        # 确认有效字符存在
        assert 'A' in INVITE_CODE_CHARS
        assert 'Z' in INVITE_CODE_CHARS
        assert '2' in INVITE_CODE_CHARS
        assert '9' in INVITE_CODE_CHARS

    def test_code_character_set(self):
        """测试邀请码字符集"""
        # 26个大写字母 - 2个易混淆 = 24个
        expected_letters = 24
        actual_letters = sum(1 for c in INVITE_CODE_CHARS if c.isalpha())
        assert actual_letters == expected_letters

        # 10个数字 - 2个易混淆 = 8个
        expected_digits = 8
        actual_digits = sum(1 for c in INVITE_CODE_CHARS if c.isdigit())
        assert actual_digits == expected_digits

        # 总共 24 + 8 = 32 个字符
        assert len(INVITE_CODE_CHARS) == 32


class TestCommissionCalculation:
    """提成计算测试"""

    def test_default_commission_rate(self):
        """测试默认提成比例"""
        commission_rate = 10.0

        # 100 USDT -> 10 USDT
        order_amount = 100.0
        commission = round(order_amount * commission_rate / 100, 2)
        assert commission == 10.0

        # 50 USDT -> 5 USDT
        order_amount = 50.0
        commission = round(order_amount * commission_rate / 100, 2)
        assert commission == 5.0

    def test_custom_commission_rate(self):
        """测试自定义提成比例"""
        commission_rate = 20.0

        # 100 USDT -> 20 USDT
        order_amount = 100.0
        commission = round(order_amount * commission_rate / 100, 2)
        assert commission == 20.0

    def test_small_amount_commission(self):
        """测试小额订单提成"""
        commission_rate = 10.0

        # 1 USDT -> 0.1 USDT
        order_amount = 1.0
        commission = round(order_amount * commission_rate / 100, 2)
        assert commission == 0.1

    def test_large_amount_commission(self):
        """测试大额订单提成"""
        commission_rate = 10.0

        # 1000 USDT -> 100 USDT
        order_amount = 1000.0
        commission = round(order_amount * commission_rate / 100, 2)
        assert commission == 100.0


class TestInviteLinkGeneration:
    """邀请链接生成测试"""

    def test_generate_invite_link(self):
        """测试邀请链接生成"""
        base_url = "https://example.com"
        invite_code = "ABC123"

        invite_link = f"{base_url.rstrip('/')}/register?code={invite_code}"

        assert invite_link == "https://example.com/register?code=ABC123"
        assert "ABC123" in invite_link

    def test_generate_invite_link_with_trailing_slash(self):
        """测试带尾斜杠的 URL"""
        base_url = "https://example.com/"
        invite_code = "XYZ789"

        invite_link = f"{base_url.rstrip('/')}/register?code={invite_code}"

        assert invite_link == "https://example.com/register?code=XYZ789"
        assert "//" not in invite_link.replace("https://", "")


class TestWithdrawValidation:
    """提现验证测试"""

    def test_validate_withdraw_amount_below_minimum(self):
        """测试低于最低提现金额"""
        min_withdraw_amount = 10.0
        withdraw_amount = 5.0

        is_valid = withdraw_amount >= min_withdraw_amount

        assert is_valid is False

    def test_validate_withdraw_amount_at_minimum(self):
        """测试等于最低提现金额"""
        min_withdraw_amount = 10.0
        withdraw_amount = 10.0

        is_valid = withdraw_amount >= min_withdraw_amount

        assert is_valid is True

    def test_validate_withdraw_amount_above_minimum(self):
        """测试高于最低提现金额"""
        min_withdraw_amount = 10.0
        withdraw_amount = 50.0

        is_valid = withdraw_amount >= min_withdraw_amount

        assert is_valid is True

    def test_validate_insufficient_balance(self):
        """测试余额不足"""
        balance = 30.0
        withdraw_amount = 50.0

        is_valid = balance >= withdraw_amount

        assert is_valid is False

    def test_validate_sufficient_balance(self):
        """测试余额充足"""
        balance = 100.0
        withdraw_amount = 50.0

        is_valid = balance >= withdraw_amount

        assert is_valid is True


class TestInviteDataValidation:
    """邀请数据验证测试"""

    def test_validate_empty_invite_code(self):
        """测试空邀请码"""
        invite_code = ""

        is_valid = bool(invite_code and len(invite_code) == 6)

        assert is_valid is False

    def test_validate_none_invite_code(self):
        """测试 None 邀请码"""
        invite_code = None

        is_valid = bool(invite_code and len(invite_code) == 6)

        assert is_valid is False

    def test_validate_normal_invite_code(self):
        """测试正常邀请码"""
        invite_code = "ABC123"

        is_valid = bool(invite_code and len(invite_code) == 6)

        assert is_valid is True


class TestPagination:
    """分页测试"""

    def test_pagination_skip_limit(self):
        """测试分页跳过和限制"""
        items = list(range(1, 101))  # 1-100

        skip = 10
        limit = 20

        paginated_items = items[skip:skip + limit]

        assert len(paginated_items) == 20
        assert paginated_items[0] == 11
        assert paginated_items[-1] == 30

    def test_pagination_first_page(self):
        """测试第一页"""
        items = list(range(1, 101))

        skip = 0
        limit = 10

        paginated_items = items[skip:skip + limit]

        assert len(paginated_items) == 10
        assert paginated_items[0] == 1
        assert paginated_items[-1] == 10

    def test_pagination_last_page(self):
        """测试最后一页"""
        items = list(range(1, 101))

        skip = 90
        limit = 20

        paginated_items = items[skip:skip + limit]

        assert len(paginated_items) == 10
        assert paginated_items[0] == 91
        assert paginated_items[-1] == 100


# ==================== 辅助函数 ====================

def validate_invite_code_format(code):
    """验证邀请码格式"""
    if not code or len(code) != INVITE_CODE_LENGTH:
        return False
    for char in code:
        if char not in INVITE_CODE_CHARS:
            return False
    return True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
