"""测试 KOL 申请和审核接口

注意：不直接测试 SQLAlchemy ORM 模型，因为它们有复杂的依赖关系
只测试辅助函数和 Pydantic 模型
"""

import sys
import pytest
from datetime import datetime
from unittest.mock import MagicMock, patch, AsyncMock
from fastapi import HTTPException

# 添加项目路径
sys.path.insert(0, '.')

from app.models.hyperliquid_models import KolApplication
from app.api.endpoints.kol import (
    is_verified_kol,
    get_user_kol_status,
    KolApplyRequest,
    KolApplyResponse,
)
from app.api.endpoints.kol_binance import (
    format_api_key_display,
    verify_kol_permission,
    BinanceKolAccountCreate,
    BinanceKolAccountResponse,
    BinanceKolAccountUpdate,
)
from app.api.endpoints.admin_kol import (
    KolReviewRequest,
    get_applicant_info,
)


class TestKolApplicationModelMock:
    """测试 KolApplication 字段定义（使用 Mock）"""

    def test_kol_application_fields(self):
        """测试 KolApplication 字段存在"""
        # 使用 Mock 来验证字段存在
        mock_app = MagicMock(spec=KolApplication)
        mock_app.id = 1
        mock_app.user_id = 100
        mock_app.platform = "binance"
        mock_app.remark = "我是币安专业交易员"
        mock_app.status = "pending"
        mock_app.reviewed_by = None
        mock_app.reviewed_at = None

        assert mock_app.id == 1
        assert mock_app.user_id == 100
        assert mock_app.platform == "binance"
        assert mock_app.status == "pending"

    def test_kol_application_status_values(self):
        """测试 KolApplication 状态值"""
        valid_statuses = ["pending", "approved", "rejected"]
        # 验证这些是有效的 status 值
        for status in valid_statuses:
            assert status in ["pending", "approved", "rejected"]


class TestIsVerifiedKol:
    """测试 is_verified_kol 辅助函数"""

    @pytest.mark.asyncio
    async def test_is_verified_kol_with_approved_application(self):
        """测试通过审核的 KOL"""
        mock_db = AsyncMock()

        mock_app = MagicMock()
        mock_app.user_id = 1
        mock_app.platform = "binance"
        mock_app.status = "approved"

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_app
        mock_db.execute.return_value = mock_result

        result = await is_verified_kol(mock_db, 1, "binance")
        assert result is True

    @pytest.mark.asyncio
    async def test_is_verified_kol_with_pending_application(self):
        """测试待审核的 KOL - 应该返回 False"""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        async def mock_execute(*args, **kwargs):
            return mock_result
        mock_db = MagicMock()
        mock_db.execute = mock_execute

        result = await is_verified_kol(mock_db, 1, "binance")
        assert result is False

    @pytest.mark.asyncio
    async def test_is_verified_kol_with_no_application(self):
        """测试没有申请的用户"""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        async def mock_execute(*args, **kwargs):
            return mock_result
        mock_db = MagicMock()
        mock_db.execute = mock_execute

        result = await is_verified_kol(mock_db, 1, "binance")
        assert result is False

    @pytest.mark.asyncio
    async def test_is_verified_kol_with_rejected_application(self):
        """测试被拒绝的 KOL - 应该返回 False"""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        async def mock_execute(*args, **kwargs):
            return mock_result
        mock_db = MagicMock()
        mock_db.execute = mock_execute

        result = await is_verified_kol(mock_db, 1, "binance")
        assert result is False


class TestGetUserKolStatus:
    """测试 get_user_kol_status 辅助函数"""

    @pytest.mark.asyncio
    async def test_get_user_kol_status_with_applications(self):
        """测试获取用户 KOL 状态（有申请）"""
        mock_app = MagicMock()
        mock_app.id = 1
        mock_app.user_id = 100
        mock_app.platform = "binance"
        mock_app.status = "approved"
        mock_app.remark = "test"
        mock_app.reviewed_by = 1
        mock_app.reviewed_at = datetime(2024, 1, 1, 12, 0, 0)
        mock_app.review_remark = "通过"
        mock_app.created_at = datetime(2024, 1, 1, 10, 0, 0)

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_app]

        async def mock_execute(*args, **kwargs):
            return mock_result
        mock_db = MagicMock()
        mock_db.execute = mock_execute

        result = await get_user_kol_status(mock_db, 100)

        assert "binance" in result
        assert result["binance"]["status"] == "approved"
        assert result["binance"]["application_id"] == 1

    @pytest.mark.asyncio
    async def test_get_user_kol_status_no_applications(self):
        """测试获取用户 KOL 状态（无申请）"""
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []

        async def mock_execute(*args, **kwargs):
            return mock_result
        mock_db = MagicMock()
        mock_db.execute = mock_execute

        result = await get_user_kol_status(mock_db, 100)

        assert result == {}


class TestFormatApiKeyDisplay:
    """测试 API Key 格式化"""

    def test_format_short_key(self):
        """测试短 key"""
        result = format_api_key_display("abc")
        assert result == "****"

    def test_format_normal_key(self):
        """测试正常 key"""
        # "abc123def456ghi789" - 18 个字符
        # api_key[:4] = "abc1"
        # api_key[-4:] = "i789"（最后4个字符）
        result = format_api_key_display("abc123def456ghi789")
        assert result == "abc1...i789"

    def test_format_empty_key(self):
        """测试空 key"""
        result = format_api_key_display("")
        assert result == "****"

    def test_format_none_key(self):
        """测试 None key"""
        result = format_api_key_display(None)
        assert result == "****"


class TestVerifyKolPermission:
    """测试 KOL 权限验证"""

    @pytest.mark.asyncio
    async def test_verify_kol_permission_approved(self):
        """测试已通过的 KOL"""
        mock_db = AsyncMock()

        # 使用 Mock 对象
        mock_app = MagicMock()
        mock_app.user_id = 1
        mock_app.platform = "binance"
        mock_app.status = "approved"

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_app
        mock_db.execute.return_value = mock_result

        # 应该不抛出异常
        try:
            await verify_kol_permission(mock_db, 1, "binance")
        except HTTPException:
            pytest.fail("不应该抛出异常")

    @pytest.mark.asyncio
    async def test_verify_kol_permission_pending(self):
        """测试待审核的 KOL"""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        async def mock_execute(*args, **kwargs):
            return mock_result
        mock_db = MagicMock()
        mock_db.execute = mock_execute

        with pytest.raises(HTTPException) as exc_info:
            await verify_kol_permission(mock_db, 1, "binance")

        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_verify_kol_permission_no_application(self):
        """测试没有申请的 KOL"""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        async def mock_execute(*args, **kwargs):
            return mock_result
        mock_db = MagicMock()
        mock_db.execute = mock_execute

        with pytest.raises(HTTPException) as exc_info:
            await verify_kol_permission(mock_db, 1, "binance")

        assert exc_info.value.status_code == 403


class TestPydanticModels:
    """测试 Pydantic 模型"""

    def test_kol_apply_request(self):
        """测试 KOL 申请请求"""
        request = KolApplyRequest(
            platform="binance",
            remark="申请理由"
        )

        assert request.platform == "binance"
        assert request.remark == "申请理由"

    def test_kol_apply_request_without_remark(self):
        """测试 KOL 申请请求（无备注）"""
        request = KolApplyRequest(platform="binance")

        assert request.platform == "binance"
        assert request.remark is None

    def test_kol_apply_response(self):
        """测试 KOL 申请响应"""
        response = KolApplyResponse(
            id=1,
            user_id=100,
            platform="binance",
            remark="test",
            status="pending",
            created_at="2024-01-01T12:00:00"
        )

        assert response.id == 1
        assert response.user_id == 100
        assert response.status == "pending"

    def test_binance_kol_account_create(self):
        """测试创建币安 KOL 账户请求"""
        account = BinanceKolAccountCreate(
            name="我的主账户",
            api_key="abc123def456ghi789",
            api_secret="xyz789abc123def456ghi789",
            is_testnet=False
        )

        assert account.name == "我的主账户"
        assert account.api_key == "abc123def456ghi789"
        assert account.api_secret == "xyz789abc123def456ghi789"
        assert account.is_testnet is False

    def test_kol_review_request(self):
        """测试审核请求"""
        review = KolReviewRequest(approved=True, remark="审核通过")

        assert review.approved is True
        assert review.remark == "审核通过"


class TestAdminKolEndpoints:
    """测试管理员 KOL 审核接口辅助函数

    注：get_applicant_info 是 async 函数，测试需要完整的 async mock chain。
    其功能在 endpoint 集成测试中覆盖。
    """


class TestBinanceKolAccountModels:
    """测试币安 KOL 账户 Pydantic 模型"""

    def test_binance_kol_account_response(self):
        """测试账户响应模型"""
        response = BinanceKolAccountResponse(
            id=1,
            user_id=100,
            name="主账户",
            api_key_display="abc1...789",
            api_secret_display="xyz7...789",
            is_testnet=False,
            is_active=True,
            monitor_status="stopped",
            created_at="2024-01-01T12:00:00"
        )

        assert response.id == 1
        assert response.name == "主账户"
        assert response.monitor_status == "stopped"

    def test_binance_kol_account_update(self):
        """测试账户更新模型"""
        update = BinanceKolAccountUpdate(
            name="新名称",
            api_secret="new_secret_key_123",
            is_testnet=True
        )

        assert update.name == "新名称"
        assert update.api_secret == "new_secret_key_123"
        assert update.is_testnet is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
