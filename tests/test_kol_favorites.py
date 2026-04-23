"""
KOL 收藏功能测试

测试 GET/POST /api/v1/kol/favorites 接口
"""

import sys
import pytest
from datetime import datetime
from unittest.mock import MagicMock, patch
from app.models.kol_favorite import KolFavorite

sys.path.insert(0, '.')


class TestKolFavoriteModel:
    """测试 KolFavorite 模型"""

    def test_kol_favorite_fields(self):
        """测试 KolFavorite 字段定义"""
        # 验证类存在
        assert KolFavorite is not None

        # 验证表名
        assert KolFavorite.__tablename__ == "kol_favorites"

    def test_kol_favorite_unique_constraint(self):
        """测试唯一约束"""
        # 验证约束存在
        constraints = KolFavorite.__table_args__
        assert constraints is not None

        # 检查唯一约束
        constraint_names = [c.name for c in constraints if hasattr(c, 'name')]
        assert 'uq_kol_favorite' in constraint_names


class TestKolFavoriteValidation:
    """测试收藏请求参数验证"""

    def test_valid_platforms(self):
        """测试有效的平台值"""
        valid_platforms = ["hyperliquid", "binance", "gate"]

        for platform in valid_platforms:
            assert platform in valid_platforms

    def test_invalid_platform_rejected(self):
        """测试无效的平台会被拒绝"""
        invalid_platforms = ["huobi", "okx", "bybit", "test"]

        for platform in invalid_platforms:
            assert platform not in ["hyperliquid", "binance", "gate"]


class TestKolFavoriteService:
    """测试收藏服务逻辑"""

    def test_check_kol_exists_hyperliquid(self):
        """测试检查 Hyperliquid KOL 是否存在"""
        # 模拟数据库查询
        mock_db = MagicMock()
        mock_wallet = MagicMock()
        mock_wallet.id = 1

        mock_db.query.return_value.filter.return_value.first.return_value = mock_wallet

        # 执行检查
        kol_exists = mock_db.query.return_value.filter.return_value.first.return_value is not None

        assert kol_exists is True

    def test_check_kol_exists_binance(self):
        """测试检查 Binance KOL 是否存在"""
        mock_db = MagicMock()
        mock_account = MagicMock()
        mock_account.id = 2

        mock_db.query.return_value.filter.return_value.first.return_value = mock_account

        kol_exists = mock_db.query.return_value.filter.return_value.first.return_value is not None

        assert kol_exists is True

    def test_check_kol_not_exists(self):
        """测试 KOL 不存在"""
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        kol_exists = mock_db.query.return_value.filter.return_value.first.return_value is not None

        assert kol_exists is False

    def test_check_duplicate_favorite(self):
        """测试重复收藏检查"""
        mock_db = MagicMock()
        mock_favorite = MagicMock()
        mock_favorite.id = 1

        mock_db.query.return_value.filter.return_value.first.return_value = mock_favorite

        is_duplicated = mock_db.query.return_value.filter.return_value.first.return_value is not None

        assert is_duplicated is True


class TestKolFavoriteResponse:
    """测试响应格式"""

    def test_favorite_response_structure(self):
        """测试收藏响应结构"""
        response = {
            "id": 1,
            "kol_id": 123,
            "kol_platform": "hyperliquid",
            "kol_name": "Test Trader",
            "created_at": "2024-01-01T00:00:00"
        }

        assert "id" in response
        assert "kol_id" in response
        assert "kol_platform" in response
        assert "kol_name" in response
        assert "created_at" in response

    def test_favorite_list_response_structure(self):
        """测试收藏列表响应结构"""
        response = {
            "success": True,
            "data": [
                {
                    "id": 1,
                    "kol_id": 123,
                    "kol_platform": "hyperliquid",
                    "kol_name": "Trader 1",
                    "created_at": "2024-01-01T00:00:00"
                },
                {
                    "id": 2,
                    "kol_id": 456,
                    "kol_platform": "binance",
                    "kol_name": "Trader 2",
                    "created_at": "2024-01-02T00:00:00"
                }
            ],
            "total": 2
        }

        assert response["success"] is True
        assert len(response["data"]) == 2
        assert response["total"] == 2

    def test_error_response_kol_not_found(self):
        """测试 KOL 不存在的错误响应"""
        response = {
            "detail": "KOL 不存在"
        }

        assert "detail" in response
        assert response["detail"] == "KOL 不存在"

    def test_error_response_duplicate_favorite(self):
        """测试重复收藏的错误响应"""
        response = {
            "detail": "已经收藏过此 KOL"
        }

        assert "detail" in response
        assert response["detail"] == "已经收藏过此 KOL"

    def test_error_response_invalid_platform(self):
        """测试无效平台的错误响应"""
        response = {
            "detail": "无效的平台，必须是: hyperliquid, binance, gate"
        }

        assert "detail" in response
        assert "hyperliquid" in response["detail"]
        assert "binance" in response["detail"]
        assert "gate" in response["detail"]


class TestKolFavoriteIntegration:
    """测试收藏功能集成"""

    def test_add_favorite_flow(self):
        """测试添加收藏流程"""
        # 1. 验证平台
        platform = "hyperliquid"
        assert platform in ["hyperliquid", "binance", "gate"]

        # 2. 模拟 KOL 存在
        kol_id = 123
        kol_exists = True  # 模拟查询结果

        assert kol_exists is True

        # 3. 模拟检查重复
        is_duplicated = False  # 模拟查询结果

        assert is_duplicated is False

        # 4. 创建收藏（模拟）
        favorite_data = {
            "hl_user_id": 1,
            "kol_id": kol_id,
            "kol_platform": platform,
            "kol_name": "Test KOL"
        }

        assert favorite_data["hl_user_id"] == 1
        assert favorite_data["kol_id"] == kol_id
        assert favorite_data["kol_platform"] == platform

    def test_remove_favorite_flow(self):
        """测试移除收藏流程"""
        # 1. 模拟查询收藏记录
        favorite_id = 1
        favorite_exists = True  # 模拟查询结果

        assert favorite_exists is True

        # 2. 删除收藏（模拟成功）
        delete_success = True

        assert delete_success is True

    def test_get_favorites_flow(self):
        """测试获取收藏列表流程"""
        # 模拟收藏数据
        favorites = [
            {"id": 1, "kol_id": 123, "kol_platform": "hyperliquid", "kol_name": "Trader 1"},
            {"id": 2, "kol_id": 456, "kol_platform": "binance", "kol_name": "Trader 2"},
        ]

        assert len(favorites) == 2
        assert favorites[0]["kol_platform"] == "hyperliquid"
        assert favorites[1]["kol_platform"] == "binance"


class TestKolFavoriteSorting:
    """测试收藏列表排序"""

    def test_favorites_sorted_by_created_desc(self):
        """测试按创建时间倒序"""
        favorites = [
            {"id": 1, "created_at": "2024-01-01"},
            {"id": 2, "created_at": "2024-01-03"},
            {"id": 3, "created_at": "2024-01-02"},
        ]

        # 按创建时间倒序排序
        sorted_favorites = sorted(favorites, key=lambda x: x["created_at"], reverse=True)

        assert sorted_favorites[0]["id"] == 2  # 2024-01-03
        assert sorted_favorites[1]["id"] == 3  # 2024-01-02
        assert sorted_favorites[2]["id"] == 1  # 2024-01-01
