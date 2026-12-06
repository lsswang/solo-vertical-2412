"""飞行教室值班/领台规则的可执行验收。

覆盖：旧版本回查、在效区间去重与维修排除、新证未签/新版不足不开资格、
两名学员的两种领台路径、唯一教师时段耗尽防重排、资格保留期、核换签
签出新资格、历史课照原身份记，以及航程依据/教师/设施三类单独变异。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from carbonchain.blocks import BlockStore
from carbonchain.model import Label

from flightschool import (
    ClassOrigin,
    ClassService,
    EvidenceService,
    LeadScope,
    RosterAdjudicator,
    RosterGateError,
    SchoolWorkspace,
    build_school_demo,
)
from flightschool.cli import main as cli_main
from flightschool.model import AppStatus
from flightschool.roster import (
    PATH_COUNTERSIGN,
    PATH_GUARDIAN,
    choose_leader,
)
from flightschool.scenario import (
    AUDIT_DAY,
    CLS_MAIN,
    CLS_NEXT,
    END_LX,
    END_ZY,
    FAMILY_CROSS,
    FLIGHT_CROSS,
    SLOT_MAIN,
    SLOT_NEXT,
    STU_001,
    STU_002,
    TCH_01,
)


class SchoolScenario(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "school"
        self.info = build_school_demo(self.root)
        self.ws = SchoolWorkspace(self.root)
        self.adj = RosterAdjudicator(self.ws)
        self.svc = ClassService(self.ws)
        self.ev = EvidenceService(str(self.ws.warehouse_dir))
        self.app1 = self.adj.submit_application(
            student_id=STU_001, course_id=self.info["course_id"],
            scope=LeadScope.DEPUTY_SUPERVISED, slot_id=SLOT_MAIN,
            endorsement_id=END_LX, submitted_by="INSPECTOR-01",
            submitted_at="2026-12-06T09:05:00")
        self.app2 = self.adj.submit_application(
            student_id=STU_002, course_id=self.info["course_id"],
            scope=LeadScope.INDEPENDENT_CROSS, slot_id=SLOT_MAIN,
            endorsement_id=END_ZY, submitted_by="INSPECTOR-01",
            submitted_at="2026-12-06T09:06:00")

    def tearDown(self):
        self.tmp.cleanup()

    # ------------------------------------------------------------ 起点回查
    def test_01_starting_report_family_traceability(self):
        # 复看起点短测的同一不变量：旧签注引用的原版本永久可读、原值不变
        old_cross = self.ev.trace("RPT-0002-001", on_day=AUDIT_DAY)
        self.assertTrue(old_cross.exists and old_cross.is_issued_report)
        self.assertEqual(old_cross.net_km, 60)
        self.assertEqual(old_cross.covered_range, (0, 60))
        old_home = self.ev.trace("RPT-0001-001", on_day=AUDIT_DAY)
        self.assertEqual(old_home.net_km, 100)
        # 区块哈希链可验
        BlockStore.load(str(self.ws.warehouse_dir)).verify()

    def test_02_station_active_intervals_dedup_and_exclude(self):
        home = self.ev.station_preview(self.info["flight_home"], AUDIT_DAY)
        self.assertEqual(home.net_km, 100)          # 0-80 + 60-100 并集
        self.assertEqual(home.covered_range, (0, 100))
        self.assertEqual([d.overlap_km for d in home.disputes], [20])
        self.assertEqual(sum(e.end_km - e.start_km for e in home.excluded), 5)
        cross = self.ev.station_preview(FLIGHT_CROSS, AUDIT_DAY)
        self.assertEqual(cross.net_km, 120)        # 多出的 Y 腿已在效

    # ------------------------------------------------------------ 申请受理
    def test_03_application_must_match_endorsement_owner(self):
        with self.assertRaises(RosterGateError) as ctx:
            self.adj.submit_application(
                student_id=STU_001, course_id=self.info["course_id"],
                scope=LeadScope.INDEPENDENT_CROSS, slot_id=SLOT_MAIN,
                endorsement_id=END_ZY, submitted_by="INSPECTOR-01",
                submitted_at="2026-12-06T09:10:00")
        self.assertEqual(ctx.exception.code, "application-incomplete")

    def test_04_incomplete_application_rejected_at_entry(self):
        with self.assertRaises(RosterGateError):
            self.adj.submit_application(
                student_id="STU-NOPE", course_id=self.info["course_id"],
                scope=LeadScope.DEPUTY_SUPERVISED, slot_id=SLOT_MAIN,
                endorsement_id=END_LX, submitted_by="INSPECTOR-01",
                submitted_at="2026-12-06T09:10:00")

    # ------------------------------------------------------------ 首次审核
    def test_05_s1_eligible_guardian_before_new_cert(self):
        d1 = self.adj.review(self.app1, on_day=AUDIT_DAY)
        self.assertTrue(d1.eligible, d1.blockers)
        self.assertEqual(d1.path, PATH_GUARDIAN)
        self.assertEqual(d1.granted_scope, LeadScope.DEPUTY_SUPERVISED)
        self.assertEqual(d1.required_teacher_id, TCH_01)

    def test_06_s2_blocked_when_new_cert_not_issued(self):
        d2 = self.adj.review(self.app2, on_day=AUDIT_DAY)
        self.assertFalse(d2.eligible)
        self.assertIn("new-cert-not-issued", d2.blockers)
        # 归集站已能算出 120，但没有实际签出的新证——仍不得开资格
        self.assertEqual(d2.evidence["station_preview_net_km"], 120)
        self.assertFalse(d2.evidence["new_cert_issued"])
        self.assertFalse(d2.evidence["proves_applied_scope"])
        codes = {c.code: c.ok for c in d2.checks}
        self.assertFalse(codes["usable-new-cert-issued"])
        self.assertTrue(codes["cross-scope-signoff-signed"])
        self.assertTrue(codes["reviewer-countersign-ready"])
        self.assertTrue(codes["student-auth-facility-active"])

    # ------------------------------------------------------------ 新证签出
    def test_07_issuing_new_version_unblocks_s2_and_keeps_old(self):
        outcome = self.ev.issue_report(flight=FLIGHT_CROSS,
                                       request_date=AUDIT_DAY)
        self.assertEqual(outcome.report_id, "RPT-0002-002")
        self.assertEqual(outcome.net_km, 120)
        # 旧签注原版本仍是 60
        old = self.ev.trace("RPT-0002-001", on_day=AUDIT_DAY)
        self.assertEqual(old.net_km, 60)
        new = self.ev.trace("RPT-0002-002", on_day=AUDIT_DAY)
        self.assertEqual(new.net_km, 120)
        d2 = self.adj.review(self.app2, on_day=AUDIT_DAY)
        self.assertTrue(d2.eligible, d2.blockers)
        self.assertEqual(d2.path, PATH_COUNTERSIGN)
        self.assertTrue(d2.hold is not None)
        self.assertEqual(d2.hold.held_until, "2026-12-20")  # 14 天周期
        self.assertEqual(d2.hold.governing_credential,
                         "POLICY:qualification-hold-14d")

    def test_08_audit_persists_hold_and_marks_candidate_held(self):
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        decisions = self.adj.audit_all(on_day=AUDIT_DAY)
        by_app = {d.app_id: d for d in decisions}
        self.assertTrue(by_app[self.app2.app_id].eligible)
        hold = self.ws.get_hold(self.app2.app_id)
        self.assertIsNotNone(hold)
        self.assertEqual(hold["held_until"], "2026-12-20")
        self.assertEqual(self.ws.get_application(self.app2.app_id).status,
                         AppStatus.HELD)
        self.assertEqual(self.ws.get_application(self.app1.app_id).status,
                         AppStatus.COMPLETE)

    # ------------------------------------------------------------ 主堂（S1）
    def test_09_open_main_class_with_s1_guardian_and_consume_slot(self):
        session = self.svc.open_class(
            class_id=CLS_MAIN, slot_id=SLOT_MAIN, leader_id=STU_001,
            mode=PATH_GUARDIAN, app_id=self.app1.app_id,
            opened_by="INSPECTOR-01", opened_at="2026-12-07T08:55:00",
            student_ids=(STU_001, STU_002))
        self.assertEqual(session.leader_id, STU_001)
        self.assertEqual(session.teacher_id, TCH_01)
        self.assertIsNone(session.reviewer_id)
        self.assertEqual(session.origin.value, "new-duty-roster")
        self.assertIn("RPT-0001-001", session.evidence_refs)
        slot = self.ws.slot(SLOT_MAIN)
        self.assertEqual(slot.status.value, "consumed")
        self.assertEqual(slot.consumed_by, CLS_MAIN)
        self.assertEqual(self.ws.get_application(self.app1.app_id).status,
                         AppStatus.USED)

    def test_10_exhausted_slot_cannot_be_scheduled_again(self):
        self.svc.open_class(
            class_id=CLS_MAIN, slot_id=SLOT_MAIN, leader_id=STU_001,
            mode=PATH_GUARDIAN, app_id=self.app1.app_id,
            opened_by="INSPECTOR-01", opened_at="2026-12-07T08:55:00",
            student_ids=(STU_001, STU_002))
        with self.assertRaises(RosterGateError) as ctx:
            self.svc.open_class(
                class_id="CLS-DUP", slot_id=SLOT_MAIN, leader_id=STU_002,
                mode=PATH_COUNTERSIGN, app_id=self.app2.app_id,
                opened_by="INSPECTOR-01", opened_at="2026-12-07T09:05:00",
                student_ids=(STU_002,), reviewer_present=True)
        self.assertEqual(ctx.exception.code, "slot-exhausted")

    def test_11_countersign_requires_reviewer_presence(self):
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        with self.assertRaises(RosterGateError) as ctx:
            self.svc.open_class(
                class_id=CLS_NEXT, slot_id=SLOT_NEXT, leader_id=STU_002,
                mode=PATH_COUNTERSIGN, app_id=self.app2.app_id,
                opened_by="INSPECTOR-01", opened_at="2026-12-14T08:55:00",
                student_ids=(STU_002,), reviewer_present=False)
        self.assertEqual(ctx.exception.code, "reviewer-not-present")
        # 被拒后时段仍开放、资格未签出
        self.assertEqual(self.ws.slot(SLOT_NEXT).status.value, "open")
        self.assertFalse(
            any(q["kind"] == "independent-lead"
                for q in self.ws.student(STU_002)["qualifications"]))

    def test_12_complete_main_class_saves_traceable_records(self):
        self.svc.open_class(
            class_id=CLS_MAIN, slot_id=SLOT_MAIN, leader_id=STU_001,
            mode=PATH_GUARDIAN, app_id=self.app1.app_id,
            opened_by="INSPECTOR-01", opened_at="2026-12-07T08:55:00",
            student_ids=(STU_001, STU_002))
        records = self.svc.complete_class(CLS_MAIN, "2026-12-07")
        self.assertEqual({r.student_id for r in records},
                         {STU_001, STU_002})
        leader_rec = next(r for r in records if r.student_id == STU_001)
        self.assertEqual(leader_rec.actual_leader_id, STU_001)
        self.assertEqual(leader_rec.qualification_after, "Q-DEP-LX")
        self.assertIn("RPT-0001-001", leader_rec.evidence_refs)
        self.assertEqual(self.ws.get_class(CLS_MAIN).status, "completed")
        self.assertEqual(len(self.ws.list_completions()), 4)  # 历史2+本堂2

    # ------------------------------------------------------------ 下一堂（S2 换签）
    def test_13_next_class_s2_countersign_grants_independent_qual(self):
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        self.adj.audit_all(on_day=AUDIT_DAY)
        session = self.svc.open_class(
            class_id=CLS_NEXT, slot_id=SLOT_NEXT, leader_id=STU_002,
            mode=PATH_COUNTERSIGN, app_id=self.app2.app_id,
            opened_by="INSPECTOR-01", opened_at="2026-12-14T08:55:00",
            student_ids=(STU_001, STU_002), reviewer_present=True)
        self.assertEqual(session.leader_id, STU_002)
        self.assertEqual(session.reviewer_id, TCH_01)
        self.assertEqual(session.countersign_ref, f"CS-{CLS_NEXT}")
        self.assertIn("RPT-0002-002", session.evidence_refs)
        qual = next(q for q in self.ws.student(STU_002)["qualifications"]
                    if q["kind"] == "independent-lead")
        self.assertEqual(qual["qual_id"], f"Q-INDEP-{STU_002}")
        self.assertEqual(qual["valid_from"], "2026-12-14")
        self.assertEqual(qual["valid_to"], "2027-12-14")
        self.assertEqual(self.ws.get_application(self.app2.app_id).status,
                         AppStatus.CONVERTED.value)
        records = self.svc.complete_class(CLS_NEXT, "2026-12-14")
        s2_rec = next(r for r in records if r.student_id == STU_002)
        self.assertEqual(s2_rec.qualification_after, f"Q-INDEP-{STU_002}")
        self.assertEqual(s2_rec.countersign_ref, f"CS-{CLS_NEXT}")

    def test_14_hold_expiry_blocks_late_countersign(self):
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        self.adj.audit_all(on_day=AUDIT_DAY)  # 保留至 2026-12-20
        master = self.ws.load_master()
        master["slots"].append({
            "slot_id": "SLOT-2027-01-05-AM",
            "start": "2027-01-05T09:00", "end": "2027-01-05T10:00",
            "room": "SIM-ROOM-1", "teacher_id": TCH_01,
            "status": "open", "consumed_by": None})
        self.ws.save_master(master)
        with self.assertRaises(RosterGateError) as ctx:
            self.svc.open_class(
                class_id="CLS-LATE", slot_id="SLOT-2027-01-05-AM",
                leader_id=STU_002, mode=PATH_COUNTERSIGN,
                app_id=self.app2.app_id, opened_by="INSPECTOR-01",
                opened_at="2027-01-05T08:55:00",
                student_ids=(STU_002,), reviewer_present=True)
        self.assertEqual(ctx.exception.code, "qualification-hold-expired")

    # ------------------------------------------------------------ 历史照原身份
    def test_15_previous_class_keeps_original_identity(self):
        prev = self.ws.get_class("CLS-20261129-01")
        self.assertEqual(prev.origin, ClassOrigin.SENT_ROSTER)
        self.assertTrue(prev.immutable)
        self.assertEqual(prev.leader_id, TCH_01)
        self.assertEqual(prev.lead_scope.value, "teacher-own")
        self.assertEqual(len(prev.completions), 2)
        roster = self.ws.list_attendance_rosters()[0]
        self.assertEqual(roster["leader"]["leader_id"], TCH_01)

    # ------------------------------------------------------------ 排班选择
    def test_16_choose_leader_prefers_closed_guardian_path(self):
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        d1 = self.adj.review(self.app1, on_day=AUDIT_DAY)
        d2 = self.adj.review(self.app2, on_day=AUDIT_DAY)
        self.assertEqual(choose_leader([d2, d1]), self.app1.app_id)

    # ------------------------------------------------------------ 变异一：航程依据
    def test_17_mutation_voyage_basis_shrink_new_version_fails_scope(self):
        # 先签 120 新证（主路径）
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        # 再改一次真实航程依据：追加更正片把 Y 腿 60-120 缩成 60-110
        ids = self.info["pieces"]
        store = BlockStore.load(str(self.ws.warehouse_dir))
        store.append_piece(
            flight=FLIGHT_CROSS, segment="SEG-CROSS", start_km=60, end_km=110,
            label=Label.OFFICIAL,
            reporter="REP-STATION-Y", order_no="CY-301",
            effective_from=AUDIT_DAY, signature="sig-cross-y-301-r1",
            supersedes=ids["p_cy"])
        ev2 = EvidenceService(str(self.ws.warehouse_dir))
        shrunk = ev2.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        self.assertEqual(shrunk.report_id, "RPT-0002-003")
        self.assertEqual(shrunk.net_km, 110)
        # 三个版本各自原值不可变
        self.assertEqual(ev2.trace("RPT-0002-001").net_km, 60)
        self.assertEqual(ev2.trace("RPT-0002-002").net_km, 120)
        self.assertEqual(ev2.trace("RPT-0002-003").net_km, 110)
        d2 = RosterAdjudicator(self.ws, ev2).review(
            self.app2, on_day=AUDIT_DAY)
        self.assertFalse(d2.eligible)
        self.assertIn("new-version-does-not-prove-scope", d2.blockers)
        with self.assertRaises(RosterGateError) as ctx:
            ClassService(self.ws).open_class(
                class_id=CLS_NEXT, slot_id=SLOT_NEXT, leader_id=STU_002,
                mode=PATH_COUNTERSIGN, app_id=self.app2.app_id,
                opened_by="INSPECTOR-01", opened_at="2026-12-14T08:55:00",
                student_ids=(STU_002,), reviewer_present=True)
        self.assertEqual(ctx.exception.code, "not-eligible")
        # S1 的同台监护路径不受跨站依据变异影响
        d1 = RosterAdjudicator(self.ws, ev2).review(
            self.app1, on_day=AUDIT_DAY)
        self.assertTrue(d1.eligible)

    # ------------------------------------------------------------ 变异二：教师条件
    def test_18_mutation_teacher_qualification_expires_blocks_both(self):
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        master = self.ws.load_master()
        master["teachers"][TCH_01]["qual"]["valid_to"] = "2026-12-05"
        self.ws.save_master(master)
        adj = RosterAdjudicator(self.ws)
        d1 = adj.review(self.app1, on_day=AUDIT_DAY)
        d2 = adj.review(self.app2, on_day=AUDIT_DAY)
        self.assertFalse(d1.eligible)
        self.assertIn("teacher-qualification-invalid", d1.blockers)
        self.assertFalse(d2.eligible)
        self.assertIn("reviewer-unavailable", d2.blockers)
        with self.assertRaises(RosterGateError) as ctx:
            self.svc.open_class(
                class_id=CLS_MAIN, slot_id=SLOT_MAIN, leader_id=STU_001,
                mode=PATH_GUARDIAN, app_id=self.app1.app_id,
                opened_by="INSPECTOR-01", opened_at="2026-12-07T08:55:00",
                student_ids=(STU_001, STU_002))
        self.assertEqual(ctx.exception.code, "not-eligible")
        # 课没开成，时段未被耗尽
        self.assertEqual(self.ws.slot(SLOT_MAIN).status.value, "open")

    def test_19_mutation_teacher_absent_blocks_paths(self):
        master = self.ws.load_master()
        master["teachers"][TCH_01]["absent_from"] = "2026-12-07"
        self.ws.save_master(master)
        d1 = RosterAdjudicator(self.ws).review(self.app1, on_day=AUDIT_DAY)
        self.assertIn("teacher-absent", d1.blockers)
        self.assertIn("same-platform-teacher-missing", d1.blockers)

    # ------------------------------------------------------------ 变异三：设施条件
    def test_20_mutation_facility_revoked_blocks_only_s2(self):
        self.ev.issue_report(flight=FLIGHT_CROSS, request_date=AUDIT_DAY)
        master = self.ws.load_master()
        for a in master["students"][STU_002]["authorizations"]:
            if a["kind"] == "facility":
                a["status"] = "revoked"
        self.ws.save_master(master)
        adj = RosterAdjudicator(self.ws)
        d2 = adj.review(self.app2, on_day=AUDIT_DAY)
        self.assertFalse(d2.eligible)
        self.assertIn("student-auth-facility-missing-or-expired", d2.blockers)
        d1 = adj.review(self.app1, on_day=AUDIT_DAY)
        self.assertTrue(d1.eligible)

    # ------------------------------------------------------------ 新证未签不得开课
    def test_22_open_countersign_before_new_cert_refused(self):
        with self.assertRaises(RosterGateError) as ctx:
            self.svc.open_class(
                class_id=CLS_NEXT, slot_id=SLOT_NEXT, leader_id=STU_002,
                mode=PATH_COUNTERSIGN, app_id=self.app2.app_id,
                opened_by="INSPECTOR-01", opened_at="2026-12-14T08:55:00",
                student_ids=(STU_002,), reviewer_present=True)
        self.assertEqual(ctx.exception.code, "not-eligible")
        self.assertEqual(self.ws.slot(SLOT_NEXT).status.value, "open")
        self.assertFalse(
            any(q["kind"] == "independent-lead"
                for q in self.ws.student(STU_002)["qualifications"]))

    # ------------------------------------------------------------ 新入口 CLI
    def _cli_json(self, argv: list[str]) -> tuple[int, dict]:
        buf = StringIO()
        with redirect_stdout(buf):
            rc = cli_main(argv)
        return rc, json.loads(buf.getvalue())

    def test_21_cli_entry_applications_classes_and_trace(self):
        root = str(self.root / "cli-ws")
        rc, init = self._cli_json(["init", "--root", root])
        self.assertEqual(rc, 0)
        self.assertEqual(init["rpt_cross_old"], "RPT-0002-001")
        rc, applied = self._cli_json([
            "apply", "--root", root, "--student", STU_001,
            "--scope", "deputy-supervised", "--slot", SLOT_MAIN,
            "--endorsement", END_LX, "--at", "2026-12-06T09:05:00"])
        self.assertEqual(rc, 0)
        self.assertEqual(applied["application"]["app_id"],
                         "APP-20261206-001")
        rc, classes = self._cli_json(["classes", "--root", root])
        self.assertEqual(rc, 0)
        self.assertIn("CLS-20261129-01",
                      [c["class_id"] for c in classes["classes"]])
        rc, traced = self._cli_json(["trace", "--root", root,
                                     "--ref", "RPT-0002-001"])
        self.assertEqual(rc, 0)
        self.assertEqual(traced["net_km"], 60)
        # 经 CLI 递第二份申请也应被受理
        rc, applied2 = self._cli_json([
            "apply", "--root", root, "--student", STU_002,
            "--scope", "independent-cross-countersign", "--slot", SLOT_MAIN,
            "--endorsement", END_ZY, "--at", "2026-12-06T09:06:00"])
        self.assertEqual(rc, 0)
        self.assertEqual(applied2["application"]["app_id"],
                         "APP-20261206-002")


if __name__ == "__main__":
    unittest.main(verbosity=2)
