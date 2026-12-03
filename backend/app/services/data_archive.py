"""数据归档领域服务：跨模块约束 — 归档前需质量审查通过，归档后数据集只读。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class DataArchiveService(BaseModuleService):
    MODULE = "data_archive"
    ENTITY = "归档档案"
    OPERATION_TERM = "确认归档"
    ACTION_HOLD = None
    LIST_FIELDS = ["归档对象", "归档类型", "数据量", "归档日期", "保管期限", "归档人", "归档状态", "备注说明"]
    REQUIRED_FIELDS = ["归档对象", "归档类型", "数据量"]
    STATUS_ORDER = ["待归档", "已归档", "已备份", "已借阅"]
    ACTION_RULES = {"确认归档": "已归档", "执行备份": "已备份", "借阅登记": "已借阅"}
    NEGATIVE_ACTIONS = []

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """确认归档前需质量审查已通过。"""
        if action == "确认归档":
            archive_target = entry.get("归档对象", "")
            qc_rows = store.rows("quality_check")
            passed = any(
                r.get("审查对象") == archive_target and r.get("status") == "已通过"
                for r in qc_rows
            )
            if not passed:
                return f"cross_constraint_archive_{archive_target}_quality_not_passed"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """已归档后，将关联的勘察项目状态标记为已结题。"""
        if action in ("确认归档", "执行备份"):
            archive_target = entry.get("归档对象", "")
            report_rows = store.rows("survey_report")
            report = next((r for r in report_rows if r.get("报告编号") == archive_target), None)
            if report:
                project_name = report.get("所属项目", "")
                with store.mutate("project_register"):
                    proj_rows = store.rows("project_register")
                    for proj in proj_rows:
                        if proj.get("项目名称") == project_name:
                            proj["status"] = "已结题"
                            proj["pending"] = False
                            break

    def get_archive_statistics(self) -> dict[str, Any]:
        """归档数据统计。"""
        rows = store.rows(self.MODULE)
        archived = sum(1 for r in rows if r.get("status") in ("已归档", "已备份"))
        return {
            "total_archives": len(rows),
            "archived": archived,
            "pending": len(rows) - archived,
            "archive_rate_pct": round(archived / len(rows) * 100, 1) if rows else 0,
        }