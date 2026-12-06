#!/usr/bin/env python3
"""从值班表逐项核示例：飞行教室「带飞档案多出一段合规航程」验收脚本。

运行：
    python3 baseline_checks/duty_roster_check.py

它会：
  0. 先复看起点短测 baseline_checks/family.py 的报告回查（旧编号 80 / 新 100）；
  1. 经**新入口** `python -m flightschool.cli` 在 var/duty-demo 造数、
     递两名学员的接班申请、两次审值班表、签新报告、实际开两堂课、结课、查课；
  2. 对三张值班表结论逐项断言（含唯一教师时段耗尽防重排、历史课原身份）；
  3. 在三份独立临时工作区上分别做：改一次真实航程依据、单独改一次教师条件、
     单独改一次设施条件，核对门控翻转且互不污染主示例。

任何一项不符即打印 FAIL 并以 exit 1 结束。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from carbonchain.blocks import BlockStore  # noqa: E402
from carbonchain.model import Label  # noqa: E402

from flightschool import (  # noqa: E402
    ClassService,
    EvidenceService,
    LeadScope,
    RosterAdjudicator,
    RosterGateError,
    SchoolWorkspace,
    build_school_demo,
)
from flightschool.roster import PATH_COUNTERSIGN, PATH_GUARDIAN, choose_leader  # noqa: E402
from flightschool.scenario import (  # noqa: E402
    AUDIT_DAY,
    CLS_MAIN,
    CLS_NEXT,
    END_LX,
    END_ZY,
    FLIGHT_CROSS,
    SLOT_MAIN,
    SLOT_NEXT,
    STU_001,
    STU_002,
    TCH_01,
)

PASS_COUNT = 0
FAILURES: list[str] = []


def check(item: str, ok: bool, detail: str = "") -> None:
    global PASS_COUNT
    if ok:
        PASS_COUNT += 1
        print(f"  [PASS] {item}" + (f" — {detail}" if detail else ""))
    else:
        FAILURES.append(f"{item} {detail}")
        print(f"  [FAIL] {item} — {detail}")


def section(title: str) -> None:
    print("\n" + "=" * 100)
    print(title)
    print("=" * 100)


def cli(args: list[str], root: Path, *, expect_rc: int = 0,
        capture: bool = True) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "flightschool.cli", *args,
           "--root", str(root)]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env,
                          capture_output=capture, text=True)
    if proc.returncode != expect_rc:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        raise AssertionError(
            f"CLI {args[:2]} 期望 rc={expect_rc} 实际 rc={proc.returncode}")
    return proc


def cli_json(args: list[str], root: Path, *, expect_rc: int = 0) -> dict:
    proc = cli(args, root, expect_rc=expect_rc)
    return json.loads(proc.stdout)


# ---------------------------------------------------------------- 0. 起点短测
def step_baseline_short_test() -> None:
    section("0. 复看起点短测：报告版本族的原编号回查")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "baseline_checks" / "family.py")],
        cwd=str(ROOT), capture_output=True, text=True)
    check("起点短测 family.py 退出码 0", proc.returncode == 0,
          proc.stderr.strip()[-200:])
    check("旧编号仍为 80km、新编号为 100km",
          "旧编号仍为 80 公里，新编号为 100 公里" in proc.stdout,
          proc.stdout.strip())


# ---------------------------------------------------------------- 主示例
def step_main_example(demo_root: Path) -> None:
    section("1. 新入口造数（init）")
    info = cli_json(["init"], demo_root)
    check("工作区初始化且旧报告就位",
          info["rpt_home_old"] == "RPT-0001-001"
          and info["rpt_cross_old"] == "RPT-0002-001"
          and info["home_old_net"] == 100 and info["cross_old_net"] == 60,
          f"home={info['home_old_net']} cross_old={info['cross_old_net']}")
    ws = SchoolWorkspace(demo_root)
    BlockStore.load(str(ws.warehouse_dir)).verify()
    check("仓库区块哈希链可验、小块容量固定", True)

    section("2. 经新入口按原编号回查旧签注引用的原版本")
    h = cli_json(["trace", "--ref", "RPT-0001-001"], demo_root)
    check("END-LX 引用的 RPT-0001-001 原值 100km", h["net_km"] == 100,
          f"net={h['net_km']}")
    c = cli_json(["trace", "--ref", "RPT-0002-001"], demo_root)
    check("END-ZY 引用的 RPT-0002-001 原值 60km（未被新版改写）",
          c["net_km"] == 60 and c["covered_range_km"] == [0, 60],
          f"net={c['net_km']} range={c['covered_range_km']}")

    section("3. 验收人经新入口递两名学员的接班申请（均交齐）")
    a1 = cli_json(["apply", "--student", STU_001,
                   "--scope", LeadScope.DEPUTY_SUPERVISED.value,
                   "--slot", SLOT_MAIN, "--endorsement", END_LX,
                   "--by", "INSPECTOR-01", "--at", "2026-12-06T09:05:00"],
                  demo_root)
    a2 = cli_json(["apply", "--student", STU_002,
                   "--scope", LeadScope.INDEPENDENT_CROSS.value,
                   "--slot", SLOT_MAIN, "--endorsement", END_ZY,
                   "--by", "INSPECTOR-01", "--at", "2026-12-06T09:06:00"],
                  demo_root)
    app1_id = a1["application"]["app_id"]
    app2_id = a2["application"]["app_id"]
    check("第一名申请受理为 APP-20261206-001 且 complete",
          app1_id == "APP-20261206-001"
          and a1["application"]["status"] == "complete", app1_id)
    check("第二名申请受理为 APP-20261206-002 且 complete",
          app2_id == "APP-20261206-002"
          and a2["application"]["status"] == "complete", app2_id)

    section("4. 第一次值班表审核：新证尚未签出")
    roster = cli_json(["roster", "--on-day", AUDIT_DAY, "--json"], demo_root)
    d1 = next(d for d in roster["decisions"] if d["app_id"] == app1_id)
    d2 = next(d for d in roster["decisions"] if d["app_id"] == app2_id)
    check("第一名：全部门控通过，路径=同台监护",
          d1["eligible"] and d1["path"] == PATH_GUARDIAN
          and not d1["blockers"], str(d1["blockers"]))
    check("第一名证据：合报重叠 20km 只计一次，净 100，维修排除 5km",
          d1["evidence"]["station_preview_net_km"] == 100
          and d1["evidence"]["overlap_km_counted_once"] == 20
          and d1["evidence"]["maintenance_excluded_km"] == 5
          and d1["evidence"]["proves_applied_scope"],
          str(d1["evidence"]))
    check("第二名：归集站已算出 120，但新证未签 → 阻断 new-cert-not-issued",
          (not d2["eligible"])
          and "new-cert-not-issued" in d2["blockers"]
          and d2["evidence"]["station_preview_net_km"] == 120
          and d2["evidence"]["new_cert_issued"] is False
          and d2["evidence"]["proves_applied_scope"] is False,
          f"blockers={d2['blockers']} preview={d2['evidence']['station_preview_net_km']}")
    check("第二名的签认/教案/设施/复核人条件在首审均已满足",
          all(c["ok"] for c in d2["checks"]
              if c["code"] in ("cross-scope-signoff-signed",
                               "student-auth-lesson-plan-active",
                               "student-auth-facility-active",
                               "reviewer-countersign-ready")),
          "其余条件齐备，唯缺新证")
    print("\n--- 值班表（首审，人类可读） ---")
    cli(["roster", "--on-day", AUDIT_DAY], demo_root, capture=False)

    section("5. 经仓库出证方签出新版本（真实签出，非学校自造）")
    issued = cli_json(["issue-evidence", "--flight", FLIGHT_CROSS,
                       "--date", AUDIT_DAY], demo_root)
    check("RPT-0002-002 实际签出，净 120km，supersedes RPT-0002-001",
          issued["outcome"] == "issued"
          and issued["report_id"] == "RPT-0002-002"
          and issued["net_km"] == 120
          and issued["supersedes_report"] == "RPT-0002-001",
          json.dumps(issued, ensure_ascii=False))
    old2 = cli_json(["trace", "--ref", "RPT-0002-001"], demo_root)
    new2 = cli_json(["trace", "--ref", "RPT-0002-002"], demo_root)
    check("报告号变新后：旧签注引用的 RPT-0002-001 仍是 60km",
          old2["net_km"] == 60, f"old={old2['net_km']}")
    check("新版本 RPT-0002-002 证明完整跨站范围 120km",
          new2["net_km"] == 120 and new2["covered_range_km"] == [0, 120],
          f"new={new2['net_km']}")

    section("6. 第二次值班表审核：两名学员均具备领台条件 + 资格保留期限")
    roster2 = cli_json(["roster", "--on-day", AUDIT_DAY, "--json"], demo_root)
    d1b = next(d for d in roster2["decisions"] if d["app_id"] == app1_id)
    d2b = next(d for d in roster2["decisions"] if d["app_id"] == app2_id)
    check("第一名维持可领（同台监护）",
          d1b["eligible"] and d1b["path"] == PATH_GUARDIAN)
    check("第二名新证覆盖签认范围 → 可走核换签",
          d2b["eligible"] and d2b["path"] == PATH_COUNTERSIGN
          and d2b["evidence"]["used_ref"] == "RPT-0002-002",
          str(d2b["blockers"]))
    check("替第二名保留换签资格 14 天：2026-12-06 → 2026-12-20，"
          "覆盖 12-14 复核槽且不超授权有效期",
          d2b["hold"] is not None
          and d2b["hold"]["held_until"] == "2026-12-20"
          and d2b["hold"]["governing_credential"]
          == "POLICY:qualification-hold-14d",
          str(d2b["hold"]))
    adj = RosterAdjudicator(ws)
    slot, slot_decisions, recommended = adj.plan_slot(
        SLOT_MAIN, on_day=AUDIT_DAY)
    check("排班选择：12-07 唯一教师时段优先由第一名（既有副手资格+同台监护）办完",
          recommended == app1_id and slot.teacher_id == TCH_01,
          f"recommended={recommended}")
    print("\n--- 值班表（新证后，人类可读） ---")
    cli(["roster", "--on-day", AUDIT_DAY], demo_root, capture=False)

    section("7. 实际开出本堂 CLS-20261207-01：第一名领台、TCH-01 同台监护")
    opened = cli_json(["open", "--class", CLS_MAIN, "--slot", SLOT_MAIN,
                       "--leader", STU_001, "--mode", PATH_GUARDIAN,
                       "--app", app1_id, "--students", f"{STU_001},{STU_002}",
                       "--by", "INSPECTOR-01", "--at", "2026-12-07T08:55:00"],
                      demo_root)
    c = opened["class"]
    check("开课成功且实际领台人为 STU-001（副手）",
          c["class_id"] == CLS_MAIN and c["leader_id"] == STU_001
          and c["leader_role"].startswith("deputy")
          and c["path"] == PATH_GUARDIAN and c["teacher_id"] == TCH_01
          and c["reviewer_id"] is None,
          f"leader={c['leader_id']} teacher={c['teacher_id']}")
    check("课堂证据链同时保留旧签注原版本 RPT-0001-001",
          "RPT-0001-001" in c["evidence_refs"], str(c["evidence_refs"]))
    slot_after = ws.slot(SLOT_MAIN)
    check("教师时段台账置 consumed 并记 consumed_by=CLS-20261207-01",
          slot_after.status.value == "consumed"
          and slot_after.consumed_by == CLS_MAIN,
          f"{slot_after.status.value} {slot_after.consumed_by}")

    section("8. 防止耗尽的教师时段被再次安排")
    dup = cli(["open", "--class", "CLS-DUP-ATTEMPT", "--slot", SLOT_MAIN,
               "--leader", STU_002, "--mode", PATH_COUNTERSIGN,
               "--app", app2_id, "--students", STU_002,
               "--reviewer-present", "--at", "2026-12-07T09:05:00"],
              demo_root, expect_rc=4)
    err = json.loads(dup.stdout)
    check("同一耗尽时段第二次开课被拒（exit 4, slot-exhausted）",
          err["error"] == "slot-exhausted", json.dumps(err, ensure_ascii=False))
    check("被拒尝试未改变课堂/资格状态（无 CLS-DUP、S2 尚无独立资格）",
          not ws.class_exists("CLS-DUP-ATTEMPT")
          and not any(q["kind"] == "independent-lead"
                      for q in ws.student(STU_002)["qualifications"]))

    section("9. 结课并保存学员完成课程的可回查记录")
    done = cli_json(["complete", "--class", CLS_MAIN, "--on-day", "2026-12-07"],
                    demo_root)
    recs = {r["student_id"]: r for r in done["records"]}
    check("两名在册学员各有一条完成记录",
          set(recs) == {STU_001, STU_002}, str(list(recs)))
    check("完成记录载明本堂实际领台=STU-001 与同台监护路径",
          recs[STU_001]["actual_leader_id"] == STU_001
          and recs[STU_001]["path"] == PATH_GUARDIAN
          and recs[STU_001]["qualification_after"] == "Q-DEP-LX"
          and "RPT-0001-001" in recs[STU_001]["evidence_refs"],
          json.dumps(recs[STU_001], ensure_ascii=False))

    section("10. 查开过的课：上堂课照原身份记")
    classes = cli_json(["classes"], demo_root)
    ids = {c["class_id"]: c for c in classes["classes"]}
    check("可经新入口查到历史出席册课堂 CLS-20261129-01 与本堂",
          "CLS-20261129-01" in ids and CLS_MAIN in ids, str(sorted(ids)))
    prev = cli_json(["class", "--id", "CLS-20261129-01"], demo_root)
    check("已上完的一堂照原身份记：领台仍是 TCH-01 带飞教师、origin=sent-attendance、immutable",
          prev["leader_id"] == TCH_01 and prev["leader_role"] == "teacher"
          and prev["origin"] == "sent-attendance" and prev["immutable"] is True
          and len(prev["completions"]) == 2,
          f"leader={prev['leader_id']} immutable={prev['immutable']}")

    section("11. 下一堂（12-14 新时段）排班可使用哪种资格")
    app2_obj = ws.get_application(app2_id)
    app1_obj = ws.get_application(app1_id)
    next_d2 = adj.review_for_slot(app2_obj, SLOT_NEXT, on_day=AUDIT_DAY)
    next_d1 = adj.review_for_slot(app1_obj, SLOT_NEXT, on_day=AUDIT_DAY)
    check("下一堂排班预核：第二名可凭核换签使用新签 independent-lead",
          next_d2.eligible and next_d2.path == PATH_COUNTERSIGN
          and next_d2.hold.held_until > "2026-12-14",
          str(next_d2.blockers))
    check("下一堂排班预核：第一名的 station-deputy + 同台监护资格仍可用",
          next_d1.eligible and next_d1.path == PATH_GUARDIAN,
          str(next_d1.blockers))
    opened_next = cli_json(["open", "--class", CLS_NEXT, "--slot", SLOT_NEXT,
                            "--leader", STU_002, "--mode", PATH_COUNTERSIGN,
                            "--app", app2_id,
                            "--students", f"{STU_001},{STU_002}",
                            "--reviewer-present", "--by", "INSPECTOR-01",
                            "--at", "2026-12-14T08:55:00"], demo_root)
    cn = opened_next["class"]
    check("下一堂由第二名经 TCH-01 到席核换签独立领台，countersign 落号",
          cn["leader_id"] == STU_002 and cn["reviewer_id"] == TCH_01
          and cn["countersign_ref"] == f"CS-{CLS_NEXT}"
          and "RPT-0002-002" in cn["evidence_refs"],
          f"countersign={cn['countersign_ref']}")
    cli_json(["complete", "--class", CLS_NEXT, "--on-day", "2026-12-14"],
             demo_root)
    s2_quals = ws.student(STU_002)["qualifications"]
    indep = next((q for q in s2_quals if q["kind"] == "independent-lead"), None)
    check("核换签后签出 Q-INDEP-STU-002，有效期 2026-12-14→2027-12-14",
          indep is not None and indep["valid_from"] == "2026-12-14"
          and indep["valid_to"] == "2027-12-14"
          and indep["status"] == "registered",
          json.dumps(indep, ensure_ascii=False))
    records_s2 = cli_json(["records", "--student", STU_002], demo_root)
    check("学员完成记录可按学员回查，含本堂与下一堂及历史三档",
          len(records_s2["records"]) == 3
          and any(r["qualification_after"] == "Q-INDEP-STU-002"
                  and r["class_id"] == CLS_NEXT
                  for r in records_s2["records"]),
          f"count={len(records_s2['records'])}")
    final_classes = cli_json(["classes"], demo_root)
    check("查开过的课共 3 堂（历史 1 + 新值班 2），领台事实分别为 "
          "TCH-01 / STU-001 / STU-002",
          [c["class_id"] for c in final_classes["classes"]]
          == ["CLS-20261129-01", CLS_MAIN, CLS_NEXT]
          and [c["leader_id"] for c in final_classes["classes"]]
          == [TCH_01, STU_001, STU_002],
          str([(c["class_id"], c["leader_id"])
               for c in final_classes["classes"]]))


# ---------------------------------------------------------------- 变异实验
def _fresh_mutation_ws(tmp: Path) -> tuple[SchoolWorkspace, RosterAdjudicator,
                                           ClassService, EvidenceService, dict,
                                           object, object]:
    root = tmp / "mut"
    info = build_school_demo(root)
    ws = SchoolWorkspace(root)
    adj = RosterAdjudicator(ws)
    svc = ClassService(ws)
    ev = EvidenceService(str(ws.warehouse_dir))
    a1 = adj.submit_application(
        student_id=STU_001, course_id=info["course_id"],
        scope=LeadScope.DEPUTY_SUPERVISED, slot_id=SLOT_MAIN,
        endorsement_id=END_LX, submitted_by="INSPECTOR-01",
        submitted_at="2026-12-06T09:05:00")
    a2 = adj.submit_application(
        student_id=STU_002, course_id=info["course_id"],
        scope=LeadScope.INDEPENDENT_CROSS, slot_id=SLOT_MAIN,
        endorsement_id=END_ZY, submitted_by="INSPECTOR-01",
        submitted_at="2026-12-06T09:06:00")
    ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
    return ws, adj, svc, ev, info, a1, a2


def step_mutation_voyage_basis(tmp: Path) -> None:
    section("12. 变异一：单独改一次真实航程依据（追加更正片 + 新报告）")
    ws, adj, svc, ev, info, a1, a2 = _fresh_mutation_ws(tmp)
    # 把跨站 Y 腿 60–120 更正为 60–110（更正按生效日转换，旧片链保留）
    store = BlockStore.load(str(ws.warehouse_dir))
    store.append_piece(
        flight=FLIGHT_CROSS, segment="SEG-CROSS", start_km=60, end_km=110,
        label=Label.OFFICIAL, reporter="REP-STATION-Y", order_no="CY-301",
        effective_from=AUDIT_DAY, signature="sig-cross-y-301-r1",
        supersedes=info["pieces"]["p_cy"])
    ev2 = EvidenceService(str(ws.warehouse_dir))
    outcome = ev2.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
    check("更正后签出 RPT-0002-003，净里程收缩为 110km",
          outcome.report_id == "RPT-0002-003" and outcome.net_km == 110,
          f"{outcome.report_id} net={outcome.net_km}")
    check("三个版本各自原值永久可读：60 / 120 / 110",
          ev2.trace("RPT-0002-001").net_km == 60
          and ev2.trace("RPT-0002-002").net_km == 120
          and ev2.trace("RPT-0002-003").net_km == 110)
    d2 = RosterAdjudicator(ws, ev2).review(a2, on_day=AUDIT_DAY)
    check("新版未证明申请的 0–120 范围 → 阻断 new-version-does-not-prove-scope",
          (not d2.eligible)
          and "new-version-does-not-prove-scope" in d2.blockers
          and d2.evidence["latest_ref"] == "RPT-0002-003",
          str(d2.blockers))
    try:
        svc.open_class(class_id=CLS_NEXT, slot_id=SLOT_NEXT, leader_id=STU_002,
                       mode=PATH_COUNTERSIGN, app_id=a2.app_id,
                       opened_by="INSPECTOR-01", opened_at="2026-12-14T08:55:00",
                       student_ids=(STU_002,), reviewer_present=True)
        check("依据不足时核换签开课被拒", False, "未抛 GateError")
    except RosterGateError as exc:
        check("依据不足时核换签开课被拒（not-eligible）",
              exc.code == "not-eligible", exc.code)
    d1 = RosterAdjudicator(ws, ev2).review(a1, on_day=AUDIT_DAY)
    check("同一变异不影响第一名的同台监护路径（仍可领）", d1.eligible,
          str(d1.blockers))


def step_mutation_teacher(tmp: Path) -> None:
    section("13. 变异二：单独改一次教师条件（TCH-01 资格 12-05 失效）")
    ws, adj, svc, ev, info, a1, a2 = _fresh_mutation_ws(tmp)
    master = ws.load_master()
    master["teachers"][TCH_01]["qual"]["valid_to"] = "2026-12-05"
    ws.save_master(master)
    d1 = adj.review(a1, on_day=AUDIT_DAY)
    d2 = adj.review(a2, on_day=AUDIT_DAY)
    check("第一名同台监护失去合格教师 → teacher-qualification-invalid",
          (not d1.eligible)
          and "teacher-qualification-invalid" in d1.blockers
          and "same-platform-teacher-missing" in d1.blockers,
          str(d1.blockers))
    check("第二名的唯一复核人资格同步失效 → reviewer-unavailable",
          (not d2.eligible) and "reviewer-unavailable" in d2.blockers,
          str(d2.blockers))
    try:
        svc.open_class(class_id=CLS_MAIN, slot_id=SLOT_MAIN, leader_id=STU_001,
                       mode=PATH_GUARDIAN, app_id=a1.app_id,
                       opened_by="INSPECTOR-01", opened_at="2026-12-07T08:55:00",
                       student_ids=(STU_001, STU_002))
        check("教师条件不满足时开课被拒", False, "未抛 GateError")
    except RosterGateError as exc:
        check("教师条件不满足时开课被拒（not-eligible）",
              exc.code == "not-eligible", exc.code)
    check("课未开成，12-07 时段保持 open（未被耗尽）",
          ws.slot(SLOT_MAIN).status.value == "open")


def step_mutation_facility(tmp: Path) -> None:
    section("14. 变异三（附加隔离实验）：单独改一次设施条件（撤回 S2 设施授权）")
    ws, adj, svc, ev, info, a1, a2 = _fresh_mutation_ws(tmp)
    master = ws.load_master()
    for auth in master["students"][STU_002]["authorizations"]:
        if auth["kind"] == "facility":
            auth["status"] = "revoked"
    ws.save_master(master)
    d2 = adj.review(a2, on_day=AUDIT_DAY)
    d1 = adj.review(a1, on_day=AUDIT_DAY)
    check("S2 缺设施授权 → student-auth-facility-missing-or-expired，不开独立资格",
          (not d2.eligible)
          and "student-auth-facility-missing-or-expired" in d2.blockers,
          str(d2.blockers))
    check("设施变异只影响 S2；S1 同台监护路径仍合格", d1.eligible,
          str(d1.blockers))


def main() -> int:
    print("#" * 100)
    print("# 飞行教室值班表逐项核验 —— 带飞档案多出一段合规航程")
    print("#" * 100)
    demo_root = ROOT / "var" / "duty-demo"
    with tempfile.TemporaryDirectory(prefix="duty-mut-") as tmp:
        tmp_path = Path(tmp)
        step_baseline_short_test()
        step_main_example(demo_root)
        step_mutation_voyage_basis(tmp_path)
        step_mutation_teacher(tmp_path)
        step_mutation_facility(tmp_path)

    section("核验结论")
    print(f"逐项检查通过 {PASS_COUNT} 项；失败 {len(FAILURES)} 项。")
    print("""
值班结论（与主示例记录一致）：
  * 本堂 CLS-20261207-01（2026-12-07 09:00，SIM-ROOM-1，SLOT-2026-12-07-AM）
    实际领台：STU-001 林骁——已登记在效本站副手资格 Q-DEP-LX，
    由该时段唯一在槽带飞教师 TCH-01 陆衡同台监护（same-platform-guardian）。
    该教师时段已 consumed 于 CLS-20261207-01，重复安排被 slot-exhausted 拒绝。
  * 第二名 STU-002 周越：旧签注 END-ZY-001 引用 RPT-0002-001（原版本 60km
    永久可读）；档案多出的跨站 Y 腿使归集站在效区间并集为 120km，但直到
    仓库实际签出 RPT-0002-002（120km，覆盖 0–120 签认范围）后才放行；
    资格保留 14 天至 2026-12-20。
  * 下一堂 CLS-20261214-01（新时段 SLOT-2026-12-14-AM）：由 TCH-01 到席
    核换签（CS-CLS-20261214-01），STU-002 换签为独立领台并获
    Q-INDEP-STU-002（2026-12-14→2027-12-14）；同槽预核显示 STU-001 的
    副手+同台监护资格也仍可用于后续排班。
  * 上堂课 CLS-20261129-01 按已发出席册照原身份记：领台 TCH-01（带飞教师），
    immutable。
  * 变异：航程依据更正使新版降为 110km 时 S2 被 new-version-does-not-prove-scope
    阻断；TCH-01 资格失效则两条路径同时关闭；撤回 S2 设施授权只关闭 S2 路径。
""")
    if FAILURES:
        print("失败项：")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部示例逐项核验通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
