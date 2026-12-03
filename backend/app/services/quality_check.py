"""质量审查领域服务：跨模块约束 — 审查覆盖各数据模块，整改后重置审查状态。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class QualityCheckService(BaseModuleService):
    MODULE = "quality_check"
    ENTITY = "审查记录"
    OPERATION_TERM = "开始审查"
    ACTION_HOLD = None
    LIST_FIELDS = ["审查对象", "审查类型", "审查标准", "审查结论", "不符合项", "审查人", "审查日期", "备注说明"]
    REQUIRED_FIELDS = ["审查对象", "审查类型", "审查标准"]
    STATUS_ORDER = ["待审查", "审查中", "已通过", "需整改"]
    ACTION_RULES = {"开始审查": "审查中", "签署意见": "已通过", "退回整改": "需整改"}
    NEGATIVE_ACTIONS = []

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """签署意见前需填写审查结论。"""
        if action == "签署意见":
            if not str(entry.get("审查结论", "")).strip():
                return f"cross_constraint_quality_check_no_conclusion"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """退回整改时，将被审查模块的数据标记为异常待修正。"""
        if action != "退回整改":
            return
        review_target = entry.get("审查对象", "")
        for mod_key in store.module_names():
            if mod_key in ("quality_check", "data_archive"):
                continue
            with store.mutate(mod_key):
                mod_rows = store.rows(mod_key)
                for row in mod_rows:
                    if any(
                        str(row.get(f, "")) == review_target
                        for f in ["报告编号", "钻孔编号", "试验编号", "测试编号", "项目编号"]
                    ):
                        row["pending"] = True
                        row["abnormal"] = True

    def audit_all_modules(self) -> dict[str, Any]:
        """对所有模块执行质量审计，返回待整改项列表。"""
        audit_result: dict[str, Any] = {"modules": {}, "total_issues": 0}
        for mod_key in store.module_names():
            if mod_key in ("quality_check", "data_archive"):
                continue
            rows = store.rows(mod_key)
            issues = sum(1 for r in rows if r.get("abnormal"))
            pending = sum(1 for r in rows if r.get("pending"))
            audit_result["modules"][mod_key] = {
                "total": len(rows),
                "issues": issues,
                "pending": pending,
                "clean": len(rows) - issues - pending,
            }
            audit_result["total_issues"] += issues
        return audit_result