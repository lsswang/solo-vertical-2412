"""飞行教室新入口：验收人递申请、实际开课、查开过的课、逐项核值班表。

用法示例::

    python -m flightschool.cli init --root var/demo
    python -m flightschool.cli apply --root var/demo \
        --student STU-001 --scope deputy-supervised \
        --slot SLOT-2026-12-07-AM --endorsement END-LX-001 \
        --by INSPECTOR-01 --at 2026-12-06T09:05:00
    python -m flightschool.cli audit --root var/demo --on-day 2026-12-06
    python -m flightschool.cli roster --root var/demo --on-day 2026-12-06
    python -m flightschool.cli issue-evidence --root var/demo \
        --flight VX-2412-CROSS --date 2026-12-06
    python -m flightschool.cli open --root var/demo \
        --class CLS-20261207-01 --slot SLOT-2026-12-07-AM \
        --leader STU-001 --mode guardian --app APP-20261206-001 \
        --students STU-001,STU-002 --by INSPECTOR-01 --at 2026-12-07T08:55:00
    python -m flightschool.cli complete --root var/demo \
        --class CLS-20261207-01 --on-day 2026-12-07
    python -m flightschool.cli classes --root var/demo
    python -m flightschool.cli trace --root var/demo --ref RPT-0002-001
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from carbonchain.authority import Deferral, Issuance

from .classes import ClassService
from .evidence import EvidenceService
from .model import LeadScope
from .roster import (
    PATH_COUNTERSIGN,
    PATH_GUARDIAN,
    RosterAdjudicator,
    RosterGateError,
)
from .scenario import (
    AUDIT_DAY,
    build_school_demo,
)
from .workspace import SchoolWorkspace, WorkspaceError

GATE_EXIT = 4


def _emit(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _ws(args: argparse.Namespace) -> SchoolWorkspace:
    return SchoolWorkspace(args.root)


# ---------------------------------------------------------------- 命令
def _cmd_init(args: argparse.Namespace) -> int:
    info = build_school_demo(args.root, reset=not args.keep)
    _emit({"outcome": "initialized", **info})
    return 0


def _cmd_apply(args: argparse.Namespace) -> int:
    ws = _ws(args)
    adj = RosterAdjudicator(ws)
    app = adj.submit_application(
        student_id=args.student, course_id=args.course,
        scope=LeadScope(args.scope), slot_id=args.slot,
        endorsement_id=args.endorsement, submitted_by=args.by,
        submitted_at=args.at, note=args.note or "")
    _emit({"outcome": "application-submitted", "application": app.to_dict()})
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    ws = _ws(args)
    decisions = RosterAdjudicator(ws).audit_all(on_day=args.on_day)
    _emit({"on_day": args.on_day,
           "decisions": [d.to_dict() for d in decisions]})
    blocked = [d for d in decisions if not d.eligible]
    return 0  # 审核结论本身不是入口错误；阻断原因在 JSON 里


def _cmd_roster(args: argparse.Namespace) -> int:
    ws = _ws(args)
    adj = RosterAdjudicator(ws)
    decisions = adj.audit_all(on_day=args.on_day)
    if args.json:
        slots = [s for s in ws.all_slots()
                 if not args.slot or s.slot_id == args.slot]
        _emit({"on_day": args.on_day,
               "slots": [asdict(s) for s in slots],
               "decisions": [d.to_dict() for d in decisions]})
        return 0
    _print_roster_table(ws, decisions, args.on_day, args.slot)
    return 0


def _cmd_issue_evidence(args: argparse.Namespace) -> int:
    ws = _ws(args)
    svc = EvidenceService(str(ws.warehouse_dir))
    outcome = svc.issue_report(flight=args.flight,
                                request_date=args.date, mode=args.mode)
    if isinstance(outcome, Deferral):
        _emit({"outcome": "deferred", "reason": outcome.reason,
               "request_id": outcome.request_id, "detail": outcome.detail})
        return 2
    assert isinstance(outcome, Issuance)
    _emit({"outcome": "issued", "report_id": outcome.report_id,
           "family": outcome.family, "version": outcome.version,
           "supersedes_report": outcome.supersedes_report,
           "net_km": outcome.net_km,
           "covered_range_km": list(outcome.covered_range),
           "request_id": outcome.request_id})
    return 0


def _cmd_open(args: argparse.Namespace) -> int:
    ws = _ws(args)
    svc = ClassService(ws)
    students = tuple(s.strip() for s in args.students.split(",") if s.strip())
    session = svc.open_class(
        class_id=args.class_id, slot_id=args.slot, leader_id=args.leader,
        mode=args.mode, app_id=args.app, opened_by=args.by,
        opened_at=args.at, student_ids=students,
        reviewer_present=args.reviewer_present, note=args.note or "")
    _emit({"outcome": "class-opened", "class": session.to_dict()})
    return 0


def _cmd_complete(args: argparse.Namespace) -> int:
    ws = _ws(args)
    records = ClassService(ws).complete_class(args.class_id, args.on_day)
    _emit({"outcome": "class-completed", "class_id": args.class_id,
           "records": [r.to_dict() for r in records]})
    return 0


def _cmd_classes(args: argparse.Namespace) -> int:
    ws = _ws(args)
    sessions = ws.list_classes()
    if args.origin:
        sessions = [c for c in sessions if c.origin.value == args.origin]
    _emit({"classes": [
        {"class_id": c.class_id, "day": c.day, "slot_id": c.slot_id,
         "origin": c.origin.value, "leader_id": c.leader_id,
         "leader_role": c.leader_role, "lead_scope": c.lead_scope.value,
         "path": c.path, "teacher_id": c.teacher_id,
         "reviewer_id": c.reviewer_id, "countersign_ref": c.countersign_ref,
         "status": c.status, "immutable": c.immutable,
         "student_ids": list(c.student_ids)}
        for c in sessions]})
    return 0


def _cmd_class(args: argparse.Namespace) -> int:
    ws = _ws(args)
    _emit(ws.get_class(args.id).to_dict())
    return 0


def _cmd_records(args: argparse.Namespace) -> int:
    ws = _ws(args)
    records = ws.list_completions(args.student)
    _emit({"records": [r.to_dict() for r in records]})
    return 0


def _cmd_trace(args: argparse.Namespace) -> int:
    ws = _ws(args)
    trace = EvidenceService(str(ws.warehouse_dir)).trace(
        args.ref, on_day=args.on_day)
    if not trace.exists:
        _emit({"error": f"编号 {args.ref} 不存在"})
        return 3
    _emit({"ref": trace.ref, "exists": True,
           "is_issued_report": trace.is_issued_report,
           "family": trace.family, "version": trace.version,
           "issue_date": trace.issue_date, "net_km": trace.net_km,
           "covered_range_km": list(trace.covered_range)
           if trace.covered_range else None,
           "deferral_reason": trace.deferral_reason,
           "view": trace.view})
    return 0


# ---------------------------------------------------------------- 值班表
def _print_roster_table(ws: SchoolWorkspace, decisions, on_day: str,
                        only_slot: str | None) -> None:
    master = ws.load_master()
    print(f"值班表审核日 {on_day}  工作区 {ws.root}")
    print("=" * 104)
    print(f"{'申请':<18}{'学员':<9}{'请求范围':<38}{'结论':<10}{'路径/阻断'}")
    print("-" * 104)
    for d in decisions:
        scope = d.requested_scope.value
        if d.eligible:
            verdict = "可领台"
            tail = d.path or ""
            if d.hold:
                tail += f"；资格保留至 {d.hold.held_until}"
        else:
            verdict = "不开资格"
            tail = "；".join(d.blockers)
        print(f"{d.app_id:<18}{d.student_id:<9}{scope:<38}{verdict:<10}{tail}")
    print("-" * 104)
    print("逐项核验：")
    for d in decisions:
        print(f"\n● {d.app_id} {d.student_id} → {d.requested_scope.value} "
              f"[{'通过' if d.eligible else '阻断'}]")
        for c in d.checks:
            mark = "✓" if c.ok else "✗"
            print(f"  {mark} {c.code:<38} {c.detail}")
        if d.evidence:
            e = d.evidence
            print("  证据链: "
                  f"签注引用={e['endorsement_ref']}({e['pinned_net_km']}km) "
                  f"族={e['family']} 最新={e['latest_ref']}"
                  f"({e['latest_net_km']}km) "
                  f"站算净={e['station_preview_net_km']}km "
                  f"重叠去重={e['overlap_km_counted_once']}km "
                  f"维修排除={e['maintenance_excluded_km']}km "
                  f"新证={e['new_cert_issued']} "
                  f"覆盖申请={e['proves_applied_scope']}")
    print("\n教师时段台账：")
    for s in ws.all_slots():
        if only_slot and s.slot_id != only_slot:
            continue
        teacher = master["teachers"].get(s.teacher_id, {})
        print(f"  {s.slot_id} {s.start}–{s.end} {s.room} "
              f"教师={s.teacher_id}({teacher.get('name','?')}) "
              f"状态={s.status.value}"
              + (f" 耗尽于={s.consumed_by}" if s.consumed_by else ""))
    # 排班建议
    adj = RosterAdjudicator(ws)
    target = only_slot or "SLOT-2026-12-07-AM"
    try:
        slot, slot_decisions, recommended = adj.plan_slot(target, on_day=on_day)
    except Exception:  # noqa: BLE001 - 表格命令不应因单槽问题崩
        recommended = None
    if recommended:
        rec = next(d for d in slot_decisions if d.app_id == recommended)
        print(f"\n排班建议：{target} 由 {rec.student_id} 按 {rec.path} 领台"
              f"（申请 {recommended}）；该时段教师 {slot.teacher_id} 唯一。")
    else:
        print(f"\n排班建议：{target} 无满足全部门控的领台候选人，"
              "不得开课，须改排有合格教师/复核人的时段。")
    print("=" * 104)


# ---------------------------------------------------------------- 解析
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="flightschool.cli",
        description="飞行教室值班审核与领台（carbonchain 报告消费方，新入口）")
    sub = p.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="从零造飞行教室工作区")
    init.add_argument("--root", required=True)
    init.add_argument("--keep", action="store_true",
                      help="已存在时不重建（默认清空重建）")
    init.set_defaults(func=_cmd_init)

    apply = sub.add_parser("apply", help="验收人递交接班申请")
    apply.add_argument("--root", required=True)
    apply.add_argument("--student", required=True)
    apply.add_argument("--course", default="CRS-SIM-2412")
    apply.add_argument("--scope", required=True,
                      choices=[s.value for s in LeadScope])
    apply.add_argument("--slot", required=True)
    apply.add_argument("--endorsement", required=True)
    apply.add_argument("--by", default="INSPECTOR-01")
    apply.add_argument("--at", default=f"{AUDIT_DAY}T09:00:00")
    apply.add_argument("--note", default="")
    apply.set_defaults(func=_cmd_apply)

    audit = sub.add_parser("audit", help="逐项审核全部申请并留痕")
    audit.add_argument("--root", required=True)
    audit.add_argument("--on-day", default=AUDIT_DAY)
    audit.set_defaults(func=_cmd_audit)

    roster = sub.add_parser("roster", help="输出值班表逐项核验")
    roster.add_argument("--root", required=True)
    roster.add_argument("--on-day", default=AUDIT_DAY)
    roster.add_argument("--slot", default=None)
    roster.add_argument("--json", action="store_true")
    roster.set_defaults(func=_cmd_roster)

    evid = sub.add_parser("issue-evidence", help="委托仓库出证方签新报告")
    evid.add_argument("--root", required=True)
    evid.add_argument("--flight", required=True)
    evid.add_argument("--date", required=True)
    evid.add_argument("--mode", default="trustee",
                      choices=["trustee", "witness"])
    evid.set_defaults(func=_cmd_issue_evidence)

    opn = sub.add_parser("open", help="实际开课（guardian/countersign）")
    opn.add_argument("--root", required=True)
    opn.add_argument("--class", dest="class_id", required=True)
    opn.add_argument("--slot", required=True)
    opn.add_argument("--leader", required=True)
    opn.add_argument("--mode", required=True,
                      choices=[PATH_GUARDIAN, PATH_COUNTERSIGN])
    opn.add_argument("--app", required=True)
    opn.add_argument("--students", required=True, help="在册学员逗号分隔")
    opn.add_argument("--by", default="INSPECTOR-01")
    opn.add_argument("--at", default=f"{AUDIT_DAY}T08:55:00")
    opn.add_argument("--reviewer-present", action="store_true",
                     help="核换签路径：确认复核人到席")
    opn.add_argument("--note", default="")
    opn.set_defaults(func=_cmd_open)

    complete = sub.add_parser("complete", help="结课并保存完成记录")
    complete.add_argument("--root", required=True)
    complete.add_argument("--class", dest="class_id", required=True)
    complete.add_argument("--on-day", default=None,
                          help="结课日，默认取课堂日")
    complete.set_defaults(func=_cmd_complete)

    classes = sub.add_parser("classes", help="查开过的课")
    classes.add_argument("--root", required=True)
    classes.add_argument("--origin", choices=["new-duty-roster",
                                               "sent-attendance"],
                         default=None)
    classes.set_defaults(func=_cmd_classes)

    cls = sub.add_parser("class", help="查一堂课的完整记录")
    cls.add_argument("--root", required=True)
    cls.add_argument("--id", required=True)
    cls.set_defaults(func=_cmd_class)

    records = sub.add_parser("records", help="查学员完成课程记录")
    records.add_argument("--root", required=True)
    records.add_argument("--student", default=None)
    records.set_defaults(func=_cmd_records)

    trace = sub.add_parser("trace", help="经新入口按原编号回查报告")
    trace.add_argument("--root", required=True)
    trace.add_argument("--ref", required=True)
    trace.add_argument("--on-day", default=None)
    trace.set_defaults(func=_cmd_trace)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "complete" and not args.on_day:
        args.on_day = SchoolWorkspace(args.root).get_class(
            args.class_id).day
    try:
        return args.func(args)
    except RosterGateError as exc:
        _emit({"error": exc.code, "detail": exc.detail})
        return GATE_EXIT
    except WorkspaceError as exc:
        _emit({"error": "workspace-error", "detail": str(exc)})
        return 3
    except KeyError as exc:
        _emit({"error": "not-found", "detail": str(exc)})
        return 3


if __name__ == "__main__":
    sys.exit(main())
