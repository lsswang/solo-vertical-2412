"""飞行教室（桌面模拟）值班与领台资格领域模型。

本包是 carbonchain 仓库报告的**消费方**：飞行教室用仓库里已签出的虚构
航程报告核学员的实航经历，但学员在本课只操作桌面模拟器——模拟器时长
绝不充当实航经历，领台范围只由「报告证据 + 课程档 + 在校资格 + 本堂
教师/复核人到席」共同决定。

所有日期均为 ISO 字符串（YYYY-MM-DD），时间槽用带时刻的字符串。
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field


# ---------------------------------------------------------------- 枚举
class LeadScope(str, enum.Enum):
    """值班表可以批准的领台范围。"""

    DEPUTY_SUPERVISED = "deputy-supervised"
    """本站副手领实训：须有合格带飞教师在同一平台同台监护。"""

    INDEPENDENT_CROSS = "independent-cross-countersign"
    """跨站经历换签后的独立领台：须复核人到席核换签。"""

    TEACHER_OWN = "teacher-own"
    """教师本人按校内指导资格领台（上堂课的原始身份即此类）。"""


class AppStatus(str, enum.Enum):
    COMPLETE = "complete"            # 申请材料交齐、入口已受理
    IN_REVIEW = "in-review"
    ELIGIBLE = "eligible"            # 审核通过，可在指定槽位按某范围开课
    BLOCKED = "blocked"              # 凭据不足/门控不过，不得开对应资格
    HELD = "held"                    # 资格保留中（等待复核槽位等）
    USED = "used"                    # 申请已被某堂实际开出的课承接
    CONVERTED = "converted"          # 核换签已完成，独立领台资格已签出
    WITHDRAWN = "withdrawn"


class ClassOrigin(str, enum.Enum):
    NEW_DUTY = "new-duty-roster"     # 新值班表经新入口实际开出的课
    SENT_ROSTER = "sent-attendance"  # 已发给学校的上堂课出席册（照原身份记）


class SlotStatus(str, enum.Enum):
    OPEN = "open"
    CONSUMED = "consumed"            # 该教师时段已被一堂课耗尽，不得再排
    RELEASED = "released"


# ---------------------------------------------------------------- 凭据
@dataclass(frozen=True, slots=True)
class Qualification:
    """登记在效的校内指导/领台资格。"""

    qual_id: str
    holder_id: str                   # 教师或学员 id
    kind: str                        # sim-instructor | station-deputy | independent-lead
    granted_at: str
    valid_from: str
    valid_to: str | None             # None = 长期
    status: str = "registered"       # registered | revoked
    note: str = ""

    def active_on(self, day: str) -> bool:
        if self.status != "registered":
            return False
        if self.valid_from > day:
            return False
        return self.valid_to is None or day < self.valid_to


@dataclass(frozen=True, slots=True)
class Authorization:
    """学员持有的本站授权（教案 / 设施，两种明确分开）。"""

    auth_id: str
    holder_id: str
    kind: str                        # lesson-plan | facility
    valid_from: str
    valid_to: str | None
    status: str = "registered"

    def active_on(self, day: str) -> bool:
        if self.status != "registered":
            return False
        if self.valid_from > day:
            return False
        return self.valid_to is None or day < self.valid_to


@dataclass(frozen=True, slots=True)
class ScopeSignOff:
    """学校对某学员跨站经历范围的签认（范围按报告族 + 里程闭区间）。"""

    signoff_id: str
    student_id: str
    family: str                      # 绑定 carbonchain 报告族，如 RPT-0002
    start_km: int
    end_km: int
    signed_at: str
    signer: str
    status: str = "signed"           # signed | withdrawn

    @property
    def length_km(self) -> int:
        return self.end_km - self.start_km

    def covers(self, net_km: int, covered_range: tuple[int, int]) -> bool:
        """报告证明的覆盖范围是否完整覆盖已签认范围（合报重叠只算一次后的净范围）。"""
        if self.status != "signed":
            return False
        s, e = covered_range
        return s <= self.start_km and e >= self.end_km and net_km >= self.length_km


@dataclass(frozen=True, slots=True)
class Endorsement:
    """早已签发给学校的带飞签注：永久引用某一**原版本**报告编号。

    报告族出新版本后，旧签注仍按 report_ref 回查原版本（不可变报告族）。
    """

    endorsement_id: str
    student_id: str
    issued_at: str
    report_ref: str                  # 如 RPT-0002-001（旧版本，永久可读）
    flight: str
    scope_label: str
    note: str = "已发给学校"


@dataclass(frozen=True, slots=True)
class Teacher:
    teacher_id: str
    name: str
    qual: Qualification
    reviewer_roles: tuple[str, ...] = ()   # 如 ("cross-station-countersign",)
    absent_from: str | None = None          # 缺席起点（含当天起不可到席）

    def present_on(self, day: str) -> bool:
        return self.absent_from is None or day < self.absent_from

    def can_review_cross(self, day: str) -> bool:
        return ("cross-station-countersign" in self.reviewer_roles
                and self.qual.active_on(day) and self.present_on(day))


# ---------------------------------------------------------------- 课程档
@dataclass(frozen=True, slots=True)
class CourseRequirement:
    """课程档中某领台范围的审核条件（数据驱动，便于逐项核对）。"""

    scope: LeadScope
    course_id: str
    required_qual_kind: str | None = None       # 候选人须持有的在校资格种类
    required_auth_kinds: tuple[str, ...] = ()  # 候选人须在效的本站授权
    require_scope_signoff: bool = False
    evidence_min_net_km: int = 0               # 所引报告须证明的最小净里程
    evidence_must_cover_signoff: bool = False  # 新版报告须覆盖跨站签认范围
    require_same_platform_teacher: bool = False  # 同台监护
    require_reviewer_countersign: bool = False  # 复核人到席换签
    grants_qual_kind: str | None = None        # 办完后签出的资格种类
    grant_valid_days: int | None = None        # 新资格有效期（天）


@dataclass(frozen=True, slots=True)
class CourseFile:
    course_id: str
    title: str
    venue_kind: str               # 固定 "desktop-simulator-only"
    requirements: dict[LeadScope, CourseRequirement] = field(default_factory=dict)


# ---------------------------------------------------------------- 槽位/记录
@dataclass(frozen=True, slots=True)
class TeacherSlot:
    """教师时段：该时段只有一名教师；一旦被一堂课耗尽即不得再排。"""

    slot_id: str
    start: str                     # ISO 时刻，如 2026-12-07T09:00
    end: str
    room: str
    teacher_id: str
    status: SlotStatus = SlotStatus.OPEN
    consumed_by: str | None = None


@dataclass(frozen=True, slots=True)
class CheckItem:
    code: str
    ok: bool
    detail: str

    def to_dict(self) -> dict:
        return {"code": self.code, "ok": self.ok, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class HoldSpec:
    """替候选人保留换签资格的期限（由现有凭据推导，不拍脑袋）。"""

    scope: LeadScope
    held_from: str
    held_until: str                # 保留截止日（含）
    governing_credential: str      # 决定该期限的凭据编号
    reason: str

    def to_dict(self) -> dict:
        return {
            "scope": self.scope.value, "held_from": self.held_from,
            "held_until": self.held_until,
            "governing_credential": self.governing_credential,
            "reason": self.reason,
        }


@dataclass
class Decision:
    """值班表对一份接班申请的逐项审核结论。"""

    app_id: str
    student_id: str
    course_id: str
    requested_scope: LeadScope
    on_day: str
    complete: bool
    checks: list[CheckItem] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    eligible: bool = False
    granted_scope: LeadScope | None = None
    path: str | None = None                 # same-platform-guardian | verification-countersign
    evidence: dict = field(default_factory=dict)
    hold: HoldSpec | None = None
    required_teacher_id: str | None = None
    summary: str = ""

    def to_dict(self) -> dict:
        return {
            "app_id": self.app_id,
            "student_id": self.student_id,
            "course_id": self.course_id,
            "requested_scope": self.requested_scope.value,
            "on_day": self.on_day,
            "complete": self.complete,
            "eligible": self.eligible,
            "granted_scope": self.granted_scope.value if self.granted_scope else None,
            "path": self.path,
            "blockers": list(self.blockers),
            "checks": [c.to_dict() for c in self.checks],
            "evidence": dict(self.evidence),
            "hold": self.hold.to_dict() if self.hold else None,
            "required_teacher_id": self.required_teacher_id,
            "summary": self.summary,
        }


@dataclass(frozen=True, slots=True)
class Application:
    """验收人经新入口递交的学员接班申请。"""

    app_id: str
    student_id: str
    course_id: str
    requested_scope: LeadScope
    target_slot_id: str | None
    endorsement_id: str
    submitted_by: str
    submitted_at: str
    documents: tuple[str, ...]
    status: AppStatus = AppStatus.COMPLETE
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "app_id": self.app_id,
            "student_id": self.student_id,
            "course_id": self.course_id,
            "requested_scope": self.requested_scope.value,
            "target_slot_id": self.target_slot_id,
            "endorsement_id": self.endorsement_id,
            "submitted_by": self.submitted_by,
            "submitted_at": self.submitted_at,
            "documents": list(self.documents),
            "status": self.status.value,
            "note": self.note,
        }


@dataclass(frozen=True, slots=True)
class CompletionRecord:
    """学员完成课程的可回查记录（开课办完后逐学员落盘）。"""

    record_id: str
    class_id: str
    student_id: str
    course_id: str
    completed_on: str
    actual_leader_id: str
    actual_leader_role: str
    lead_scope: str
    path: str
    evidence_refs: tuple[str, ...]
    qualification_after: str | None
    countersign_ref: str | None

    def to_dict(self) -> dict:
        return {
            "record_id": self.record_id,
            "class_id": self.class_id,
            "student_id": self.student_id,
            "course_id": self.course_id,
            "completed_on": self.completed_on,
            "actual_leader_id": self.actual_leader_id,
            "actual_leader_role": self.actual_leader_role,
            "lead_scope": self.lead_scope,
            "path": self.path,
            "evidence_refs": list(self.evidence_refs),
            "qualification_after": self.qualification_after,
            "countersign_ref": self.countersign_ref,
        }


@dataclass
class ClassSession:
    """一堂实际开出的模拟课及其领台/监护/换签事实。"""

    class_id: str
    course_id: str
    slot_id: str
    day: str
    room: str
    origin: ClassOrigin
    leader_id: str
    leader_role: str                       # deputy | independent | teacher
    lead_scope: LeadScope
    path: str
    teacher_id: str | None                 # 本堂带飞教师（同台监护）
    reviewer_id: str | None                # 核换签复核人（可与 teacher 同一人）
    countersign_ref: str | None
    app_ids: tuple[str, ...]
    student_ids: tuple[str, ...]
    opened_by: str
    opened_at: str
    evidence_refs: tuple[str, ...] = ()   # 开课时判定使用的报告版本（含旧签注原版本）
    status: str = "opened"                 # opened | completed
    completed_at: str | None = None
    completions: list[CompletionRecord] = field(default_factory=list)
    immutable: bool = False
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "class_id": self.class_id,
            "course_id": self.course_id,
            "slot_id": self.slot_id,
            "day": self.day,
            "room": self.room,
            "origin": self.origin.value,
            "leader_id": self.leader_id,
            "leader_role": self.leader_role,
            "lead_scope": self.lead_scope.value,
            "path": self.path,
            "teacher_id": self.teacher_id,
            "reviewer_id": self.reviewer_id,
            "countersign_ref": self.countersign_ref,
            "app_ids": list(self.app_ids),
            "student_ids": list(self.student_ids),
            "opened_by": self.opened_by,
            "opened_at": self.opened_at,
            "evidence_refs": list(self.evidence_refs),
            "status": self.status,
            "completed_at": self.completed_at,
            "completions": [c.to_dict() for c in self.completions],
            "immutable": self.immutable,
            "note": self.note,
        }
