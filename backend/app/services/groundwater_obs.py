"""水文观测领域服务：跨模块约束 — 观测以钻孔为前提，异常水位联动标记钻孔异常。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class GroundwaterObsService(BaseModuleService):
    MODULE = "groundwater_obs"
    ENTITY = "水文记录"
    OPERATION_TERM = "确认记录"
    ACTION_HOLD = None
    LIST_FIELDS = ["钻孔编号", "初见水位", "稳定水位", "观测日期", "水温数据", "观测人", "水位状态", "备注说明"]
    REQUIRED_FIELDS = ["钻孔编号", "初见水位", "稳定水位"]
    STATUS_ORDER = ["待观测", "已观测", "已确认", "异常水位"]
    ACTION_RULES = {"确认记录": "已观测", "复测水位": "已确认", "标记异常": "异常水位"}
    NEGATIVE_ACTIONS = []

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """确认记录前钻孔须已钻进。"""
        if action == "确认记录":
            bh_id = entry.get("钻孔编号", "")
            bh_rows = store.rows("borehole_record")
            bh = next((r for r in bh_rows if r.get("钻孔编号") == bh_id), None)
            if not bh:
                return f"cross_constraint_groundwater_{bh_id}_borehole_not_found"
            if bh.get("status") == "待开孔":
                return f"cross_constraint_groundwater_{bh_id}_borehole_not_started"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """标记异常水位时联动钻孔异常标记。"""
        if action == "标记异常":
            bh_id = entry.get("钻孔编号", "")
            with store.mutate("borehole_record"):
                bh_rows = store.rows("borehole_record")
                for bh in bh_rows:
                    if bh.get("钻孔编号") == bh_id:
                        bh["abnormal"] = True
                        break

    def get_water_level_report(self, borehole_id: str) -> dict[str, Any]:
        """获取钻孔水位报告。"""
        rows = store.rows(self.MODULE)
        gw = next((r for r in rows if r.get("钻孔编号") == borehole_id), None)
        if not gw:
            return {"borehole_id": borehole_id, "error": "无水文观测记录"}
        return {
            "borehole_id": borehole_id,
            "initial_water_level": gw.get("初见水位", ""),
            "stable_water_level": gw.get("稳定水位", ""),
            "water_temp": gw.get("水温数据", ""),
            "water_state": gw.get("水位状态", ""),
            "status": gw.get("status", ""),
            "observer": gw.get("观测人", ""),
        }