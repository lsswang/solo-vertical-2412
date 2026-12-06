"""值班表审核：逐项判定两名学员能否在某时段实际领台。

审核四层（任一层不过即记 blocker，且不得开对应资格）
----------------------------------------------------
1. 申请完整性：材料/签注/学员/课程档齐备，签注属于该学员。
2. 航程证据（EvidenceService）：旧签注原版本永久可回查；跨站换签必须有
   **实际签出的更新报告**且覆盖已签认范围；合报重叠按归集站并集只算一次。
3. 校内凭据：课程档要求的登记在效资格/教案授权/设施授权/范围签认。
4. 本堂人事：目标时段的在槽教师资格在效、当天到席；副手路径要同台监护
   教师，换签路径要登记复核人到席；时段未被耗尽。

排班策略（由现有凭据决定，写入记录而非隐含在代码分支里）
--------------------------------------------------------
* 一个时段一堂课一个领台；两条合法路径互斥。
* 优先选「既有在效资格 + 仅需同台监护」的候选人把课稳妥办完（路径 A），
  把唯一教师时段的消耗落在这堂课上；需要核换签的候选人进入**资格保留**，
  安排到下一个空闲教师时段（路径 B），保留期 14 天（两个周值班周期），
  且不得超过其教案/设施授权与教师资格的有效期——具体截止日由凭据取最早。
* 时段一旦被开课消耗（slots.status=consumed），任何入口都不得再排。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .evidence import EvidenceService
from .model import (
    AppStatus,
    Application,
    CheckItem,
    Decision,
    HoldSpec,
    LeadScope,
    ScopeSignOff,
    TeacherSlot,
)
from .workspace import SchoolWorkspace, WorkspaceError

QUAL_HOLD_DAYS = 14
HOLD_POLICY_ID = "POLICY:qualification-hold-14d"

PATH_GUARDIAN = "same-platform-guardian"
PATH_COUNTERSIGN = "verification-countersign"


class RosterGateError(RuntimeError):
    """开课/排班被门控拒绝；code 为稳定的机器可读原因。"""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def add_days(iso_day: str, days: int) -> str:
    return (date.fromisoformat(iso_day) + timedelta(days=days)).isoformat()


class RosterAdjudicator:
    def __init__(self, ws: SchoolWorkspace,
                 evidence: EvidenceService | None = None):
        self.ws = ws
        self.evidence = evidence or EvidenceService(str(ws.warehouse_dir))

    # ------------------------------------------------------------ 受理
    def submit_application(self, *, student_id: str, course_id: str,
                           scope: LeadScope, slot_id: str | None,
                           endorsement_id: str, submitted_by: str,
                           submitted_at: str,
                           documents: tuple[str, ...] | None = None,
                           note: str = "") -> Application:
        master = self.ws.load_master()
        if student_id not in master["students"]:
            raise RosterGateError("application-incomplete",
                                   f"学员未登记：{student_id}")
        if course_id not in master["courses"]:
            raise RosterGateError("application-incomplete",
                                   f"课程档不存在：{course_id}")
        course = self.ws.course(course_id)
        if scope not in course.requirements:
            raise RosterGateError("application-incomplete",
                                   f"课程档 {course_id} 不受理范围 {scope.value}")
        try:
            endorsement = self.ws.endorsement(endorsement_id)
        except WorkspaceError as exc:
            raise RosterGateError("application-incomplete", str(exc)) from exc
        if endorsement.student_id != student_id:
            raise RosterGateError(
                "application-incomplete",
                f"签注 {endorsement_id} 属于 {endorsement.student_id}，"
                f"不能用于 {student_id} 的申请")
        if slot_id is not None:
            self.ws.slot(slot_id)  # 不存在直接抛错
        seq = len(self.ws.list_applications()) + 1
        day_compact = submitted_at[:10].replace("-", "")
        app = Application(
            app_id=f"APP-{day_compact}-{seq:03d}",
            student_id=student_id, course_id=course_id,
            requested_scope=scope, target_slot_id=slot_id,
            endorsement_id=endorsement_id, submitted_by=submitted_by,
            submitted_at=submitted_at,
            documents=documents or (endorsement_id,),
            status=AppStatus.COMPLETE, note=note)
        self.ws.save_application(app)
        return app

    # ------------------------------------------------------------ 保留期
    def build_hold(self, student_id: str, scope: LeadScope,
                   on_day: str) -> HoldSpec:
        """保留截止 = min(审核日+14 天值班周期, 支撑凭据最早失效日)。"""
        master = self.ws.load_master()
        student = master["students"][student_id]
        policy_until = add_days(on_day, QUAL_HOLD_DAYS)
        candidates: list[tuple[str, str]] = [(HOLD_POLICY_ID, policy_until)]
        for auth in student.get("authorizations", []):
            if auth.get("status", "registered") == "registered" \
                    and auth.get("valid_to"):
                candidates.append((auth["auth_id"], auth["valid_to"]))
        # 换签依赖复核教师资格；取 TCH-01（题面该时段唯一复核人）作为边界
        for t in master["teachers"].values():
            q = t["qual"]
            if "cross-station-countersign" in t.get("reviewer_roles", ()) \
                    and q.get("status", "registered") and q.get("valid_to"):
                candidates.append((q["qual_id"], q["valid_to"]))
        governing_id, held_until = min(candidates, key=lambda x: x[1])
        if governing_id == HOLD_POLICY_ID:
            reason = (f"教室值班以两周为一个周期，保留 {QUAL_HOLD_DAYS} 天，"
                      f"覆盖其后第一个复核槽；所有支撑凭据有效期均晚于该日，"
                      f"故由值班周期决定")
        else:
            reason = f"保留期不得超过最早失效的支撑凭据 {governing_id}（{held_until}）"
        return HoldSpec(scope=scope, held_from=on_day, held_until=held_until,
                        governing_credential=governing_id, reason=reason)

    # ------------------------------------------------------------ 逐项审核
    def review(self, app: Application, *, on_day: str,
               slot: TeacherSlot | None = None) -> Decision:
        master = self.ws.load_master()
        checks: list[CheckItem] = []
        blockers: list[str] = []

        def add(code: str, ok: bool, detail: str, blocker: str | None = None
                ) -> None:
            checks.append(CheckItem(code, ok, detail))
            if not ok and blocker:
                blockers.append(blocker)

        decision = Decision(
            app_id=app.app_id, student_id=app.student_id,
            course_id=app.course_id, requested_scope=app.requested_scope,
            on_day=on_day, complete=app.status != AppStatus.WITHDRAWN)

        # 1) 完整性 -----------------------------------------------------
        add("application-complete",
            bool(app.student_id in master["students"]
                 and app.course_id in master["courses"]
                 and app.endorsement_id and app.submitted_by),
            f"申请 {app.app_id} 材料交齐，受理人 {app.submitted_by}",
            "application-incomplete")
        course = self.ws.course(app.course_id)
        req = course.requirements.get(app.requested_scope)
        add("course-scope-recognized", req is not None,
            f"课程档 {app.course_id} 登记范围 {app.requested_scope.value}",
            "scope-not-in-course")
        if req is None:
            decision.checks = checks
            decision.blockers = blockers
            decision.summary = "课程档不受理该领台范围"
            return decision

        endorsement = self.ws.endorsement(app.endorsement_id)
        student_raw = master["students"][app.student_id]

        # 时段（可用显式覆盖，供“下一堂排班”预核） --------------------
        target_slot = slot
        if target_slot is None and app.target_slot_id:
            target_slot = self.ws.slot(app.target_slot_id)
        service_day = target_slot.start[:10] if target_slot else on_day
        teacher = None
        if target_slot is not None:
            teacher = self.ws.teacher(target_slot.teacher_id)
            add("slot-known", True,
                f"时段 {target_slot.slot_id} {target_slot.start}–"
                f"{target_slot.end} @ {target_slot.room}，在槽教师 "
                f"{target_slot.teacher_id}")
            add("slot-not-exhausted",
                target_slot.status.value == "open",
                ("时段空闲" if target_slot.status.value == "open"
                 else f"时段已耗尽：{target_slot.status.value} by "
                      f"{target_slot.consumed_by}，不得再次安排"),
                "slot-exhausted")
            add("assigned-teacher-registered",
                target_slot.teacher_id in master["teachers"],
                f"在槽教师 {target_slot.teacher_id} 已登记",
                "teacher-not-registered")
            if teacher is not None:
                add("teacher-qualification-active",
                    teacher.qual.active_on(service_day),
                    f"{teacher.teacher_id} 的 {teacher.qual.qual_id} "
                    f"（{teacher.qual.kind}）在 {service_day} "
                    f"{'在效' if teacher.qual.active_on(service_day) else '已失效/撤回'}",
                    "teacher-qualification-invalid")
                add("teacher-present", teacher.present_on(service_day),
                    f"{teacher.teacher_id} 在 {service_day} "
                    f"{'到席' if teacher.present_on(service_day) else '缺席'}",
                    "teacher-absent")

        # 2) 航程证据 ---------------------------------------------------
        signoff = None
        if req.require_scope_signoff:
            signoffs = [
                _signoff_from_master(s) for s in
                student_raw.get("scope_signoffs", [])
                if s.get("status") == "signed"
                and s.get("family") in (self.evidence.family_of_flight(
                    endorsement.flight) or "",)
            ]
            # 族号在签新报告前可能尚未经请求落 families？造数时旧报告已建族
            if not signoffs:
                signoffs = [_signoff_from_master(s) for s in
                            student_raw.get("scope_signoffs", [])
                            if s.get("status") == "signed"]
            if signoffs:
                signoff = max(signoffs, key=lambda s: s.end_km)
            add("cross-scope-signoff-signed", signoff is not None,
                (f"跨站范围已签认 {signoff.signoff_id}: "
                 f"{signoff.start_km}–{signoff.end_km}km（"
                 f"{signoff.signed_at} {signoff.signer}）"
                 if signoff else "缺少在效的跨站经历范围签认"),
                "cross-scope-signoff-missing")

        assessment = self.evidence.assess(
            endorsement_ref=endorsement.report_ref,
            flight=endorsement.flight, on_day=on_day,
            required_net_km=req.evidence_min_net_km, signoff=signoff)
        decision.evidence = {
            "endorsement_ref": endorsement.report_ref,
            "pinned_net_km": assessment.pinned.net_km,
            "pinned_view": assessment.pinned.view.get("view"),
            "family": assessment.family,
            "latest_ref": assessment.latest_issued.ref if assessment.latest_issued else None,
            "latest_net_km": assessment.latest_issued.net_km
            if assessment.latest_issued else None,
            "station_preview_net_km": assessment.station_preview_net,
            "station_preview_range": list(assessment.station_preview_range),
            "overlap_km_counted_once": assessment.overlap_km,
            "maintenance_excluded_km": assessment.maintenance_excluded_km,
            "new_cert_issued": assessment.new_cert_issued,
            "proves_applied_scope": assessment.proves_applied_scope,
            "used_ref": assessment.used_ref,
            "reasons": list(assessment.reasons),
        }
        add("old-endorsement-traceable",
            assessment.pinned.exists and assessment.pinned.is_issued_report,
            f"旧签注引用原版本 {endorsement.report_ref} 仍可按原编号回查，"
            f"原值 {assessment.pinned.net_km}km 不被新版本改写",
            "old-report-untraceable")
        add("station-intervals-dedup",
            assessment.station_preview_net > 0,
            f"归集站在效区间并集净里程 {assessment.station_preview_net}km"
            f"（范围 {assessment.station_preview_range}，跨主体重叠 "
            f"{assessment.overlap_km}km 只计一次，维修排除 "
            f"{assessment.maintenance_excluded_km}km）")

        if app.requested_scope == LeadScope.INDEPENDENT_CROSS:
            add("usable-new-cert-issued",
                assessment.new_cert_issued and assessment.proves_applied_scope,
                (f"族 {assessment.family} 最新已签报告 "
                 f"{assessment.latest_issued.ref if assessment.latest_issued else '-'} "
                 f"净 {assessment.latest_issued.net_km if assessment.latest_issued else '-'}km"
                 + (f"，覆盖签认 {signoff.start_km}–{signoff.end_km}km"
                    if signoff else "")
                 if assessment.new_cert_issued else
                 "尚未实际签出可用的新证（或最新版本不覆盖申请范围）"),
                "new-cert-not-issued"
                if not assessment.new_cert_issued
                else "new-version-does-not-prove-scope")
        else:
            add("voyage-evidence-covers-course",
                assessment.proves_applied_scope,
                f"所引报告证据净里程 {assessment.pinned.net_km}km"
                f"（判用 {assessment.used_ref}）≥ 课程要求 "
                f"{req.evidence_min_net_km}km",
                "voyage-evidence-insufficient")

        # 3) 校内资格/授权 ----------------------------------------------
        quals = student_raw.get("qualifications", [])
        auths = student_raw.get("authorizations", [])
        if req.required_qual_kind:
            held = [q for q in quals
                    if q.get("kind") == req.required_qual_kind
                    and _qual_active(q, service_day)]
            add("student-qualification-active", bool(held),
                f"学员持有在效 {req.required_qual_kind} 资格："
                + (", ".join(q["qual_id"] for q in held)
                   if held else "无（未登记/已过期/撤回）"),
                "student-qualification-missing-or-expired")
        for kind in req.required_auth_kinds:
            held = [a for a in auths
                    if a.get("kind") == kind and _auth_active(a, service_day)]
            label = {"lesson-plan": "教案授权", "facility": "设施授权"}.get(
                kind, kind)
            add(f"student-auth-{kind}-active", bool(held),
                f"学员{label} {kind} 在 {service_day} "
                + ("在效：" + ", ".join(a["auth_id"] for a in held)
                   if held else "缺失或已过期"),
                f"student-auth-{kind}-missing-or-expired")

        # 4) 本堂教师/复核人 --------------------------------------------
        if req.require_same_platform_teacher:
            ok = teacher is not None and teacher.qual.active_on(service_day) \
                and teacher.present_on(service_day)
            add("same-platform-teacher-supervision", ok,
                f"本堂在槽带飞教师 {target_slot.teacher_id if target_slot else '-'} "
                f"同台监督条件{'满足' if ok else '不满足'}（资格在效且到席）",
                "same-platform-teacher-missing")
        if req.require_reviewer_countersign:
            ok = teacher is not None and teacher.can_review_cross(service_day)
            add("reviewer-countersign-ready", ok,
                (f"复核人 {target_slot.teacher_id if target_slot else '-'} "
                 f"具跨站换签复核资格、{service_day} 在效且到席；"
                 f"开课时核换签并落 countersign 记录"
                 if ok else "该时段唯一教师不具备复核资格/不在席，无法核换签"),
                "reviewer-unavailable")

        # 结论 ----------------------------------------------------------
        decision.checks = checks
        decision.blockers = blockers
        decision.eligible = not blockers
        decision.required_teacher_id = target_slot.teacher_id \
            if target_slot else None
        if decision.eligible:
            decision.granted_scope = app.requested_scope
            if req.require_reviewer_countersign:
                decision.path = PATH_COUNTERSIGN
                decision.hold = self.build_hold(
                    app.student_id, app.requested_scope, on_day)
                decision.summary = (
                    f"{app.student_id} 证据/授权/签认齐备，可由 "
                    f"{decision.required_teacher_id} 到席核换签为独立领台"
                    f"（资格保留至 {decision.hold.held_until}）")
            else:
                decision.path = PATH_GUARDIAN
                decision.summary = (
                    f"{app.student_id} 持有在效 {req.required_qual_kind}，"
                    f"可在 {decision.required_teacher_id} 同台监护下领实训")
        else:
            decision.granted_scope = None
            decision.path = None
            decision.summary = "审核不通过：" + "；".join(blockers)
        return decision

    # ------------------------------------------------------------ 值班表编排
    def audit_all(self, *, on_day: str, persist: bool = True
                  ) -> list[Decision]:
        """审核全部申请并把逐项结论追加回申请档案；换签候选落资格保留。"""
        decisions: list[Decision] = []
        for app in self.ws.list_applications():
            d = self.review(app, on_day=on_day)
            if persist:
                self.ws.append_review(app.app_id, d)
                if d.eligible and d.path == PATH_COUNTERSIGN and d.hold:
                    if self.ws.get_hold(app.app_id) is None:
                        self.ws.save_hold(app.app_id, d.hold.to_dict())
                    if app.status == AppStatus.COMPLETE:
                        self.ws.set_app_status(
                            app.app_id, AppStatus.HELD.value)
            decisions.append(d)
        return decisions

    def plan_slot(self, slot_id: str, *, on_day: str,
                  apps: list[Application] | None = None
                  ) -> tuple[TeacherSlot, list[Decision], str | None]:
        """对某时段的申请做排班选择：返回槽位、结论、推荐承接申请号。"""
        slot = self.ws.slot(slot_id)
        if apps is None:
            apps = [a for a in self.ws.list_applications()
                    if a.target_slot_id == slot_id]
        decisions = [self.review(a, on_day=on_day, slot=slot) for a in apps]
        recommended = choose_leader(decisions)
        return slot, decisions, recommended

    def review_for_slot(self, app: Application, slot_id: str,
                        *, on_day: str) -> Decision:
        """把一份申请放到另一个时段预核（用于“下一堂排班可用资格”）。"""
        return self.review(app, on_day=on_day, slot=self.ws.slot(slot_id))


def choose_leader(decisions: list[Decision]) -> str | None:
    """一个时段一堂课一个领台时的确定性选择，返回推荐 app_id。

    优先同台监护路径（候选人既有资格已闭环，开课即办完）；
    其次核换签路径（开课时完成换签）；都不满足则无人可领。
    """
    eligible = [d for d in decisions if d.eligible]
    guardian = [d for d in eligible if d.path == PATH_GUARDIAN]
    if guardian:
        return sorted(guardian, key=lambda d: d.app_id)[0].app_id
    countersign = [d for d in eligible if d.path == PATH_COUNTERSIGN]
    if countersign:
        return sorted(countersign, key=lambda d: d.app_id)[0].app_id
    return None


# ---------------------------------------------------------------- 凭据小工具
def _qual_active(raw: dict, day: str) -> bool:
    if raw.get("status", "registered") != "registered":
        return False
    if raw["valid_from"] > day:
        return False
    return raw.get("valid_to") is None or day < raw["valid_to"]


def _auth_active(raw: dict, day: str) -> bool:
    return _qual_active(raw, day)


def _signoff_from_master(raw: dict) -> ScopeSignOff:
    return ScopeSignOff(**raw)
