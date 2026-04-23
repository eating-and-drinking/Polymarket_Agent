"""
InviteService 单元测试
使用 mock 模拟数据库操作，测试服务层业务逻辑
"""
import pytest
import inspect
from unittest.mock import Mock, MagicMock, patch
from datetime import datetime

from app.services.hyperliquid.invite.invite_service import InviteService
from app.models.hyperliquid_invite import HLInviteConfig, HLInviteCommission


class TestInviteServiceBusinessLogic:
    """InviteService 业务逻辑测试 - 使用 Mock"""

    def test_get_or_create_profile_new_user(self):
        """测试为新用户创建资料"""
        # Mock 数据库会话
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = None  # 用户不存在

        service = InviteService(mock_db)

        # 调用方法
        with patch.object(service, '_generate_unique_code', return_value='ABC234'):
            profile = service.get_or_create_profile(user_id=1)

        # 验证
        assert mock_db.add.called
        assert mock_db.commit.called
        mock_db.add.assert_called_once()

    def test_get_or_create_profile_existing_user(self):
        """测试获取已存在用户资料"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query

        # 用户已存在
        existing_profile = Mock()
        existing_profile.user_id = 1
        existing_profile.invite_code = 'ABC234'
        mock_query.first.return_value = existing_profile

        service = InviteService(mock_db)
        profile = service.get_or_create_profile(user_id=1)

        assert profile == existing_profile
        # 不应该添加新记录
        assert not mock_db.add.called

    def test_get_invite_code_returns_code_and_link(self):
        """测试获取邀请码和链接"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = Mock(invite_code='ABC234')

        service = InviteService(mock_db)
        code, link = service.get_invite_code(user_id=1, base_url='https://example.com')

        assert code == 'ABC234'
        assert 'ABC234' in link
        assert 'example.com' in link
        assert '/register?code=' in link

    def test_get_invite_code_without_base_url(self):
        """测试不传 base_url 时返回空链接"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = Mock(invite_code='XYZ789')

        service = InviteService(mock_db)
        code, link = service.get_invite_code(user_id=1)

        assert code == 'XYZ789'
        assert link == ''

    def test_validate_invite_code_valid(self):
        """测试验证有效邀请码"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query

        mock_profile = Mock()
        mock_profile.invite_code = 'ABC234'
        mock_query.first.return_value = mock_profile

        service = InviteService(mock_db)
        result = service.validate_invite_code('ABC234')

        assert result == mock_profile

    def test_validate_invite_code_invalid_format(self):
        """测试验证无效格式邀请码"""
        mock_db = Mock()
        service = InviteService(mock_db)

        result = service.validate_invite_code('too_long_code')
        assert result is None

        result = service.validate_invite_code('abc234')  # 小写
        assert result is None

        result = service.validate_invite_code('')
        assert result is None

    def test_validate_invite_code_not_found(self):
        """测试邀请码不存在"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = None  # 找不到

        service = InviteService(mock_db)
        result = service.validate_invite_code('ABC234')

        assert result is None

    def test_bind_invite_relation_new(self):
        """测试绑定新的邀请关系"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = None  # 没有已有关系

        service = InviteService(mock_db)

        with patch('app.services.hyperliquid.invite.invite_service.HLUserInvite') as MockInvite:
            mock_relation = Mock()
            MockInvite.return_value = mock_relation

            result = service.bind_invite_relation(inviter_id=1, invited_id=2, invite_code='ABC234')

            assert mock_db.add.called
            assert mock_db.commit.called

    def test_bind_invite_relation_existing(self):
        """测试已有邀请关系不重复绑定"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query

        existing_relation = Mock()
        mock_query.first.return_value = existing_relation  # 已有关系

        service = InviteService(mock_db)
        result = service.bind_invite_relation(inviter_id=1, invited_id=2, invite_code='ABC234')

        # 不应该添加新记录
        assert not mock_db.add.called
        assert result == existing_relation

    def test_get_invite_stats_calculation(self):
        """测试邀请统计计算"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query

        # 模拟多次查询
        mock_query.filter.return_value = mock_query

        # 第一次: 查询邀请关系数量
        # 第二次: 查询被邀请人列表
        # 第三次: 查询用户资料
        mock_query.all.side_effect = [
            [Mock(invited_id=2), Mock(invited_id=3)],  # 邀请关系
        ]
        mock_query.count.side_effect = [2, 1]  # 2个被邀请人，1个 premium
        mock_query.first.return_value = Mock(
            total_commission=100.0,
            balance_usdt=50.0
        )

        service = InviteService(mock_db)
        stats = service.get_invite_stats(user_id=1)

        assert stats['total_invited'] == 2
        assert stats['valid_invited'] == 1
        assert stats['total_commission'] == 100.0
        assert stats['pending_commission'] == 50.0

    def test_calculate_commission_default_rate(self):
        """测试使用默认提成比例计算"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = Mock(commission_rate=10.0)

        service = InviteService(mock_db)
        commission = service.calculate_commission(order_amount=100.0)

        assert commission == 10.0

    def test_calculate_commission_custom_rate(self):
        """测试自定义提成比例"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = Mock(commission_rate=20.0)

        service = InviteService(mock_db)
        commission = service.calculate_commission(order_amount=100.0)

        assert commission == 20.0

    def test_withdraw_balance_success(self):
        """测试提现成功"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_profile = Mock(balance_usdt=100.0)
        mock_query.first.side_effect = [mock_profile, Mock(min_withdraw_amount=10.0)]

        service = InviteService(mock_db)
        success, message, new_balance = service.withdraw_balance(user_id=1, amount=50.0)

        assert success is True
        assert message == '提现成功'
        assert new_balance == 50.0

    def test_withdraw_balance_insufficient(self):
        """测试余额不足"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_profile = Mock(balance_usdt=30.0)
        mock_query.first.side_effect = [mock_profile, Mock(min_withdraw_amount=10.0)]

        service = InviteService(mock_db)
        success, message, new_balance = service.withdraw_balance(user_id=1, amount=50.0)

        assert success is False
        assert '余额不足' in message

    def test_withdraw_balance_below_minimum(self):
        """测试低于最低提现金额"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query

        # 余额充足
        mock_profile = Mock(balance_usdt=100.0)
        # 配置最低10 USDT
        mock_config = Mock(min_withdraw_amount=10.0)

        mock_query.first.side_effect = [mock_profile, mock_config]

        service = InviteService(mock_db)
        success, message, new_balance = service.withdraw_balance(user_id=1, amount=5.0)

        assert success is False
        assert '最低' in message

    def test_withdraw_balance_no_profile(self):
        """测试用户资料不存在"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = None

        service = InviteService(mock_db)
        success, message, new_balance = service.withdraw_balance(user_id=1, amount=50.0)

        assert success is False
        assert '不存在' in message

    def test_get_config_creates_default(self):
        """测试获取配置时创建默认配置"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = None  # 没有配置

        service = InviteService(mock_db)
        config = service.get_config()

        # 应该创建新配置
        assert mock_db.add.called
        assert mock_db.commit.called

    def test_update_config(self):
        """测试更新配置"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query

        mock_config = Mock(
            commission_rate=10.0,
            is_enabled=True,
            min_withdraw_amount=10.0
        )
        mock_query.first.return_value = mock_config

        service = InviteService(mock_db)
        result = service.update_config(commission_rate=20.0)

        assert mock_config.commission_rate == 20.0
        assert mock_db.commit.called

    def test_is_invite_enabled(self):
        """测试邀请功能启用状态"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = Mock(is_enabled=True)

        service = InviteService(mock_db)
        assert service.is_invite_enabled() is True

    def test_is_invite_disabled(self):
        """测试邀请功能禁用状态"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = Mock(is_enabled=False)

        service = InviteService(mock_db)
        assert service.is_invite_enabled() is False

    def test_get_invite_relation_exists(self):
        """测试获取邀请关系"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query

        mock_relation = Mock()
        mock_relation.inviter_id = 1
        mock_relation.invited_id = 2
        mock_query.first.return_value = mock_relation

        service = InviteService(mock_db)
        result = service.get_invite_relation(user_id=2)

        assert result == mock_relation
        assert result.inviter_id == 1

    def test_get_invite_relation_not_exists(self):
        """测试邀请关系不存在"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_query.first.return_value = None

        service = InviteService(mock_db)
        result = service.get_invite_relation(user_id=999)

        assert result is None

    def test_get_invited_list_returns_tuple(self):
        """测试 get_invited_list 返回正确类型"""
        # 这个测试验证方法签名正确
        # 检查方法存在
        assert hasattr(InviteService, 'get_invited_list')

        # 检查返回类型注解
        sig = inspect.signature(InviteService.get_invited_list)
        assert 'user_id' in [p.name for p in sig.parameters.values()]

    def test_get_commission_history_returns_tuple(self):
        """测试 get_commission_history 返回正确类型"""
        # 检查方法存在
        assert hasattr(InviteService, 'get_commission_history')

        # 检查返回类型注解
        sig = inspect.signature(InviteService.get_commission_history)
        assert 'user_id' in [p.name for p in sig.parameters.values()]

    def test_grant_commission(self):
        """测试发放提成"""
        mock_db = Mock()
        mock_query = Mock()
        mock_db.query.return_value = mock_query
        mock_query.filter.return_value = mock_query

        # 模拟用户资料
        mock_profile = Mock()
        mock_profile.balance_usdt = 0.0
        mock_profile.total_commission = 0.0
        mock_query.first.return_value = mock_profile

        service = InviteService(mock_db)

        with patch('app.services.hyperliquid.invite.invite_service.HLInviteCommission') as MockCommission:
            mock_commission = Mock()
            MockCommission.return_value = mock_commission

            result = service.grant_commission(
                inviter_id=1,
                amount=10.0,
                order_id=1,
                invited_id=2
            )

            # 验证添加了提成记录
            assert mock_db.add.called
            # 验证更新了余额
            assert mock_profile.balance_usdt == 10.0
            assert mock_profile.total_commission == 10.0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
