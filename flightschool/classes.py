"""实际开课与结课：把值班结论落成不可抵赖的课堂与完成记录。

开课（open）是新入口的核心动作，强制顺序：

1. 课堂号未存在；目标时段仍 OPEN——已耗尽时段直接 `slot-exhausted`，
   杜绝把同一教师时段再次安排。
2. 申请存在且属于领台候选人；重新逐项审核（不信调用方口头结论）。
3. 开课方式必须与审核路径一致：
   - guardian：候选人持在效副手资格，槽位教师资格在效且当天到席；
   - countersign：验收人确认复核人到席（reviewer_present），槽位教师
     必须具跨站复核资格；随即落 countersign 记录并签出 independent-lead
     资格（有效期按课程档 grant_valid_days，从上课日起算）。
4. 时段台账置 CONSUMED 并记 consumed_by；课堂记录落盘。

结课（complete）为每名在册学员写 CompletionRecord（含实际领台人、路径、
证据编号、换签号与课后资格），课堂内嵌同份记录并置 completed。
已经由出席册导入的历史课 immutable，本服务不提供修改入口。
"""

from __future__ import annotations

from dataclasses import replace

from .model import (
    AppStatus,
    ClassOrigin,
    ClassSession,
    CompletionRecord,
    LeadScope,
    Qualification,
    SlotStatus,
)
from .roster import PATH_COUNTERSIGN, PATH_GUARDIAN, RosterAdjudicator, RosterGateError, add_days
from .workspace import SchoolWorkspace


class ClassService:
    def __init__(self, ws: SchoolWorkspace):
        self.ws = ws
        self.adjudicator = RosterAdjudicator(ws)

    # ------------------------------------------------------------ 开课
    def open_class(self, *, class_id: str, slot_id: str, leader_id: str,
                   mode: str, app_id: str, opened_by: str, opened_at: str,
                   student_ids: tuple[str, ...] | list[str],
                   reviewer_present: bool = False,
                   note: str = "") -> ClassSession:
        if self.ws.class_exists(class_id):
            raise RosterGateError("class-exists", f"课堂编号已存在：{class_id}")
        if mode not in (PATH_GUARDIAN, PATH_COUNTERSIGN):
            raise RosterGateError("unknown-mode",
                                   f"开课方式必须是 {PATH_GUARDIAN} 或 "
                                   f"{PATH_COUNTERSIGN}，收到 {mode}")

        slot = self.ws.slot(slot_id)
        if slot.status != SlotStatus.OPEN:
            raise RosterGateError(
                "slot-exhausted",
                f"时段 {slot_id} 已被 {slot.consumed_by} 耗尽"
                f"（{slot.status.value}），不得再次安排")

        app = self.ws.get_application(app_id)
        if app.student_id != leader_id:
            raise RosterGateError(
                "leader-app-mismatch",
                f"申请 {app_id} 属于 {app.student_id}，与领台人 {leader_id} 不符")

        class_day = slot.start[:10]
        decision = self.adjudicator.review(app, on_day=opened_at[:10], slot=slot)
        self.ws.append_review(app_id, decision)
        if not decision.eligible:
            raise RosterGateError(
                "not-eligible",
                f"申请 {app_id} 审核未过：{';'.join(decision.blockers)}")
        if decision.path != mode:
            raise RosterGateError(
                "mode-path-mismatch",
                f"审核路径为 {decision.path}，不能按 {mode} 开课")

        course = self.ws.course(app.course_id)
        req = course.requirements[app.requested_scope]
        teacher = self.ws.teacher(slot.teacher_id)
        students = tuple(student_ids)
        if not students:
            raise RosterGateError("empty-roster", "课堂在册学员不能为空")

        countersign_ref: str | None = None
        reviewer_id: str | None = None
        leader_role: str
        granted_qual_id: str | None = None

        if mode == PATH_GUARDIAN:
            # 同台监护路径：候选人的在效副手资格必须在上课日仍有效
            held = [q for q in self.ws.student(leader_id).get("qualifications", [])
                    if q.get("kind") == req.required_qual_kind
                    and _qual_active_on(q, class_day)]
            if not held:
                raise RosterGateError(
                    "leader-qualification-invalid",
                    f"{leader_id} 的 {req.required_qual_kind} 资格在 {class_day} "
                    "不在效，不能以副手身份领台")
            if not (teacher.qual.active_on(class_day)
                    and teacher.present_on(class_day)):
                raise RosterGateError(
                    "supervising-teacher-unavailable",
                    f"同台监护教师 {teacher.teacher_id} 在 {class_day} "
                    "资格不在效或缺席")
            leader_role = "deputy-under-same-platform-supervision"
            self.ws.set_app_status(app_id, AppStatus.USED.value)

        else:  # PATH_COUNTERSIGN
            if not reviewer_present:
                raise RosterGateError(
                    "reviewer-not-present",
                    "核换签要求复核人到席：开课记录须确认 reviewer_present=True")
            if not teacher.can_review_cross(class_day):
                raise RosterGateError(
                    "reviewer-unavailable",
                    f"槽位教师 {teacher.teacher_id} 不是在效的跨站复核人")
            # 保留期校验：若申请处于 HELD（先前已落保留），上课日须在保留期内
            hold = self.ws.get_hold(app_id)
            if hold is not None and class_day > hold["held_until"]:
                raise RosterGateError(
                    "qualification-hold-expired",
                    f"资格保留已于 {hold['held_until']} 截止，"
                    f"{class_day} 的换签须重新申请与审核")
            countersign_ref = f"CS-{class_id}"
            reviewer_id = teacher.teacher_id
            qual_id = f"Q-INDEP-{leader_id}"
            validity_days = req.grant_valid_days or 365
            self.ws.add_qualification(leader_id, Qualification(
                qual_id=qual_id, holder_id=leader_id,
                kind=req.grants_qual_kind or "independent-lead",
                granted_at=class_day, valid_from=class_day,
                valid_to=add_days(class_day, validity_days),
                status="registered",
                note=f"经 {reviewer_id} 到席核换签（{countersign_ref}）；"
                     f"课堂 {class_id}；依据报告族 "
                     f"{decision.evidence.get('family')} 最新版本 "
                     f"{decision.evidence.get('latest_ref')}"))
            granted_qual_id = qual_id
            leader_role = "independent-after-countersign"
            self.ws.set_app_status(app_id, AppStatus.CONVERTED.value)

        # 消耗教师时段台账（防再次安排的关键落账）
        consumed_slot = replace(slot, status=SlotStatus.CONSUMED,
                               consumed_by=class_id)
        self.ws.update_slot(consumed_slot)

        # 证据编号：旧签注引用的原版本 + 本次判用的最新已签版本（都可回查）
        evidence_refs: list[str] = []
        pinned_ref = decision.evidence.get("endorsement_ref")
        used_ref = decision.evidence.get("used_ref")
        for ref in (pinned_ref, used_ref):
            if ref and ref not in evidence_refs:
                evidence_refs.append(ref)
        if countersign_ref:
            evidence_refs.append(countersign_ref)

        session = ClassSession(
            class_id=class_id, course_id=app.course_id, slot_id=slot_id,
            day=class_day, room=slot.room, origin=ClassOrigin.NEW_DUTY,
            leader_id=leader_id, leader_role=leader_role,
            lead_scope=app.requested_scope, path=mode,
            teacher_id=teacher.teacher_id, reviewer_id=reviewer_id,
            countersign_ref=countersign_ref, app_ids=(app_id,),
            student_ids=students, opened_by=opened_by, opened_at=opened_at,
            evidence_refs=tuple(evidence_refs),
            status="opened", note=note or (
                "同台监护开课" if mode == PATH_GUARDIAN
                else "复核人到席核换签后独立领台"))
        self.ws.save_class(session)
        return session

    # ------------------------------------------------------------ 结课/留痕
    def complete_class(self, class_id: str, completed_on: str) -> list[CompletionRecord]:
        session = self.ws.get_class(class_id)
        if session.status == "completed":
            raise RosterGateError("class-already-completed",
                                   f"{class_id} 已结课，记录不可重复写")
        # 证据编号沿用开课落账的版本链（旧签注原版本 + 判用新版本 + 换签号）
        evidence_refs: list[str] = list(session.evidence_refs)
        for app_id in session.app_ids:
            app = self.ws.get_application(app_id)
            end = self.ws.endorsement(app.endorsement_id)
            if end.report_ref not in evidence_refs:
                evidence_refs.append(end.report_ref)
        if session.countersign_ref and session.countersign_ref not in evidence_refs:
            evidence_refs.append(session.countersign_ref)
        if not evidence_refs:
            evidence_refs.append(session.slot_id)

        role_label = {
            "deputy-under-same-platform-supervision": "副手领台（带飞教师同台监护）",
            "independent-after-countersign": "独立领台（跨站核换签）",
            "teacher": "带飞教师（独立领台）",
        }.get(session.leader_role, session.leader_role)

        records: list[CompletionRecord] = []
        for i, sid in enumerate(session.student_ids, start=1):
            qual_after = None
            if sid == session.leader_id:
                if session.path == PATH_COUNTERSIGN:
                    qual_after = f"Q-INDEP-{sid}"
                elif session.path == PATH_GUARDIAN:
                    dep = [q for q in self.ws.student(sid).get(
                        "qualifications", []) if q.get("kind") == "station-deputy"]
                    qual_after = dep[-1]["qual_id"] if dep else None
            rec = CompletionRecord(
                record_id=f"CMP-{class_id}-{sid}",
                class_id=class_id, student_id=sid,
                course_id=session.course_id, completed_on=completed_on,
                actual_leader_id=session.leader_id,
                actual_leader_role=role_label,
                lead_scope=session.lead_scope.value, path=session.path,
                evidence_refs=tuple(evidence_refs),
                qualification_after=qual_after,
                countersign_ref=session.countersign_ref)
            self.ws.save_completion(rec)
            records.append(rec)

        session.status = "completed"
        session.completed_at = f"{completed_on}T10:00:00"
        session.completions = records
        self.ws.save_class(session)
        return records


def _qual_active_on(raw: dict, day: str) -> bool:
    if raw.get("status", "registered") != "registered":
        return False
    if raw["valid_from"] > day:
        return False
    return raw.get("valid_to") is None or day < raw["valid_to"]
