"""飞行教室工作区：学校主档 + 申请/课堂/完成记录的 JSON 落盘。

布局::

    <root>/
      warehouse/                 carbonchain 仓库（区块源 + 报告版本族）
      school.json                课程档/教师/学员资格/签注/时段台账
      attendance/ATT-*.json     已发给学校的上堂课出席册（只读输入）
      applications/APP-*.json    接班申请（验收人新入口递交）
      classes/CLS-*.json         实际开出的课（含领台事实与完成记录）
      completions/CMP-*.json     学员完成课程的可回查记录

所有写盘走「临时文件 + os.replace」原子替换；已发出的出席册与已开出的
历史课记录不提供改写入口（上一堂照原身份记）。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path

from .model import (
    AppStatus,
    Application,
    Authorization,
    ClassOrigin,
    ClassSession,
    CompletionRecord,
    CourseFile,
    Decision,
    Endorsement,
    LeadScope,
    Qualification,
    ScopeSignOff,
    SlotStatus,
    Teacher,
    TeacherSlot,
)

SCHOOL_FILE = "school.json"
WAREHOUSE_DIR = "warehouse"
ATTENDANCE_DIR = "attendance"
APPS_DIR = "applications"
CLASSES_DIR = "classes"
COMPLETIONS_DIR = "completions"
HOLDS_DIR = "holds"


class WorkspaceError(RuntimeError):
    pass


class SchoolWorkspace:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.warehouse_dir = self.root / WAREHOUSE_DIR
        self.attendance_dir = self.root / ATTENDANCE_DIR
        self.apps_dir = self.root / APPS_DIR
        self.classes_dir = self.root / CLASSES_DIR
        self.completions_dir = self.root / COMPLETIONS_DIR
        self.school_path = self.root / SCHOOL_FILE

    # ------------------------------------------------------------ 初始化
    def ensure_dirs(self) -> None:
        for d in (self.root, self.warehouse_dir, self.attendance_dir,
                  self.apps_dir, self.classes_dir, self.completions_dir,
                  self.root / HOLDS_DIR):
            d.mkdir(parents=True, exist_ok=True)

    def init_master(self, payload: dict) -> None:
        self.ensure_dirs()
        self._write_json(self.school_path, payload)

    @property
    def exists(self) -> bool:
        return self.school_path.exists()

    def load_master(self) -> dict:
        if not self.school_path.exists():
            raise WorkspaceError(f"工作区尚未初始化：{self.root}（先运行 init）")
        with open(self.school_path, encoding="utf-8") as fh:
            return json.load(fh)

    def save_master(self, payload: dict) -> None:
        self._write_json(self.school_path, payload)

    # ------------------------------------------------------------ 原子写
    @staticmethod
    def _write_json(path: Path, payload: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    @staticmethod
    def _read_json(path: Path) -> dict:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    # ------------------------------------------------------------ 主档访问
    def course(self, course_id: str) -> CourseFile:
        raw = self.load_master()["courses"][course_id]
        reqs = {LeadScope(k): _requirement_from_dict(v)
                for k, v in raw["requirements"].items()}
        return CourseFile(course_id=raw["course_id"], title=raw["title"],
                          venue_kind=raw["venue_kind"], requirements=reqs)

    def teacher(self, teacher_id: str) -> Teacher:
        return _teacher_from_dict(self.load_master()["teachers"][teacher_id])

    def student(self, student_id: str) -> dict:
        return self.load_master()["students"][student_id]

    def all_students(self) -> dict:
        return self.load_master()["students"]

    def endorsement(self, endorsement_id: str) -> Endorsement:
        for raw in self.load_master()["endorsements"]:
            if raw["endorsement_id"] == endorsement_id:
                return Endorsement(**raw)
        raise WorkspaceError(f"签注不存在：{endorsement_id}")

    def slot(self, slot_id: str) -> TeacherSlot:
        for raw in self.load_master()["slots"]:
            if raw["slot_id"] == slot_id:
                return _slot_from_dict(raw)
        raise WorkspaceError(f"教师时段不存在：{slot_id}")

    def all_slots(self) -> list[TeacherSlot]:
        return [_slot_from_dict(r) for r in self.load_master()["slots"]]

    def update_slot(self, slot: TeacherSlot) -> None:
        master = self.load_master()
        for i, raw in enumerate(master["slots"]):
            if raw["slot_id"] == slot.slot_id:
                master["slots"][i] = asdict(slot)
                master["slots"][i]["status"] = slot.status.value
                break
        else:
            raise WorkspaceError(f"教师时段不存在：{slot.slot_id}")
        self.save_master(master)

    def add_qualification(self, student_id: str, qual: Qualification) -> None:
        master = self.load_master()
        student = master["students"][student_id]
        student.setdefault("qualifications", []).append(asdict(qual))
        self.save_master(master)

    def set_app_status(self, app_id: str, status: str) -> None:
        path = self.apps_dir / f"{app_id}.json"
        raw = self._read_json(path)
        raw["status"] = status
        self._write_json(path, raw)

    def append_review(self, app_id: str, decision: Decision) -> None:
        path = self.apps_dir / f"{app_id}.json"
        raw = self._read_json(path)
        raw.setdefault("reviews", []).append(decision.to_dict())
        self._write_json(path, raw)

    # ------------------------------------------------------------ 资格保留
    def save_hold(self, app_id: str, hold: dict) -> Path:
        path = self.root / HOLDS_DIR / f"HOLD-{app_id}.json"
        self._write_json(path, hold)
        return path

    def get_hold(self, app_id: str) -> dict | None:
        path = self.root / HOLDS_DIR / f"HOLD-{app_id}.json"
        return self._read_json(path) if path.exists() else None

    # ------------------------------------------------------------ 申请
    def save_application(self, app: Application) -> None:
        self._write_json(self.apps_dir / f"{app.app_id}.json", app.to_dict())

    def get_application(self, app_id: str) -> Application:
        raw = self._read_json(self.apps_dir / f"{app_id}.json")
        return _app_from_dict(raw)

    def list_applications(self) -> list[Application]:
        if not self.apps_dir.exists():
            return []
        apps = [_app_from_dict(self._read_json(p))
                for p in sorted(self.apps_dir.glob("APP-*.json"))]
        apps.sort(key=lambda a: a.app_id)
        return apps

    # ------------------------------------------------------------ 课堂
    def save_class(self, session: ClassSession) -> None:
        self._write_json(self.classes_dir / f"{session.class_id}.json",
                         session.to_dict())

    def get_class(self, class_id: str) -> ClassSession:
        return _class_from_dict(
            self._read_json(self.classes_dir / f"{class_id}.json"))

    def list_classes(self) -> list[ClassSession]:
        if not self.classes_dir.exists():
            return []
        sessions = [_class_from_dict(self._read_json(p))
                    for p in sorted(self.classes_dir.glob("CLS-*.json"))]
        sessions.sort(key=lambda c: (c.day, c.class_id))
        return sessions

    def class_exists(self, class_id: str) -> bool:
        return (self.classes_dir / f"{class_id}.json").exists()

    # ------------------------------------------------------------ 完成记录
    def save_completion(self, record: CompletionRecord) -> None:
        self._write_json(self.completions_dir / f"{record.record_id}.json",
                         record.to_dict())

    def list_completions(self, student_id: str | None = None
                         ) -> list[CompletionRecord]:
        if not self.completions_dir.exists():
            return []
        out = [_completion_from_dict(self._read_json(p))
               for p in sorted(self.completions_dir.glob("CMP-*.json"))]
        if student_id:
            out = [r for r in out if r.student_id == student_id]
        out.sort(key=lambda r: (r.completed_on, r.record_id))
        return out

    # ------------------------------------------------------------ 出席册
    def save_attendance_roster(self, roster: dict) -> Path:
        path = self.attendance_dir / f"{roster['roster_id']}.json"
        self._write_json(path, roster)
        return path

    def list_attendance_rosters(self) -> list[dict]:
        if not self.attendance_dir.exists():
            return []
        return [self._read_json(p)
                for p in sorted(self.attendance_dir.glob("ATT-*.json"))]


# ---------------------------------------------------------------- 反序列化
def _requirement_from_dict(raw: dict):
    from .model import CourseRequirement
    return CourseRequirement(
        scope=LeadScope(raw["scope"]), course_id=raw["course_id"],
        required_qual_kind=raw.get("required_qual_kind"),
        required_auth_kinds=tuple(raw.get("required_auth_kinds", ())),
        require_scope_signoff=raw.get("require_scope_signoff", False),
        evidence_min_net_km=raw.get("evidence_min_net_km", 0),
        evidence_must_cover_signoff=raw.get(
            "evidence_must_cover_signoff", False),
        require_same_platform_teacher=raw.get(
            "require_same_platform_teacher", False),
        require_reviewer_countersign=raw.get(
            "require_reviewer_countersign", False),
        grants_qual_kind=raw.get("grants_qual_kind"),
        grant_valid_days=raw.get("grant_valid_days"))


def _qual_from_dict(raw: dict) -> Qualification:
    return Qualification(**raw)


def _auth_from_dict(raw: dict) -> Authorization:
    return Authorization(**raw)


def _signoff_from_dict(raw: dict) -> ScopeSignOff:
    return ScopeSignOff(**raw)


def _teacher_from_dict(raw: dict) -> Teacher:
    return Teacher(
        teacher_id=raw["teacher_id"], name=raw["name"],
        qual=_qual_from_dict(raw["qual"]),
        reviewer_roles=tuple(raw.get("reviewer_roles", ())),
        absent_from=raw.get("absent_from"))


def _slot_from_dict(raw: dict) -> TeacherSlot:
    return TeacherSlot(
        slot_id=raw["slot_id"], start=raw["start"], end=raw["end"],
        room=raw["room"], teacher_id=raw["teacher_id"],
        status=SlotStatus(raw.get("status", "open")),
        consumed_by=raw.get("consumed_by"))


def _app_from_dict(raw: dict) -> Application:
    return Application(
        app_id=raw["app_id"], student_id=raw["student_id"],
        course_id=raw["course_id"],
        requested_scope=LeadScope(raw["requested_scope"]),
        target_slot_id=raw.get("target_slot_id"),
        endorsement_id=raw["endorsement_id"],
        submitted_by=raw["submitted_by"], submitted_at=raw["submitted_at"],
        documents=tuple(raw.get("documents", ())),
        status=AppStatus(raw.get("status", "complete")),
        note=raw.get("note", ""))


def _completion_from_dict(raw: dict) -> CompletionRecord:
    return CompletionRecord(**raw)


def _class_from_dict(raw: dict) -> ClassSession:
    return ClassSession(
        class_id=raw["class_id"], course_id=raw["course_id"],
        slot_id=raw["slot_id"], day=raw["day"], room=raw["room"],
        origin=ClassOrigin(raw["origin"]), leader_id=raw["leader_id"],
        leader_role=raw["leader_role"],
        lead_scope=LeadScope(raw["lead_scope"]), path=raw["path"],
        teacher_id=raw.get("teacher_id"), reviewer_id=raw.get("reviewer_id"),
        countersign_ref=raw.get("countersign_ref"),
        app_ids=tuple(raw.get("app_ids", ())),
        student_ids=tuple(raw.get("student_ids", ())),
        opened_by=raw["opened_by"], opened_at=raw["opened_at"],
        evidence_refs=tuple(raw.get("evidence_refs", ())),
        status=raw.get("status", "opened"),
        completed_at=raw.get("completed_at"),
        completions=[_completion_from_dict(c)
                     for c in raw.get("completions", [])],
        immutable=raw.get("immutable", False), note=raw.get("note", ""))
