"""
通用 API 响应模型
统一所有接口的响应格式
"""
from typing import Any, Generic, List, Optional, TypeVar
from pydantic import BaseModel, Field

T = TypeVar('T')


class ApiResponse(BaseModel):
    """通用 API 响应"""
    model_config = {"extra": "allow"}

    code: int = Field(default=0, description="状态码，与 HTTP 状态码一致")
    message: Optional[str] = Field(default="success", description="提示信息")
    data: Any = Field(default=None, description="响应数据")
    success: bool = Field(default=True, description="请求是否成功")
    error: Optional[str] = Field(default=None, description="错误信息")


class ApiListResponse(BaseModel, Generic[T]):
    """通用列表响应（带分页）"""
    model_config = {"extra": "allow"}

    code: int = Field(default=0, description="状态码，与 HTTP 状态码一致")
    message: Optional[str] = Field(default="success", description="提示信息")
    success: bool = Field(default=True, description="请求是否成功")
    data: List[T] = Field(default_factory=list, description="数据列表")
    total: int = Field(default=0, description="总数量")
    page: int = Field(default=1, description="当前页码")
    pageSize: int = Field(default=20, description="每页数量")
    limit: Optional[int] = Field(default=None, description="每页限制")
    duration: Optional[int] = Field(default=None, description="耗时(毫秒)")


class ApiDataResponse(BaseModel, Generic[T]):
    """通用数据响应（单条）"""
    model_config = {"extra": "allow"}

    code: int = Field(default=0, description="状态码，与 HTTP 状态码一致")
    message: Optional[str] = Field(default="success", description="提示信息")
    success: bool = Field(default=True, description="请求是否成功")
    data: Optional[T] = Field(default=None, description="响应数据")
    timestamp: Optional[int] = Field(default=None, description="时间戳")
    duration: Optional[int] = Field(default=None, description="耗时(毫秒)")


class ApiMessageResponse(BaseModel):
    """通用消息响应（仅返回消息）"""
    model_config = {"extra": "allow"}

    code: int = Field(default=0, description="状态码，与 HTTP 状态码一致")
    message: str = Field(description="提示信息")
    success: bool = Field(default=True, description="请求是否成功")
