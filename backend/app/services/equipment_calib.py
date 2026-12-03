"""仪器标定领域服务：跨模块约束 — 标定状态影响 in_situ_test/lab_test/drilling_log 操作。

标定判定本身不在这里，统一由 ``app.calibration`` 提供；本服务只负责标定
记录的办理（确认、过期、停用、撤回凭据）和停用时的联动。
"""
from __future__ import annotations

from typing import Any

from app import calibration
from app.services.base import BaseModuleService
from app.store import store


class EquipmentCalibService(BaseModuleService):
    MODULE = "equipment_calib"
    ENTITY = "标定记录"
    OPERATION_TERM = "确认标定"
    ACTION_HOLD = None
    LIST_FIELDS = ["仪器名称", "仪器编号", "标定日期", "标定结果", "有效期至", "标定人", "标定机构", "备注说明"]
    REQUIRED_FIELDS = ["仪器名称", "仪器编号", "标定日期"]
    STATUS_ORDER = ["待标定", "已标定", "已过期", "不合格"]
    ACTION_RULES = {"确认标定": "已标定", "标记过期": "已过期", "停用设备": "不合格", "撤回凭据": "已标定"}
    NEGATIVE_ACTIONS = ["停用设备"]
    # 标定详情要保留当时出具的证书、设备以及撤回原因；这些字段不进入列表，
    # 以免改变既有接口的字段集合，但会完整保存在详情里。
    EXTRA_FIELDS = [
        "证书编号",
        "设备序列号",
        "凭据编号",
        "绑定委托",
        "凭据状态",
        "撤回原因",
        "核发依据",
        "核发时间",
    ]

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action != "撤回凭据":
            return super()._run_action(entry_id, action, values)

        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        reason = str((values or {}).get("撤回原因") or "").strip()
        if reason:
            entry["撤回原因"] = reason
        elif not entry.get("撤回原因"):
            entry["撤回原因"] = "错绑凭据，由标定员撤回"

        # 重投撤回保持幂等：证书、设备和首次撤回原因都保留，不改写历史。
        entry["凭据状态"] = calibration.CREDENTIAL_REVOKED
        entry["pending"] = False
        return entry, f"{self.ENTITY}已撤回凭据"

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """设备停用时，只联动实际使用了这台设备、且尚未受理的记录。

        已受理且未被撤回的原位试验保留原办理记录，不能用停用来否定它；
        它后续只能凭绑定到本委托的凭据提交复核。
        """
        if action != "停用设备":
            return
        serial = str(entry.get("仪器编号") or "")
        affected_modules = ["in_situ_test", "lab_test", "drilling_log"]
        for mod_key in affected_modules:
            with store.mutate(mod_key):
                for row in store.rows(mod_key):
                    self._mark_affected(row, mod_key, serial)

    @staticmethod
    def _mark_affected(row: dict[str, Any], module: str, serial: str) -> None:
        used = str(row.get("实际使用仪器") or "")
        if used:
            if used != serial:
                return
        elif not row.get("pending"):
            # 没有记录实际仪器的旧数据，沿用原联动：只处理仍在途的记录。
            return

        if module == "in_situ_test" and row.get("受理状态") == "已受理":
            # 受理过的委托不因停用被判异常；复核时另行核验凭据。
            row.setdefault("待核原因", "设备已停用，复核须使用绑定本委托的凭据")
            return
        if not row.get("受理状态"):
            row["待核原因"] = f"使用设备{serial}已停用，需重新核验"
        row["abnormal"] = True

    def get_valid_equipment(self) -> list[dict[str, Any]]:
        """获取所有有效标定的设备（供其他模块检查）。"""
        return calibration.snapshot().valid_rows

    def check_equipment_readiness(self) -> dict[str, Any]:
        """检查设备就绪状态，供工作台看板展示。"""
        rows = store.rows(self.MODULE)
        total = len(rows)
        valid = sum(1 for r in rows if calibration.is_calibrated_and_clear(r))
        expired = sum(1 for r in rows if r.get("status") == "已过期")
        abnormal = sum(1 for r in rows if r.get("abnormal"))
        return {
            "total_equipment": total,
            "valid": valid,
            "expired": expired,
            "abnormal": abnormal,
            "readiness_pct": round(valid / total * 100, 1) if total else 0,
            "can_operate": valid > 0,
        }
