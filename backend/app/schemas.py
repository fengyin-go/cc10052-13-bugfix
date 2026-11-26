"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None
    # 结构化结果类别：FORMAT_ERROR / NOT_EXCEEDED / PLAN_MISMATCH / DUPLICATE 等
    errorType: str | None = None
    duplicate: bool | None = None
    result: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    # 允许测试/页面把计划比例、计数、受理人等参数直接平铺在请求体里。
    model_config = ConfigDict(extra="allow")

    action: str
    remark: str | None = None
    reason: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)

    def context(self) -> dict[str, Any]:
        """合并嵌套 values、平铺扩展字段和备注，形成动作上下文。"""
        data: dict[str, Any] = {}
        extras = self.model_extra or {}
        for key, value in extras.items():
            if key not in ("action", "remark", "reason", "values", "payload", "data", "params"):
                data[key] = value
        # 兼容 {"action": ..., "payload"/"data"/"params": {...}} 风格。
        for container_key in ("payload", "data", "params"):
            container = extras.get(container_key)
            if isinstance(container, dict):
                for key, value in container.items():
                    data.setdefault(key, value)
        if self.values:
            data.update(self.values)
        if self.remark and "remark" not in data:
            data["remark"] = self.remark
        if self.reason and "reason" not in data:
            data["reason"] = self.reason
        return data
