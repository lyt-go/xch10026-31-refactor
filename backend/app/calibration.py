"""仪器标定判定的唯一入口。

原位测试「记录数据」、室内试验「开始试验」、物探「处理数据」以及各模块的
登记校验原先各写了一份 ``status == "已标定" and not abnormal``。这里把判定、
空台账、全部不合格、按仪器编号核验以及「本次办理边界内只读一次」的读取方式
集中到一处，供上述调用方共用；各调用方可继续使用自己原有的失败文案。

两条不能改变的口径：

* 「已标定且无异常」仍然是 ``status == "已标定" and not abnormal``；
* 标定资料为空时放行，台账非空但没有一台有效设备时拒绝。

读取边界：
    ``snapshot()`` 在一次业务提交（``store.edit`` 事务）内复用同一份标定资料，
    事务结束后下一次动作会重新读取。这样同一动作里的多次判定看到的是同一个
    提交边界，而上一次动作读到的结果不会被下一次动作继续当成新校验。
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Iterable

from app.store import store

CALIBRATED = "已标定"
FAILED = "不合格"
CREDENTIAL_REVOKED = "已撤回"


def is_calibrated_and_clear(record: dict[str, Any] | None) -> bool:
    """「已标定且无异常」——保持与重构前完全相同的含义。"""
    return bool(
        record
        and record.get("status") == CALIBRATED
        and not record.get("abnormal")
    )


def is_credential_revoked(record: dict[str, Any] | None) -> bool:
    return bool(record and record.get("凭据状态") == CREDENTIAL_REVOKED)


def is_credential_active(record: dict[str, Any] | None) -> bool:
    """可再次核验的凭据：设备已标定、无异常、未被撤回，且凭据确属该设备。"""
    if not is_calibrated_and_clear(record):
        return False
    if is_credential_revoked(record):
        return False
    serial = str(record.get("设备序列号") or "")
    # 凭据上写明的设备序列号须与台账中的仪器一致，错绑凭据不算有效。
    return not serial or serial == _serial_of(record)


def _serial_of(record: dict[str, Any]) -> str:
    return str(record.get("仪器编号") or "")


class CalibrationSnapshot:
    """某个提交边界内的标定资料只读视图。"""

    __slots__ = ("rows",)

    def __init__(self, rows: Iterable[dict[str, Any]]):
        self.rows = tuple(rows)

    @property
    def empty(self) -> bool:
        return not self.rows

    @property
    def valid_rows(self) -> list[dict[str, Any]]:
        return [row for row in self.rows if is_calibrated_and_clear(row)]

    def has_valid(self) -> bool:
        return any(is_calibrated_and_clear(row) for row in self.rows)

    def find(self, serial: str | None) -> dict[str, Any] | None:
        """按仪器编号（或凭据上的设备序列号）查找最新一条标定记录。"""
        if not serial:
            return None
        key = str(serial)
        for row in reversed(self.rows):
            if _serial_of(row) == key or str(row.get("设备序列号") or "") == key:
                return row
        return None

    def first_blocking(self) -> dict[str, Any] | None:
        """登记入口沿用的判定：遇到异常或不合格设备即拒绝。"""
        for row in self.rows:
            if row.get("abnormal") or row.get("status") == FAILED:
                return row
        return None

    def allows(self, serial: str | None = None) -> bool:
        """统一的动作前判定。

        * 台账为空：放行（沿用原口径）；
        * 指定了实际使用仪器：该仪器必须已标定且无异常；
        * 未指定仪器：台账中至少一台已标定且无异常。
        """
        if self.empty:
            return True
        if serial:
            return is_calibrated_and_clear(self.find(serial))
        return self.has_valid()


# 缓存按「提交边界 token」归属：同一次业务办理内多次判定共用一份标定资料，
# 边界结束后 token 换新，下一次动作必定重新读取，不会把旧结果当成新校验。
_SNAPSHOT: ContextVar[tuple[Any, CalibrationSnapshot] | None] = ContextVar(
    "calibration_snapshot", default=None
)


def snapshot() -> CalibrationSnapshot:
    """读取当前提交边界内的标定资料。"""
    token = store.transaction_token()
    if token is None:
        # 不在提交边界内时不做跨调用缓存，避免把一次读取当成下一次的新校验。
        return CalibrationSnapshot(store.rows("equipment_calib"))

    cached = _SNAPSHOT.get()
    if cached is not None and cached[0] is token:
        return cached[1]
    value = CalibrationSnapshot(store.rows("equipment_calib"))
    _SNAPSHOT.set((token, value))
    return value


def can_start_action(serial: str | None = None) -> bool:
    return snapshot().allows(serial)


def invalidate() -> None:
    """本轮提交内改写过标定资料后，丢弃旧快照，后续判定重新读取。"""
    _SNAPSHOT.set(None)


def first_registration_blocker() -> dict[str, Any] | None:
    return snapshot().first_blocking()


def usable_bound_credential(
    credential_id: Any, entrustment_no: str
) -> dict[str, Any] | None:
    """取回某委托在受理时绑定的凭据。

    返回三态，调用方据此给出「可用 / 已撤回 / 无凭据」：
    记录对象表示可用；``False`` 表示有记录但已撤回；``None`` 表示无记录。
    """
    if credential_id is None:
        return None
    for row in snapshot().rows:
        if row.get("id") == credential_id:
            bound = row.get("绑定委托")
            if bound and str(bound) != str(entrustment_no):
                return None
            if is_credential_revoked(row):
                return False
            return row
    return None


def find_replacement_credential(entrustment_no: str) -> dict[str, Any] | None:
    """为某委托查找依据既有证据重新核发的、当前有效的真实凭据。"""
    for row in snapshot().rows:
        if str(row.get("绑定委托") or "") != str(entrustment_no):
            continue
        if is_credential_active(row):
            return row
    return None
