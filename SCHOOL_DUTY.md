# 飞行教室值班与领台资格审核（flightschool）

`carbonchain` 仓库的虚构航程报告是这套飞行教室的**证据源**：飞行教室用仓库
已签出的报告核学员的带飞/实航经历，而学员在本课只操作桌面模拟器——模拟器
时长不充当实航经历。本包是 carbonchain 的消费方，新增一个业务入口
`python -m flightschool.cli`（根目录 `duty.py` 等价），覆盖：

- 验收人经新入口递交两名学员的**接班申请**；
- 值班表按「归集站在效区间 + 出证方已签证据 + 课程档 + 登记在效校内资格
  + 本堂教师/复核人到席」逐项审核；
- **实际开课**（同台监护 / 核换签两种做法）、结课并保存学员完成课程的
  可回查记录、查询开过的课；
- 报告族出新版本后，旧签注引用的原版本仍按原编号永久回查。

题面验收脚本：`python3 baseline_checks/duty_roster_check.py`（45 项逐项
断言，退出码 0 即全部通过）；可执行测试：`python3 -m unittest discover -s tests`
（carbonchain 21 项 + flightschool 22 项）。

## 场景凭据（审核日 2026-12-06）

| 主体 | 现有凭据 | 申请 |
| --- | --- | --- |
| STU-001 林骁（第一名） | 本站副手资格 `Q-DEP-LX`（2026-09-01→2027-09-01，登记在效）；签注 `END-LX-001` 引用 `RPT-0001-001`（本站航程 0–80 与 60–100 合报，重叠 20km 只计一次，净 **100km**；90–95 维修片排除 5km） | 在 `SLOT-2026-12-07-AM` 按 **deputy-supervised（同台监护）** 领实训 |
| STU-002 周越（第二名） | 本站教案授权 `AUTH-LP-ZY`、设施授权 `AUTH-FAC-ZY`（均至 2027-06-30）；跨站范围签认 `SCOPE-ZY-CROSS`（族 `RPT-0002`，0–120km，2026-11-28 签）；旧签注 `END-ZY-001` 引用 `RPT-0002-001`（仅 X 站腿，原版本 **60km**） | 按 **independent-cross-countersign（核换签独立领台）** |
| TCH-01 陆衡 | 校内模拟带训指导资格 `IQ-TCH-01`（至 2027-08-31）+ 跨站换签复核人角色；是 12-07 时段**唯一在槽教师**，兼任本堂带飞教师与 S2 的复核人 | 同台监护 S1 / 到席核换签 S2 |
| TCH-02 苏敏 | 有指导资格但无复核角色、不排在相关时段 | 不参与本示例 |

档案中「多出的一段合规航程」是跨站 Y 腿 `P00005`（60–120，2026-11-25
生效）：审核日归集站 `active_pieces` 重算并集为 **120km**，但 11-20 签出的
旧报告 `RPT-0002-001` 只证明 60km。

## 关键规则如何落地

1. **两条证据来源分开用**（`flightschool/evidence.py`）
   - `BlockStore.active_pieces(flight, as_of)` + `CollectionStation.compute`
     给在效区间净里程、重叠争议与维修排除（源头能算多少）；
   - 只有 `Certifier.submit_merge` 实际签出并落盘 `reports/` 的报告才算
     「可用的新证」；延办只是 `requests/RQ-*.json` 结论。学校不自行造报告，
     `issue-evidence` 子命令只是委托仓库出证方。
2. **新证门控**：跨站换签要求报告族内截至审核日**最新已签版本**覆盖签认
   闭区间 0–120。首审时 `RPT-0002-002` 尚不存在 → 即使站算已是 120，
   结论仍是阻断码 `new-cert-not-issued`，不开 `independent-lead`。经仓库
   签出 `RPT-0002-002`（120km）后才放行。若再把航程依据更正为 60–110 并
   签 `RPT-0002-003`（110km），则阻断 `new-version-does-not-prove-scope`。
3. **版本族回查**：报告按航班归族（`RPT-0001`/`RPT-0002`），新版本
   `supersedes_report` 指向前版；旧报告文件不可变，`trace RPT-0002-001`
   永远返回 60km（`baseline_checks/family.py` 的 80/100 不变量在本场景
   同样被断言）。
4. **合报重叠只算一次、维修排除**：HOME 航段甲 0–80 + 乙 60–100 → 净
   100，60–80 共 20km 登记 `UpstreamDispute(resolution=union-counted-once)`；
   维修片 90–95 只进 `excluded`。
5. **学校侧另核领台范围**（`flightschool/roster.py`）：课程档
   `CRS-SIM-2412` 为每个范围声明所需资格种类/授权/签认/教师条件；审核逐项
   产出 `CheckItem` 与稳定阻断码
   （`student-qualification-missing-or-expired`、
   `student-auth-facility-missing-or-expired`、
   `cross-scope-signoff-missing`、`teacher-qualification-invalid`、
   `teacher-absent`、`same-platform-teacher-missing`、`reviewer-unavailable`、
   `slot-exhausted` 等）。
6. **两种合法做法与排班裁决**：一个时段一堂课一个领台。`plan_slot` 的选择
   策略（`choose_leader`）优先选**凭据链已闭环、只需同台监护**的既有副手
   路径——本堂 `CLS-20261207-01` 由 **STU-001 实际领台**，TCH-01 同台
   监护；需要核换签的 STU-002 进入资格保留，排到下一空闲时段
   `SLOT-2026-12-14-AM`。
7. **替候选人留资格多久**（`RosterAdjudicator.build_hold`）：保留期 =
   `min(审核日 + 14 天（两个周值班周期）, 候选人教案/设施授权与复核教师
   资格的最早失效日)`。本示例凭据有效期都在 2027 年，故保留至
   **2026-12-20**，覆盖 12-14 复核槽；超期再开换签课返回
   `qualification-hold-expired`（测试 test_14）。
8. **耗尽教师时段防重排**：开课成功即把 `TeacherSlot.status` 置
   `consumed` 并记 `consumed_by=课堂号`（`classes.py`）。任何入口再向该
   槽开课都在审核前被 `slot-exhausted` 拒绝（CLI 退出码 4）；被拒尝试不
   产生课堂、不签资格。12-14 是**另一个时段**，TCH-01 可在该新时段继续
   当复核人——耗尽的是具体时段，不是教师这个人的全部排班。
9. **核换签即签新资格**：countersign 路径要求 `--reviewer-present` 且槽位
   教师具复核角色、资格在效当天到席；开课时落 `CS-<课堂号>` 换签记录，
   并向学员主档追加 `Q-INDEP-STU-002`（independent-lead，上课日起 365 天），
   申请置 `converted`。
10. **完成记录可回查**：结课为每名在册学员写 `completions/CMP-<课堂>-<学员>.json`
    （实际领台人、角色、路径、报告版本链、换签号、课后资格），课堂 JSON
    内嵌同份记录；`records --student` 可按学员回查。
11. **上堂课照原身份记**：`ATT-2026-1129` 出席册（已发学校）原样导入为
    `CLS-20261129-01`，`origin=sent-attendance`、`immutable=true`，领台
    身份保持当时的 `TCH-01（带飞教师）`；系统不提供改写入口，后续教师
    条件变异在独立副本上进行，不触碰主示例。

## 新入口命令

```bash
# 造数（默认清空重建 var/duty-demo：仓库区块+两条旧报告+学校主档+出席册）
python3 duty.py init --root var/duty-demo

# 验收人递两名学员的接班申请
python3 duty.py apply --root var/duty-demo --student STU-001 \
  --scope deputy-supervised --slot SLOT-2026-12-07-AM \
  --endorsement END-LX-001 --by INSPECTOR-01 --at 2026-12-06T09:05:00
python3 duty.py apply --root var/duty-demo --student STU-002 \
  --scope independent-cross-countersign --slot SLOT-2026-12-07-AM \
  --endorsement END-ZY-001 --by INSPECTOR-01 --at 2026-12-06T09:06:00

# 值班表逐项审核（人类可读表；--json 给机器结论，同时把结论追加进申请档案）
python3 duty.py roster --root var/duty-demo --on-day 2026-12-06

# 新证未签时第二名被阻断；经仓库出证方签新版
python3 duty.py issue-evidence --root var/duty-demo \
  --flight VX-2412-CROSS --date 2026-12-06
python3 duty.py trace --root var/duty-demo --ref RPT-0002-001   # 仍 60km
python3 duty.py trace --root var/duty-demo --ref RPT-0002-002   # 120km

# 本堂：第一名同台监护领台
python3 duty.py open --root var/duty-demo --class CLS-20261207-01 \
  --slot SLOT-2026-12-07-AM --leader STU-001 \
  --mode same-platform-guardian --app APP-20261206-001 \
  --students STU-001,STU-002 --at 2026-12-07T08:55:00
python3 duty.py complete --root var/duty-demo --class CLS-20261207-01

# 下一堂：第二名在 12-14 新时段核换签独立领台
python3 duty.py open --root var/duty-demo --class CLS-20261214-01 \
  --slot SLOT-2026-12-14-AM --leader STU-002 \
  --mode verification-countersign --app APP-20261206-002 \
  --students STU-001,STU-002 --reviewer-present --at 2026-12-14T08:55:00
python3 duty.py complete --root var/duty-demo --class CLS-20261214-01 --on-day 2026-12-14

# 查开过的课 / 单课详情 / 学员完成记录
python3 duty.py classes --root var/duty-demo
python3 duty.py class --root var/duty-demo --id CLS-20261129-01
python3 duty.py records --root var/duty-demo --student STU-002
```

业务门控拒绝时 CLI 输出 `{"error": "<code>", ...}` 并以退出码 4 结束；
编号不存在为 3；延办（如出证门控不过）为 2。

## 核验与测试

```bash
python3 baseline_checks/family.py            # 起点短测：旧 80 / 新 100
python3 baseline_checks/duty_roster_check.py # 值班表 45 项逐项核示例（含三变异）
python3 -m unittest discover -s tests -v      # 全部 43 项（21 carbonchain + 22 flightschool）
```

`duty_roster_check.py` 的变异实验各自使用独立临时工作区：

- **改一次真实航程依据**：追加 `supersedes=P00005` 的更正片（60–110，
  2026-12-06 生效）→ `RPT-0002-003=110`，S2 被
  `new-version-does-not-prove-scope` 阻断、开课被拒；60/120/110 三版
  原值都可回查；S1 路径不受影响。
- **单独改一次教师条件**：把 `IQ-TCH-01.valid_to` 改为 2026-12-05 →
  S1 缺同台监护教师、S2 缺复核人，两条路径同时关闭，课开不成且时段不
  被消耗。
- **单独改一次设施条件**：撤回 `AUTH-FAC-ZY` → 仅 S2 被
  `student-auth-facility-missing-or-expired` 阻断，S1 仍可领。

## 目录

| 文件 | 职责 |
| --- | --- |
| `flightschool/model.py` | 枚举与不可变/领域数据结构（资格、授权、签认、签注、时段、申请、课堂、完成记录、Decision/Hold） |
| `flightschool/evidence.py` | carbonchain 桥：原编号回查、报告族版本、在效区间重算、委托签新证、范围覆盖判定 |
| `flightschool/workspace.py` | 工作区布局与原子 JSON 落盘（主档/申请/课堂/完成记录/保留/出席册） |
| `flightschool/roster.py` | 受理校验、四层逐项审核、保留期推导、值班表编排与领台选择 |
| `flightschool/classes.py` | 开课门控、时段消耗、核换签签资格、结课写完成记录 |
| `flightschool/scenario.py` | 题面主场景造数（仓库五段航程 + 两条旧报告 + 学校主档 + 上堂课出席册） |
| `flightschool/cli.py` / `duty.py` | 新业务入口（init/apply/roster/audit/issue-evidence/open/complete/classes/class/records/trace） |
| `tests/test_flightschool.py` | 22 项验收测试 |
| `baseline_checks/duty_roster_check.py` | 从值班表逐项核示例的 45 项脚本 |
