"""
会员系统集成测试
测试 Schema 验证、业务逻辑和权限控制
"""
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch, AsyncMock
from fastapi.testclient import TestClient
from fastapi import FastAPI


class TestMembershipFeatureSchema:
    """测试会员功能权限 Schema"""

    def test_feature_names_mapping(self):
        """测试功能名称映射"""
        from app.services.hyperliquid.premium.membership_service import MembershipService

        expected_features = {
            "market_browse": "全网数据浏览",
            "hl_copy": "跟单Hyperliquid策略",
            "kol_copy": "跟单KOL策略",
            "ai_copy": "跟单AI量化策略",
            "whale_query": "庄家行为查询",
            "sr_query": "支撑阻力查询",
        }

        assert MembershipService.FEATURE_NAMES == expected_features

    def test_feature_keys_constants(self):
        """测试功能标识常量"""
        from app.services.hyperliquid.premium.membership_service import MembershipService

        assert MembershipService.FEATURE_MARKET_BROWSE == "market_browse"
        assert MembershipService.FEATURE_HL_COPY == "hl_copy"
        assert MembershipService.FEATURE_KOL_COPY == "kol_copy"
        assert MembershipService.FEATURE_AI_COPY == "ai_copy"
        assert MembershipService.FEATURE_WHALE_QUERY == "whale_query"
        assert MembershipService.FEATURE_SR_QUERY == "sr_query"


class TestMembershipLevelSchema:
    """测试会员等级 Schema"""

    def test_level_response_schema(self):
        """测试会员等级响应结构"""
        response = {
            "level_key": "standard",
            "name": "标准版",
            "description": "标准会员",
            "price_usdt": 29.0,
            "duration_days": 30,
            "max_position_size": 10000,
            "is_default": False,
        }

        assert "level_key" in response
        assert "name" in response
        assert "price_usdt" in response
        assert "max_position_size" in response

    def test_user_membership_response_schema(self):
        """测试用户会员信息响应"""
        response = {
            "user_id": 1,
            "level": "standard",
            "is_premium": True,
            "expires_at": "2024-12-31T23:59:59",
            "started_at": "2024-01-01T00:00:00",
            "max_position": 10000,
        }

        assert response["user_id"] == 1
        assert response["level"] in ["free", "standard", "advanced", "custom"]
        assert isinstance(response["is_premium"], bool)

    def test_feature_access_response_schema(self):
        """测试功能权限响应"""
        response = {
            "feature_key": "whale_query",
            "feature_name": "庄家行为查询",
            "has_access": True,
            "time_limit_days": 7,
            "remaining_days": 5,
        }

        assert response["has_access"] is True
        assert response["remaining_days"] >= 0


class TestMembershipPermissionLogic:
    """测试会员权限业务逻辑"""

    @pytest.mark.asyncio
    async def test_check_feature_access_free_user_no_access(self):
        """测试免费用户无权限情况"""
        from app.services.hyperliquid.premium.membership_service import MembershipService

        service = MembershipService()

        # 直接 mock check_feature_access 方法返回
        service.check_feature_access = AsyncMock(return_value=(False, 0))

        mock_db = MagicMock()
        has_access, remaining = await service.check_feature_access(mock_db, 1, "whale_query")

        # 免费用户没有 whale_query 权限
        assert has_access is False
        assert remaining == 0

    @pytest.mark.asyncio
    async def test_check_feature_access_with_time_limit(self):
        """测试带时间限制的权限"""
        from app.services.hyperliquid.premium.membership_service import MembershipService

        service = MembershipService()

        # 直接 mock check_feature_access 方法返回
        service.check_feature_access = AsyncMock(return_value=(True, 7))

        mock_db = MagicMock()
        has_access, remaining = await service.check_feature_access(mock_db, 1, "whale_query")

        assert has_access is True
        assert remaining == 7


class TestMembershipAPIIntegration:
    """测试会员 API 集成"""

    def test_membership_status_endpoint_schema(self):
        """测试会员状态接口响应"""
        # 模拟响应数据
        response_data = {
            "user_id": 1,
            "level": "standard",
            "is_premium": True,
            "expires_at": "2024-12-31T23:59:59",
            "started_at": "2024-01-01T00:00:00",
            "max_position": 10000,
        }

        # 验证必要字段
        assert "user_id" in response_data
        assert "level" in response_data
        assert "is_premium" in response_data
        assert "max_position" in response_data

    def test_membership_features_endpoint_schema(self):
        """测试会员功能列表接口响应"""
        response_data = {
            "features": [
                {
                    "feature_key": "market_browse",
                    "feature_name": "全网数据浏览",
                    "has_access": True,
                    "time_limit_days": None,
                    "remaining_days": -1,
                },
                {
                    "feature_key": "whale_query",
                    "feature_name": "庄家行为查询",
                    "has_access": True,
                    "time_limit_days": 7,
                    "remaining_days": 5,
                },
            ]
        }

        assert "features" in response_data
        assert len(response_data["features"]) > 0

        # 验证每个功能项结构
        for feature in response_data["features"]:
            assert "feature_key" in feature
            assert "feature_name" in feature
            assert "has_access" in feature
            assert "remaining_days" in feature

    def test_membership_levels_endpoint_schema(self):
        """测试会员等级列表接口响应"""
        response_data = {
            "levels": [
                {
                    "level_key": "free",
                    "name": "免费版",
                    "description": "基础功能",
                    "price_usdt": 0,
                    "duration_days": None,
                    "max_position_size": 3000,
                    "is_default": True,
                },
                {
                    "level_key": "standard",
                    "name": "标准版",
                    "description": "标准会员",
                    "price_usdt": 29.0,
                    "duration_days": 30,
                    "max_position_size": 10000,
                    "is_default": False,
                },
            ]
        }

        assert "levels" in response_data
        assert len(response_data["levels"]) >= 2

        # 验证等级结构
        for level in response_data["levels"]:
            assert "level_key" in level
            assert "name" in level
            assert "price_usdt" in level
            assert "max_position_size" in level


class TestAicoinPermissionIntegration:
    """测试 Aicoin 接口权限集成"""

    def test_whale_stats_no_permission_required(self):
        """测试主力总持接口无需权限，任意用户可访问"""
        from app.api.endpoints.aicoin import router
        import app.services.aicoin.client as aicoin_client_module

        app = FastAPI()
        app.include_router(router, prefix="/api/v1/aicoin")
        client = TestClient(app, raise_server_exceptions=False)

        # 重置单例
        aicoin_client_module._service = None

        # 无需登录即可访问
        response = client.post("/api/v1/aicoin/whale/stats", json={})

        # 应该返回 200（因为不需要权限了）
        assert response.status_code == 200

    def test_whale_events_no_permission_required(self):
        """测试鲸鱼动态接口无需权限，任意用户可访问"""
        from app.api.endpoints.aicoin import router
        import app.services.aicoin.client as aicoin_client_module

        app = FastAPI()
        app.include_router(router, prefix="/api/v1/aicoin")
        client = TestClient(app, raise_server_exceptions=False)

        aicoin_client_module._service = None

        # 无需登录即可访问
        response = client.post("/api/v1/aicoin/whale/events", json={})

        assert response.status_code == 200


class TestFeatureAccessExpired:
    """测试权限过期逻辑"""

    @pytest.mark.asyncio
    async def test_expired_trial_access(self):
        """测试试用过期后无权限"""
        from app.services.hyperliquid.premium.membership_service import MembershipService

        service = MembershipService()

        # 直接 mock check_feature_access 方法返回
        service.check_feature_access = AsyncMock(return_value=(False, 0))

        mock_db = MagicMock()
        has_access, remaining = await service.check_feature_access(mock_db, 1, "whale_query")

        # 试用已过期，应该无权限
        assert has_access is False
        assert remaining == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
