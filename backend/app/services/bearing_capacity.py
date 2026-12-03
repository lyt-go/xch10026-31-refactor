"""承载力分析领域服务：跨模块约束 — 分析基于原位测试数据，提交前需复核。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class BearingCapacityService(BaseModuleService):
    MODULE = "bearing_capacity"
    ENTITY = "分析结果"
    OPERATION_TERM = "开始分析"
    ACTION_HOLD = None
    LIST_FIELDS = ["分析对象", "持力层深度", "承载力特征值", "变形模量", "分析依据", "分析人", "分析日期", "备注说明"]
    REQUIRED_FIELDS = ["分析对象", "持力层深度", "承载力特征值"]
    STATUS_ORDER = ["待分析", "分析中", "已提交", "已复核"]
    ACTION_RULES = {"开始分析": "分析中", "提交结果": "已提交", "复核通过": "已复核"}
    NEGATIVE_ACTIONS = []

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """开始分析前：必须有对应的原位测试数据且至少已完成。"""
        if action == "开始分析":
            test_id = entry.get("分析对象", "")
            test_rows = store.rows("in_situ_test")
            test = next((r for r in test_rows if r.get("测试编号") == test_id), None)
            if not test:
                return f"cross_constraint_bearing_{test_id}_test_not_found"
            if test.get("status") not in ("已记录", "已测试"):
                return f"cross_constraint_bearing_{test_id}_test_not_recorded"
        if action == "提交结果":
            try:
                fak = float(str(entry.get("承载力特征值", "0")).replace("kPa", "").strip())
            except (ValueError, TypeError):
                fak = 0
            if fak <= 0:
                return f"cross_constraint_bearing_invalid_kpa"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """复核通过后，将分析结果关联到该测试钻孔的数据归档。"""
        if action == "复核通过":
            test_id = entry.get("分析对象", "")
            test_rows = store.rows("in_situ_test")
            test = next((r for r in test_rows if r.get("测试编号") == test_id), None)
            if test:
                borehole_id = test.get("测试钻孔", "")
                with store.mutate("borehole_record"):
                    bh_rows = store.rows("borehole_record")
                    for bh in bh_rows:
                        if bh.get("钻孔编号") == borehole_id:
                            bh["pending"] = False
                            break

    def compute_capacity_from_test(
        self, test_id: str, n_value: float | None = None
    ) -> dict[str, Any]:
        """基于标准贯入试验N值计算承载力估算值（Terzaghi简化法）。"""
        result = {"test_id": test_id, "method": "SPT-N值法", "n_value": n_value}
        if n_value is None:
            result["capacity_kpa"] = None
            result["note"] = "缺少N值，无法计算"
            return result
        # 简化公式：fak ≈ 35 * N for N <= 50 (kPa)
        capacity = min(35 * n_value, 2000)
        result["capacity_kpa"] = round(capacity, 1)
        result["bearing_stratum"] = "持力层估值"
        return result