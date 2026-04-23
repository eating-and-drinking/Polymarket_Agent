"""
邀请码生成器单元测试
直接测试 app.services.hyperliquid.invite.invite_code_generator 模块
"""
import pytest
import sys
import os

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app.services.hyperliquid.invite.invite_code_generator import (
    generate_invite_code,
    validate_invite_code_format,
    INVITE_CODE_CHARS,
    INVITE_CODE_LENGTH
)


class TestInviteCodeGenerator:
    """邀请码生成器测试"""

    def test_generate_invite_code_returns_string(self):
        """测试生成邀请码返回字符串"""
        code = generate_invite_code()
        assert isinstance(code, str)

    def test_generate_invite_code_length(self):
        """测试邀请码长度为6位"""
        code = generate_invite_code()
        assert len(code) == INVITE_CODE_LENGTH
        assert len(code) == 6

    def test_generate_invite_code_is_uppercase(self):
        """测试邀请码为大写"""
        code = generate_invite_code()
        assert code.isupper()

    def test_generate_invite_code_is_alphanumeric(self):
        """测试邀请码为字母数字"""
        code = generate_invite_code()
        assert code.isalnum()

    def test_generate_invite_code_uses_valid_chars(self):
        """测试邀请码只使用有效字符"""
        code = generate_invite_code()
        for char in code:
            assert char in INVITE_CODE_CHARS

    def test_generate_multiple_codes_all_unique(self):
        """测试生成多个邀请码都是唯一的"""
        codes = [generate_invite_code() for _ in range(100)]
        unique_codes = set(codes)
        assert len(unique_codes) == 100

    def test_generate_multiple_codes_different(self):
        """测试多次生成的邀请码可能不同"""
        # 生成足够多的邀请码，检查是否有变化
        codes = [generate_invite_code() for _ in range(50)]
        # 至少应该有一些变化（虽然理论上有重复可能）
        unique_count = len(set(codes))
        assert unique_count > 1  # 至少有两种不同的邀请码


class TestValidateInviteCodeFormat:
    """邀请码格式验证测试"""

    def test_validate_valid_code_abc234(self):
        """测试有效邀请码 ABC234 (不含易混淆字符)"""
        assert validate_invite_code_format("ABC234") is True

    def test_validate_valid_code_xyz789(self):
        """测试有效邀请码 XYZ789 (不含易混淆字符)"""
        assert validate_invite_code_format("XYZ789") is True

    def test_validate_valid_code_mix(self):
        """测试有效邀请码混合 (不含1)"""
        assert validate_invite_code_format("A2B3C4") is True
        assert validate_invite_code_format("X9Y8Z7") is True
        assert validate_invite_code_format("ABC234") is True

    def test_validate_lowercase_returns_false(self):
        """测试小写字母返回 False"""
        assert validate_invite_code_format("abc234") is False
        assert validate_invite_code_format("ABC234".lower()) is False

    def test_validate_too_short_returns_false(self):
        """测试太短返回 False"""
        assert validate_invite_code_format("AB12") is False
        assert validate_invite_code_format("ABC") is False

    def test_validate_too_long_returns_false(self):
        """测试太长返回 False"""
        assert validate_invite_code_format("ABC1234") is False
        assert validate_invite_code_format("ABCDEFG") is False  # 7位

    def test_validate_exactly_6_chars(self):
        """测试正好6位"""
        assert validate_invite_code_format("A2B3C4") is True

    def test_validate_7_chars_returns_false(self):
        """测试7位返回 False"""
        assert validate_invite_code_format("ABC1234") is False

    def test_validate_special_chars_returns_false(self):
        """测试包含特殊字符返回 False"""
        assert validate_invite_code_format("AB12!") is False
        assert validate_invite_code_format("AB@34") is False
        assert validate_invite_code_format("A B C1") is False

    def test_validate_empty_string_returns_false(self):
        """测试空字符串返回 False"""
        assert validate_invite_code_format("") is False

    def test_validate_none_returns_false(self):
        """测试 None 返回 False"""
        assert validate_invite_code_format(None) is False

    def test_validate_confusing_chars_not_allowed(self):
        """测试易混淆字符不允许"""
        # O, I, 0, 1 已被排除
        assert 'O' not in INVITE_CODE_CHARS
        assert 'I' not in INVITE_CODE_CHARS
        assert '0' not in INVITE_CODE_CHARS
        assert '1' not in INVITE_CODE_CHARS
        # 验证这些字符不能通过验证
        assert validate_invite_code_format("OOOOOO") is False
        assert validate_invite_code_format("IIIIII") is False
        assert validate_invite_code_format("000000") is False
        assert validate_invite_code_format("111111") is False


class TestInviteCodeConstants:
    """邀请码常量测试"""

    def test_invite_code_length_is_6(self):
        """测试邀请码长度为6"""
        assert INVITE_CODE_LENGTH == 6

    def test_invite_code_chars_excludes_o(self):
        """测试排除 O"""
        assert 'O' not in INVITE_CODE_CHARS

    def test_invite_code_chars_excludes_i(self):
        """测试排除 I"""
        assert 'I' not in INVITE_CODE_CHARS

    def test_invite_code_chars_excludes_0(self):
        """测试排除 0"""
        assert '0' not in INVITE_CODE_CHARS

    def test_invite_code_chars_excludes_1(self):
        """测试排除 1"""
        assert '1' not in INVITE_CODE_CHARS

    def test_invite_code_chars_includes_letters(self):
        """测试包含大写字母"""
        assert 'A' in INVITE_CODE_CHARS
        assert 'Z' in INVITE_CODE_CHARS

    def test_invite_code_chars_includes_digits(self):
        """测试包含数字"""
        assert '2' in INVITE_CODE_CHARS
        assert '9' in INVITE_CODE_CHARS

    def test_invite_code_total_chars_count(self):
        """测试总字符数 (24字母 + 8数字 = 32)"""
        assert len(INVITE_CODE_CHARS) == 32


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
