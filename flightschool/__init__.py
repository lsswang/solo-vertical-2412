"""飞行教室值班与领台资格审核（carbonchain 报告的消费方）。

新入口：`python -m flightschool.cli`
- init             从零造一个完整飞行教室工作区（含仓库旧报告与出席册）
- apply            验收人递交学员接班申请
- audit / roster   逐项审核申请并输出值班表
- issue-evidence   经仓库出证方签新航程报告（委托 carbonchain）
- open             实际开课（同台监护 / 核换签两种做法，含时段消耗）
- complete         结课并保存学员完成课程的可回查记录
- classes / class  查开过的课
- records          查学员完成记录
- trace            经新入口按原编号回查仓库报告（旧签注版本）
"""

from .model import (
    AppStatus,
    Application,
    ClassOrigin,
    ClassSession,
    CompletionRecord,
    CourseFile,
    Decision,
    Endorsement,
    HoldSpec,
    LeadScope,
    Qualification,
    ScopeSignOff,
    SlotStatus,
    Teacher,
    TeacherSlot,
)
from .workspace import SchoolWorkspace, WorkspaceError
from .evidence import EvidenceService, EvidenceAssessment, ReportTrace
from .roster import (
    RosterAdjudicator,
    RosterGateError,
    PATH_GUARDIAN,
    PATH_COUNTERSIGN,
    choose_leader,
)
from .classes import ClassService
from .scenario import build_school_demo

__all__ = [
    "AppStatus", "Application", "ClassOrigin", "ClassSession",
    "CompletionRecord", "CourseFile", "Decision", "Endorsement",
    "HoldSpec", "LeadScope", "Qualification", "ScopeSignOff",
    "SlotStatus", "Teacher", "TeacherSlot",
    "SchoolWorkspace", "WorkspaceError",
    "EvidenceService", "EvidenceAssessment", "ReportTrace",
    "RosterAdjudicator", "RosterGateError",
    "PATH_GUARDIAN", "PATH_COUNTERSIGN", "choose_leader",
    "ClassService", "build_school_demo",
]
