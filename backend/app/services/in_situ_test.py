"""原位测试领域服务：跨模块约束 — 测试以钻孔为操作场地，测试数据联动承载力分析。

标定判定的实际使用：
  * 受理（开始测试）时把本次实际使用的仪器、凭据绑定到这条委托，形成可复查的
    办理记录；
  * 记录数据时使用统一的标定判定；
  * 复核提交只有受理时绑定到本委托的凭据（且未被撤回）可以继续使用，其他新
    动作不能借用；未受理的旧申请只有待核原因；
  * 设备停用不影响已受理且未撤回的委托，也允许它凭既有证据另行核发真实凭据。
"""
from __future__ import annotations

from typing import Any

from app import calibration
from app.services.base import BaseModuleService
from app.store import store

EQUIPMENT_ALIASES = ("实际使用仪器", "使用仪器", "仪器编号", "仪器")
ACCEPTED = "已受理"
CORRECTION_POST = "仪器组（设备更正岗）"
CORRECTION_MATERIAL = "有设备序列号的原始测次交接单及其签字证书"


class InSituTestService(BaseModuleService):
    MODULE = "in_situ_test"
    ENTITY = "测试记录"
    OPERATION_TERM = "开始测试"
    ACTION_HOLD = None
    LIST_FIELDS = ["测试编号", "测试钻孔", "测试类型", "测试深度", "测试结果", "操作人", "测试日期", "备注说明"]
    REQUIRED_FIELDS = ["测试编号", "测试钻孔", "测试类型"]
    STATUS_ORDER = ["待测试", "已测试", "已记录", "异常数据"]
    ACTION_RULES = {"开始测试": "已测试", "记录数据": "已记录", "标记异常": "异常数据"}
    # 扩展动作：不套用通用状态表，自带办理与回执。
    EXTRA_ACTIONS = {"提交复核", "设备更正复核"}
    # 动作随请求可提交本次实际使用的仪器；复核只认受理时绑定的凭据，
    # 不允许请求临时覆盖，避免借用别的委托的凭据。
    ACTION_VALUE_FIELDS = list(EQUIPMENT_ALIASES)
    # 登记/动作一律把这些别名归一成同一字段。
    FIELD_ALIASES = {alias: "实际使用仪器" for alias in EQUIPMENT_ALIASES}
    NEGATIVE_ACTIONS = []
    EXTRA_FIELDS = [
        "实际使用仪器",
        "受理凭据",
        "受理状态",
        "受理时间",
        "复核结论",
        "复核凭据",
        "复核使用仪器",
        "本次复查结论",
        "本次复查凭据",
        "本次复查使用仪器",
        "待核原因",
        "待交材料",
        "待核岗位",
    ]

    # ------------ 通用动作 ------------

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """开始测试前钻孔须已钻进；记录数据前设备须已标定。"""
        if action == "开始测试":
            bh_id = entry.get("测试钻孔", "")
            bh_rows = store.rows("borehole_record")
            bh = next((r for r in bh_rows if r.get("钻孔编号") == bh_id), None)
            if not bh:
                return f"cross_constraint_in_situ_{bh_id}_borehole_not_found"
            if bh.get("status") == "待开孔":
                return f"cross_constraint_in_situ_{bh_id}_borehole_not_started"
            return self._check_acceptance_equipment(entry)
        if action == "记录数据":
            # 与原口径一致：在本办理边界内读取标定资料，台账非空且无一台有效
            # 设备时拒绝；已受理委托的凭据检查只发生在复核提交。
            if not calibration.can_start_action():
                return "cross_constraint_in_situ_no_valid_equipment"
        return None

    def _check_acceptance_equipment(self, entry: dict[str, Any]) -> str | None:
        """受理前核验本次实际使用的仪器；已停用设备不可用于新受理。"""
        serial = str(entry.get("实际使用仪器") or "")
        if not serial:
            return None
        record = calibration.snapshot().find(serial)
        if record is None:
            # 台账里没有这台设备：沿用「空台账放行」口径，另记待核原因。
            entry["待核原因"] = f"标定资料未收录设备{serial}，需核验"
            return None
        if not calibration.is_calibrated_and_clear(record):
            if (record.get("status") == calibration.CALIBRATED
                    and calibration.is_credential_revoked(record)):
                # 设备仍标定有效，只是这一份凭据被撤回：不能靠旧凭据受理，
                # 但可以依据既有证据重新核发后再办。
                entry["待核原因"] = f"设备{serial}的凭据已撤回，需重新核发"
                return f"cross_constraint_in_situ_credential_revoked_{serial}"
            entry["待核原因"] = f"设备{serial}已停用或异常，需重新核验"
            return f"cross_constraint_in_situ_equipment_disabled_{serial}"

        entrustment = str(entry.get("测试编号") or "")
        if not any(
            calibration.is_credential_active(row) and self._bindable(row, entrustment, serial)
            for row in calibration.snapshot().rows
        ):
            # 该设备的凭据已绑定到别的委托，其他新动作不能借用。
            entry["待核原因"] = f"设备{serial}的凭据已绑定其他委托，需重新核发"
            return f"cross_constraint_in_situ_credential_bound_{serial}"
        return None

    # ------------ 扩展动作：复核 ------------

    def _run_extra_action(
        self, entry: dict[str, Any], action: str
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "提交复核":
            if entry.get("受理状态") != ACCEPTED:
                return None, self._unaccepted_review_message(entry)
            if self._check_review_credential(entry):
                return self._block_review(
                    entry, "受理凭据已撤回，且尚未补交更正单")
            return self._approve_review(entry)
        return self._request_correction(entry)

    @staticmethod
    def _unaccepted_review_message(entry: dict[str, Any]) -> str:
        """未受理的旧申请只有待核原因。"""
        reason = str(entry.get("待核原因") or "").strip() or "未记录"
        return f"原委托未受理，无复核凭据；待核原因：{reason}"

    def _check_review_credential(self, entry: dict[str, Any]) -> str | None:
        """受理过的委托提交复核前，绑定凭据必须仍可用或已补发。"""
        if entry.get("受理状态") != ACCEPTED:
            return "cross_constraint_in_situ_review_not_accepted"
        if entry.get("受理凭据") is None:
            # 受理时没有绑到任何凭据（如标定资料为空）：复核不追加设备门槛。
            return None
        entrustment = str(entry.get("测试编号") or "")
        credential = calibration.usable_bound_credential(
            entry.get("受理凭据"), entrustment
        )
        if isinstance(credential, dict):
            return None
        if credential is False and calibration.find_replacement_credential(entrustment):
            return None
        return "cross_constraint_in_situ_review_credential_revoked"

    def _approve_review(
        self, entry: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        entrustment = str(entry.get("测试编号") or "")
        credential = calibration.usable_bound_credential(
            entry.get("受理凭据"), entrustment
        )
        if not isinstance(credential, dict):
            # 绑定凭据已撤回，但已依据既有证据补发了真实凭据。
            replacement = calibration.find_replacement_credential(entrustment)
            if replacement is None:
                if entry.get("受理凭据") is None:
                    return self._approve_without_credential(entry)
                return self._block_review(
                    entry, "未找到绑定本委托的受理凭据")
            credential = replacement
        self._record_review_basis(entry, credential)
        return entry, self._review_conclusion(entry, credential)

    def _approve_without_credential(
        self, entry: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """受理时标定资料为空、没有出具凭据：复核沿用当时记录继续办理。"""
        serial = str(entry.get("实际使用仪器") or "")
        actual = f"实际使用设备 {serial}" if serial else "受理时无标定凭据"
        entry["复核结论"] = f"复核完成：{actual}"
        entry["是否已复核"] = True
        entry["pending"] = False
        return entry, f"测试记录已提交复核：{actual}"

    def _block_review(
        self, entry: dict[str, Any], reason: str
    ) -> tuple[dict[str, Any] | None, str]:
        entry["待核岗位"] = CORRECTION_POST
        entry["待交材料"] = CORRECTION_MATERIAL
        message = f"{reason}，待负责岗位核验后重试"
        if entry.get("是否已复核"):
            # 已经完成的历史复核不被改写，只记录本次复查未通过。
            entry["本次复查结论"] = message
        else:
            entry["复核结论"] = message
            # 未受理的旧申请只留待核原因，不进入复核办理。
            if entry.get("受理状态") != ACCEPTED:
                entry["待核原因"] = message
        return None, (
            f"{reason}；负责岗位：{CORRECTION_POST}；待交材料：{CORRECTION_MATERIAL}"
        )

    def _record_review_basis(
        self, entry: dict[str, Any], credential: dict[str, Any]
    ) -> None:
        # 留痕：首次复核时记下当时出具的设备与凭据；再次复查只更新复查字段，
        # 不改写已经完成的历史复核记录。
        if not entry.get("是否已复核"):
            entry["复核凭据"] = credential.get("id")
            entry["复核使用仪器"] = str(
                credential.get("设备序列号") or credential.get("仪器编号") or ""
            )
            entry["实际使用仪器"] = (
                entry["复核使用仪器"] or entry.get("实际使用仪器")
            )
        entry["本次复查使用仪器"] = str(
            credential.get("设备序列号") or credential.get("仪器编号") or ""
        )
        entry["本次复查凭据"] = credential.get("id")

    def _review_conclusion(
        self, entry: dict[str, Any], credential: dict[str, Any]
    ) -> str:
        serial = str(credential.get("设备序列号") or credential.get("仪器编号") or "")
        certificate = str(credential.get("证书编号") or "")
        actual = f"实际使用设备 {serial}"
        if certificate:
            actual += f"，凭据 {certificate}"
        # 历史复核结论一经形成就保留，再次复查只写本次复查结论。
        if entry.get("是否已复核"):
            entry["本次复查结论"] = f"复查完成：{actual}"
        else:
            entry["复核结论"] = f"复核完成：{actual}"
            entry["是否已复核"] = True
        entry["pending"] = False
        entry.pop("待核岗位", None)
        entry.pop("待交材料", None)
        return f"测试记录已提交复核：{actual}"

    def _request_correction(
        self, entry: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """先把原委托转到设备更正复核，等接班人提交更正单。"""
        if entry.get("受理状态") != ACCEPTED:
            return None, "原委托未受理，不能转设备更正复核"
        entry["待核岗位"] = CORRECTION_POST
        entry["待交材料"] = CORRECTION_MATERIAL
        entry["复核结论"] = "已转设备更正复核，待交更正单后从原委托重试"
        return entry, (
            f"已转设备更正复核；负责岗位：{CORRECTION_POST}；待交材料：{CORRECTION_MATERIAL}"
        )

    # ------------ 动作后办理记录 ------------

    def _run_after_actions(
        self, entry: dict[str, Any], action: str, target: str, values: dict[str, Any]
    ) -> None:
        if action == "开始测试":
            self._record_acceptance(entry)

    def _record_acceptance(self, entry: dict[str, Any]) -> None:
        entry["受理状态"] = ACCEPTED
        entry["受理时间"] = str(entry.get("测试日期") or entry.get("受理时间") or "")
        entry["受理凭据"] = self._resolve_credential(entry)
        # 受理过的委托保留办理记录，后续停用不推翻。
        entry.pop("待核原因", None)
    def _resolve_credential(self, entry: dict[str, Any]) -> Any:
        """确定受理时出具的凭据，并把凭据绑定到本委托。

        指定了实际使用仪器时取该设备可核验的那一份；没有指定时，只有台账里
        恰好一份可核验凭据才落到它上面。已被别的委托绑定的凭据不可借用。
        """
        entrustment = str(entry.get("测试编号") or "")
        serial = str(entry.get("实际使用仪器") or "")
        candidates = [
            row for row in calibration.snapshot().rows
            if calibration.is_credential_active(row)
            and self._bindable(row, entrustment, serial)
        ]
        if serial:
            candidates = [
                row for row in candidates
                if str(row.get("仪器编号") or "") == serial
            ]
        elif len(candidates) != 1:
            return None
        if not candidates:
            return None
        credential = candidates[-1]
        self._bind_credential(credential, entrustment)
        if not serial:
            entry["实际使用仪器"] = str(credential.get("仪器编号") or "")
        return credential.get("id")

    @staticmethod
    def _bindable(row: dict[str, Any], entrustment: str, serial: str) -> bool:
        bound = str(row.get("绑定委托") or "")
        if bound and bound != entrustment:
            return False
        if serial and str(row.get("设备序列号") or "") not in ("", serial):
            return False
        return True

    @staticmethod
    def _bind_credential(credential: dict[str, Any], entrustment: str) -> None:
        if str(credential.get("绑定委托") or "") == entrustment:
            return
        with store.mutate("equipment_calib"):
            for row in store.rows("equipment_calib"):
                if row.get("id") == credential.get("id"):
                    row["绑定委托"] = entrustment
                    break
        calibration.invalidate()

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """标记异常时，联动将钻孔标记为异常。"""
        if action == "标记异常":
            bh_id = entry.get("测试钻孔", "")
            with store.mutate("borehole_record"):
                bh_rows = store.rows("borehole_record")
                for bh in bh_rows:
                    if bh.get("钻孔编号") == bh_id:
                        bh["abnormal"] = True
                        break

    def get_tests_for_bearing_capacity(self, borehole_id: str) -> list[dict[str, Any]]:
        """获取可用于承载力分析的测试数据。"""
        rows = store.rows(self.MODULE)
        return [
            r for r in rows
            if r.get("测试钻孔") == borehole_id and r.get("status") == "已记录"
        ]
