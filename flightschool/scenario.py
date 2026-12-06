"""题面主场景造数：一个飞行教室工作区 + 其使用的 carbonchain 仓库。

凭据时间线（审核日 2026-12-06）
------------------------------
仓库区块源（固定小区块、哈希链）：

* VX-2412-HOME（第一名学员林骁的本站实航）：
  - REP-HOME-A  0–80 正式片（11-02 生效）
  - REP-HOME-B 60–100 正式片（11-03 生效）→ 重叠 60–80 共 20km 只计一次，
    并集 0–100 = 100km，重叠登记上游争议
  - REP-HOME-A 90–95 维修调机片 → 永远排除
  - 11-20 出旧报告 RPT-0001-001 = 100km，被签注 END-LX-001 引用
* VX-2412-CROSS（第二名学员周越的跨站经历）：
  - REP-STATION-X  0–60  X 站腿（11-10 生效）
  - REP-STATION-Y 60–120 Y 站腿（11-25 生效）——档案里「多出的一段合规航程」
  - 11-20 出旧报告 RPT-0002-001 时 Y 腿尚未生效 → 原版本只证明 60km，
    被旧签注 END-ZY-001 引用；学校 11-28 签认完整跨站范围 0–120。
  - 审核当天若经出证方签出新版本 RPT-0002-002，才证明完整 120km。

学校主档：课程档 CRS-SIM-2412、教师 TCH-01（唯一在槽教师兼复核人）、
两名学员的资格/授权/签认、两条已发签注、三个教师时段、上堂课出席册。
"""

from __future__ import annotations

import shutil
from dataclasses import asdict
from pathlib import Path

from carbonchain.authority import (
    AirportConfig,
    Grant,
    GrantKind,
    MergerContract,
    Registry,
    ReportingPeriod,
    TrusteeSeat,
)
from carbonchain.blocks import BlockStore
from carbonchain.model import Label

from .model import (
    Authorization,
    ClassOrigin,
    ClassSession,
    CompletionRecord,
    CourseFile,
    CourseRequirement,
    Endorsement,
    LeadScope,
    Qualification,
    ScopeSignOff,
    SlotStatus,
    Teacher,
    TeacherSlot,
)
from .workspace import SchoolWorkspace

# ---------------------------------------------------------------- 固定编号
SCHOOL_ID = "FC-2412"
SCHOOL_NAME = "飞行教室（桌面模拟器）"
AIRPORT = "SCHOOL-FC"

AUDIT_DAY = "2026-12-06"
CLASS_DAY = "2026-12-07"
NEXT_CLASS_DAY = "2026-12-14"
PREV_CLASS_DAY = "2026-11-29"

COURSE_ID = "CRS-SIM-2412"
PREV_COURSE_ID = "CRS-SIM-2411"
ROOM = "SIM-ROOM-1"

TCH_01 = "TCH-01"
TCH_02 = "TCH-02"                 # 另一名教师：有资格但不排在本时段
STU_001 = "STU-001"               # 林骁：本站副手
STU_002 = "STU-002"               # 周越：教案+设施授权，跨站待换签
INSPECTOR = "INSPECTOR-01"        # 验收人（新入口操作者）
TRAINING_OFFICE = "TRAINING-OFFICE"

SLOT_PREV = "SLOT-2026-11-29-AM"
SLOT_MAIN = "SLOT-2026-12-07-AM"  # 下一堂（新值班表审核对象）
SLOT_NEXT = "SLOT-2026-12-14-AM"  # 再下一堂（排班资格核对）

CLS_PREV = "CLS-20261129-01"
CLS_MAIN = "CLS-20261207-01"
CLS_NEXT = "CLS-20261214-01"

END_LX = "END-LX-001"
END_ZY = "END-ZY-001"

FLIGHT_HOME = "VX-2412-HOME"
FLIGHT_CROSS = "VX-2412-CROSS"

REP_HOME_A = "REP-HOME-A"
REP_HOME_B = "REP-HOME-B"
REP_X = "REP-STATION-X"
REP_Y = "REP-STATION-Y"
TRUSTEE = "TRUSTEE-SCHOOL"

FAMILY_HOME = "RPT-0001"
FAMILY_CROSS = "RPT-0002"
RPT_HOME_OLD = "RPT-0001-001"     # 100km，END-LX 引用
RPT_CROSS_OLD = "RPT-0002-001"    # 60km，END-ZY 引用
RPT_CROSS_NEW = "RPT-0002-002"    # 120km（审核中实际签出后才有）


def _build_warehouse(warehouse_dir: str) -> dict:
    """建区块源 + 注册表，并签出两条旧版本报告。返回关键编号。"""
    store = BlockStore.create(warehouse_dir, max_pieces_per_block=2)

    p_ha = store.append_piece(
        flight=FLIGHT_HOME, segment="SEG-HOME", start_km=0, end_km=80,
        label=Label.OFFICIAL, reporter=REP_HOME_A, order_no="OH-100",
        effective_from="2026-11-02", signature="sig-home-a-100")
    p_hb = store.append_piece(
        flight=FLIGHT_HOME, segment="SEG-HOME", start_km=60, end_km=100,
        label=Label.OFFICIAL, reporter=REP_HOME_B, order_no="OB-200",
        effective_from="2026-11-03", signature="sig-home-b-200")
    p_hm = store.append_piece(
        flight=FLIGHT_HOME, segment="SEG-MAINT-9", start_km=90, end_km=95,
        label=Label.MAINTENANCE, reporter=REP_HOME_A, order_no="OH-101",
        effective_from="2026-11-04", signature="sig-home-a-101")

    p_cx = store.append_piece(
        flight=FLIGHT_CROSS, segment="SEG-CROSS", start_km=0, end_km=60,
        label=Label.OFFICIAL, reporter=REP_X, order_no="CX-300",
        effective_from="2026-11-10", signature="sig-cross-x-300")
    # 档案中新多出的一段合规航程：跨站 Y 腿 60–120
    p_cy = store.append_piece(
        flight=FLIGHT_CROSS, segment="SEG-CROSS", start_km=60, end_km=120,
        label=Label.OFFICIAL, reporter=REP_Y, order_no="CY-301",
        effective_from="2026-11-25", signature="sig-cross-y-301")

    registry = Registry(
        airports={
            AIRPORT: AirportConfig(
                airport_id=AIRPORT, disclosure_grain="station-level",
                org_merge_approved_at="2025-12-15",
                periods=[ReportingPeriod("P-2026H2", "2026-07-01",
                                        "2026-12-31")])
        },
        contracts=[
            MergerContract("MC-HOME", FLIGHT_HOME,
                           (REP_HOME_A, REP_HOME_B), auth_from="2026-10-01"),
            MergerContract("MC-CROSS", FLIGHT_CROSS,
                           (REP_X, REP_Y), auth_from="2026-10-01"),
        ],
        grants=[
            Grant("G-HA-DETAIL", REP_HOME_A, GrantKind.DETAIL,
                  "2026-01-01", None),
            Grant("G-HB-DETAIL", REP_HOME_B, GrantKind.DETAIL,
                  "2026-01-01", None),
            Grant("G-CX-DETAIL", REP_X, GrantKind.DETAIL,
                  "2026-01-01", None),
            Grant("G-CY-DETAIL", REP_Y, GrantKind.DETAIL,
                  "2026-01-01", None),
        ],
        coordinate_sets={},
        trustee=TrusteeSeat(trustee_id=TRUSTEE),
        auditors=[],
        witnesses=[],
    )
    registry.save(str(Path(warehouse_dir) / "registry.json"))

    # 旧版本报告由出证方实际签出（不是学校自己写的）
    from carbonchain import Certifier
    certifier = Certifier(warehouse_dir)
    home_old = certifier.submit_merge(
        flight=FLIGHT_HOME, airport_id=AIRPORT,
        request_date="2026-11-20", mode="trustee")
    cross_old = certifier.submit_merge(
        flight=FLIGHT_CROSS, airport_id=AIRPORT,
        request_date="2026-11-20", mode="trustee")
    assert getattr(home_old, "report_id", None) == RPT_HOME_OLD, home_old
    assert getattr(cross_old, "report_id", None) == RPT_CROSS_OLD, cross_old
    assert home_old.net_km == 100 and cross_old.net_km == 60

    return {
        "pieces": {"p_ha": p_ha.piece_id, "p_hb": p_hb.piece_id,
                   "p_hm": p_hm.piece_id, "p_cx": p_cx.piece_id,
                   "p_cy": p_cy.piece_id},
        "rpt_home_old": RPT_HOME_OLD, "rpt_cross_old": RPT_CROSS_OLD,
        "rpt_cross_new": RPT_CROSS_NEW,
        "home_old_net": home_old.net_km, "cross_old_net": cross_old.net_km,
    }


def _school_master() -> dict:
    course = CourseFile(
        course_id=COURSE_ID,
        title="桌面模拟器接班实训（2412 期）",
        venue_kind="desktop-simulator-only",
        requirements={
            LeadScope.DEPUTY_SUPERVISED: CourseRequirement(
                scope=LeadScope.DEPUTY_SUPERVISED, course_id=COURSE_ID,
                required_qual_kind="station-deputy",
                evidence_min_net_km=100,
                require_same_platform_teacher=True),
            LeadScope.INDEPENDENT_CROSS: CourseRequirement(
                scope=LeadScope.INDEPENDENT_CROSS, course_id=COURSE_ID,
                required_auth_kinds=("lesson-plan", "facility"),
                require_scope_signoff=True,
                evidence_must_cover_signoff=True,
                require_reviewer_countersign=True,
                grants_qual_kind="independent-lead",
                grant_valid_days=365),
            LeadScope.TEACHER_OWN: CourseRequirement(
                scope=LeadScope.TEACHER_OWN, course_id=COURSE_ID,
                required_qual_kind="sim-instructor"),
        })

    tch01 = Teacher(
        teacher_id=TCH_01, name="陆衡",
        qual=Qualification(
            qual_id="IQ-TCH-01", holder_id=TCH_01, kind="sim-instructor",
            granted_at="2025-08-01", valid_from="2026-01-01",
            valid_to="2027-08-31", status="registered",
            note="校内模拟带训指导资格（登记在效）"),
        reviewer_roles=("cross-station-countersign",))
    tch02 = Teacher(
        teacher_id=TCH_02, name="苏敏",
        qual=Qualification(
            qual_id="IQ-TCH-02", holder_id=TCH_02, kind="sim-instructor",
            granted_at="2025-08-01", valid_from="2026-01-01",
            valid_to="2027-08-31", status="registered"),
        reviewer_roles=())

    stu001 = {
        "student_id": STU_001, "name": "林骁",
        "qualifications": [asdict(Qualification(
            qual_id="Q-DEP-LX", holder_id=STU_001, kind="station-deputy",
            granted_at="2026-09-01", valid_from="2026-09-01",
            valid_to="2027-09-01", status="registered",
            note="本站副手资格；课程档允许在合格教师同台监督下带实训"))],
        "authorizations": [],
        "scope_signoffs": [],
    }
    stu002 = {
        "student_id": STU_002, "name": "周越",
        "qualifications": [],
        "authorizations": [
            asdict(Authorization(
                auth_id="AUTH-LP-ZY", holder_id=STU_002,
                kind="lesson-plan", valid_from="2026-10-01",
                valid_to="2027-06-30", status="registered")),
            asdict(Authorization(
                auth_id="AUTH-FAC-ZY", holder_id=STU_002,
                kind="facility", valid_from="2026-10-01",
                valid_to="2027-06-30", status="registered")),
        ],
        "scope_signoffs": [asdict(ScopeSignOff(
            signoff_id="SCOPE-ZY-CROSS", student_id=STU_002,
            family=FAMILY_CROSS, start_km=0, end_km=120,
            signed_at="2026-11-28", signer=TRAINING_OFFICE,
            status="signed"))],
    }

    endorsements = [
        asdict(Endorsement(
            endorsement_id=END_LX, student_id=STU_001, issued_at="2026-11-21",
            report_ref=RPT_HOME_OLD, flight=FLIGHT_HOME,
            scope_label="home-station-accompany-0-100",
            note="带飞签注已发给学校；永久引用报告族 %s 原版本" % FAMILY_HOME)),
        asdict(Endorsement(
            endorsement_id=END_ZY, student_id=STU_002, issued_at="2026-11-21",
            report_ref=RPT_CROSS_OLD, flight=FLIGHT_CROSS,
            scope_label="cross-station-leg-x-0-60",
            note="带飞签注已发给学校；引用跨站报告 %s 原版本（仅 X 站腿）"
                 % RPT_CROSS_OLD)),
    ]

    slots = [
        asdict(TeacherSlot(
            slot_id=SLOT_PREV, start=f"{PREV_CLASS_DAY}T09:00",
            end=f"{PREV_CLASS_DAY}T10:00", room=ROOM, teacher_id=TCH_01,
            status=SlotStatus.CONSUMED, consumed_by=CLS_PREV)),
        asdict(TeacherSlot(
            slot_id=SLOT_MAIN, start=f"{CLASS_DAY}T09:00",
            end=f"{CLASS_DAY}T10:00", room=ROOM, teacher_id=TCH_01,
            status=SlotStatus.OPEN)),
        asdict(TeacherSlot(
            slot_id=SLOT_NEXT, start=f"{NEXT_CLASS_DAY}T09:00",
            end=f"{NEXT_CLASS_DAY}T10:00", room=ROOM, teacher_id=TCH_01,
            status=SlotStatus.OPEN)),
    ]

    return {
        "school_id": SCHOOL_ID, "name": SCHOOL_NAME,
        "audit_day": AUDIT_DAY, "qual_hold_days": 14,
        "courses": {COURSE_ID: {
            "course_id": course.course_id, "title": course.title,
            "venue_kind": course.venue_kind,
            "requirements": {k.value: asdict(v)
                             for k, v in course.requirements.items()}}},
        "teachers": {TCH_01: asdict(tch01), TCH_02: asdict(tch02)},
        "students": {STU_001: stu001, STU_002: stu002},
        "endorsements": endorsements,
        "slots": slots,
    }


def _seed_previous_class(ws: SchoolWorkspace) -> None:
    """上堂课出席册（已发学校）+ 照原身份登记的历史课堂与完成记录。"""
    roster = {
        "roster_id": "ATT-2026-1129",
        "class_id": CLS_PREV,
        "course_id": PREV_COURSE_ID,
        "day": PREV_CLASS_DAY,
        "slot_id": SLOT_PREV,
        "room": ROOM,
        "sent_to_school_at": "2026-11-30",
        "leader": {
            "leader_id": TCH_01, "name": "陆衡",
            "role": "带飞教师（独立领台）", "qual_ref": "IQ-TCH-01",
            "qual_valid_on": PREV_CLASS_DAY,
        },
        "entries": [
            {"student_id": STU_001, "name": "林骁", "present": True,
             "role": "参训"},
            {"student_id": STU_002, "name": "周越", "present": True,
             "role": "参训"},
        ],
        "note": "上堂课出席册已发给学校；已经上完的一堂照原身份记，不得改写。",
    }
    ws.save_attendance_roster(roster)

    session = ClassSession(
        class_id=CLS_PREV, course_id=PREV_COURSE_ID, slot_id=SLOT_PREV,
        day=PREV_CLASS_DAY, room=ROOM, origin=ClassOrigin.SENT_ROSTER,
        leader_id=TCH_01, leader_role="teacher",
        lead_scope=LeadScope.TEACHER_OWN, path="teacher-own-qualification",
        teacher_id=TCH_01, reviewer_id=None, countersign_ref=None,
        app_ids=(), student_ids=(STU_001, STU_002),
        opened_by="attendance-roster-import",
        opened_at=f"{PREV_CLASS_DAY}T10:05:00", status="completed",
        completed_at=f"{PREV_CLASS_DAY}T10:00:00", immutable=True,
        note="由已发给学校的出席册原样登记；领台身份为当时的 TCH-01。")
    records = []
    for i, stu in enumerate((STU_001, STU_002), start=1):
        rec = CompletionRecord(
            record_id=f"CMP-20261129-{i:03d}-{stu}",
            class_id=CLS_PREV, student_id=stu, course_id=PREV_COURSE_ID,
            completed_on=PREV_CLASS_DAY, actual_leader_id=TCH_01,
            actual_leader_role="带飞教师（独立领台）",
            lead_scope=LeadScope.TEACHER_OWN.value,
            path="teacher-own-qualification",
            evidence_refs=("ATT-2026-1129",),
            qualification_after=None, countersign_ref=None)
        ws.save_completion(rec)
        records.append(rec)
    session.completions = records
    ws.save_class(session)


def build_school_demo(root: str | Path, *, reset: bool = True) -> dict:
    """从零重建完整飞行教室工作区，返回所有关键编号（供入口/核验引用）。"""
    root = Path(root)
    if reset and root.exists():
        shutil.rmtree(root)
    ws = SchoolWorkspace(root)
    ws.ensure_dirs()
    warehouse_info = _build_warehouse(str(ws.warehouse_dir))
    ws.init_master(_school_master())
    _seed_previous_class(ws)
    return {
        "root": str(root),
        "warehouse": str(ws.warehouse_dir),
        "audit_day": AUDIT_DAY,
        "course_id": COURSE_ID,
        "teacher": TCH_01,
        "student_1": STU_001,
        "student_2": STU_002,
        "slot_main": SLOT_MAIN,
        "slot_next": SLOT_NEXT,
        "slot_prev": SLOT_PREV,
        "class_prev": CLS_PREV,
        "class_main": CLS_MAIN,
        "class_next": CLS_NEXT,
        "endorsement_lx": END_LX,
        "endorsement_zy": END_ZY,
        "flight_home": FLIGHT_HOME,
        "flight_cross": FLIGHT_CROSS,
        **warehouse_info,
    }
