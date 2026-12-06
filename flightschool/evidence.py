"""证据桥：把 carbonchain 仓库的报告族/在效区间接到值班审核上。

判定次序严格对应题面两条凭据来源：

1. **归集站的在效区间**：`BlockStore.active_pieces(flight, as_of)` 按生效日
   解析更正链，再由 `CollectionStation.compute` 做正式片区间并集——跨主体
   重叠只计一次，维修片永远排除。这给出「今天的源头能算出多少」。
2. **出证方给的证据**：只有 `Certifier.submit_merge` 实际签出、落盘在
   `reports/` 里的 Issuance 才算「可用的新证」；Deferral 只是延办结论。
   旧签注引用的旧版本编号经 `Certifier.query` 永久按原版本回查，原值不变。

值班资格**只认实际签出且覆盖申请范围的报告**；源头区间再漂亮，没有新证
也不开资格。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from carbonchain import BlockStore, Certifier
from carbonchain.authority import ISSUED, Deferral, Issuance
from carbonchain.station import TRUSTEE_MODE, CollectionStation

SCHOOL_AIRPORT = "SCHOOL-FC"


@dataclass(frozen=True, slots=True)
class ReportTrace:
    """一次按编号回查的结果（旧版本或新版本都用同一结构）。"""

    ref: str
    exists: bool
    view: dict = field(default_factory=dict)
    net_km: int | None = None
    covered_range: tuple[int, int] | None = None
    family: str | None = None
    version: int | None = None
    issue_date: str | None = None
    mode: str | None = None
    is_issued_report: bool = False
    deferral_reason: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceAssessment:
    """某份申请的航程证据判定。"""

    endorsement_ref: str
    flight: str
    on_day: str
    pinned: ReportTrace                 # 旧签注引用的原版本（必须永久可读）
    family: str
    latest_issued: ReportTrace | None   # 该族截至 on_day 最新已签出版本
    station_preview_net: int            # 归集站按 on_day 在效片重算的净里程
    station_preview_range: tuple[int, int]
    overlap_km: int
    maintenance_excluded_km: int
    new_cert_issued: bool               # 截至审核日是否真有更新的可用报告
    proves_applied_scope: bool          # （最新报告或原版本）是否证明申请范围
    used_ref: str | None                # 实际据以判过的报告编号
    reasons: tuple[str, ...] = ()


class EvidenceService:
    def __init__(self, warehouse_dir: str,
                 airport_id: str = SCHOOL_AIRPORT):
        self.warehouse_dir = warehouse_dir
        self.airport_id = airport_id
        self.certifier = Certifier(warehouse_dir)
        self.blocks = self.certifier.blocks
        self.station = CollectionStation()

    # ------------------------------------------------------------ 回查
    def trace(self, ref: str, *, on_day: str | None = None,
              requester: str | None = None) -> ReportTrace:
        """按原编号回查报告/请求；报告不存在时 exists=False（不抛给审核层）。"""
        requester = requester or self.airport_id
        report_path = os.path.join(self.warehouse_dir, "reports", f"{ref}.json")
        if os.path.exists(report_path):
            with open(report_path, encoding="utf-8") as fh:
                raw = json.load(fh)
            view = self.certifier.query(ref, requester=requester,
                                        on_day=on_day)
            public = raw.get("public_view", {})
            rng = tuple(public.get("covered_range_km", [0, 0]))
            return ReportTrace(
                ref=ref, exists=True, view=view,
                net_km=raw.get("net_km", public.get("net_km")),
                covered_range=(int(rng[0]), int(rng[1])),
                family=raw.get("family"), version=raw.get("version"),
                issue_date=raw.get("issue_date"), mode=raw.get("mode"),
                is_issued_report=True)
        req_path = os.path.join(self.warehouse_dir, "requests", f"{ref}.json")
        if os.path.exists(req_path):
            with open(req_path, encoding="utf-8") as fh:
                raw = json.load(fh)
            return ReportTrace(
                ref=ref, exists=True, view=raw,
                is_issued_report=False,
                deferral_reason=raw.get("reason")
                if raw.get("outcome") == "deferred" else None)
        return ReportTrace(ref=ref, exists=False)

    def family_reports(self, family: str, *, on_day: str) -> list[ReportTrace]:
        """列出报告族中 issue_date <= on_day 的全部已签版本（按版本升序）。"""
        rdir = os.path.join(self.warehouse_dir, "reports")
        out: list[ReportTrace] = []
        if not os.path.isdir(rdir):
            return out
        for name in sorted(os.listdir(rdir)):
            if not name.startswith(f"{family}-") or not name.endswith(".json"):
                continue
            trace = self.trace(name[:-5], on_day=on_day)
            if trace.is_issued_report and (trace.issue_date or "") <= on_day:
                out.append(trace)
        out.sort(key=lambda t: t.version or 0)
        return out

    def family_of_flight(self, flight: str) -> str | None:
        map_path = os.path.join(self.warehouse_dir, "families.json")
        if not os.path.exists(map_path):
            return None
        with open(map_path, encoding="utf-8") as fh:
            return json.load(fh).get(flight)

    # ------------------------------------------------------------ 归集站重算
    def station_preview(self, flight: str, on_day: str):
        """用在效片重算净区间；返回 (StationFlight)。"""
        active = self.blocks.active_pieces(flight, on_day)
        return self.station.compute(flight, on_day, active)

    # ------------------------------------------------------------ 出新证
    def issue_report(self, *, flight: str, request_date: str,
                     mode: str = TRUSTEE_MODE) -> Issuance | Deferral:
        """经出证方入口签新报告（或得到延办）。学校不自行造报告。"""
        return self.certifier.submit_merge(
            flight=flight, airport_id=self.airport_id,
            request_date=request_date, mode=mode)

    # ------------------------------------------------------------ 综合判定
    def assess(self, *, endorsement_ref: str, flight: str, on_day: str,
               required_net_km: int,
               signoff=None) -> EvidenceAssessment:
        """判定一份签注引用的经历能否算本课。

        - 旧签注原版本必须仍可按原编号回查，且其原值不被新版本改写；
        - 归集站在效区间给出重叠去重后的预览（留痕重叠/维修排除）；
        - 资格证据取「族内截至 on_day 最新已签报告」，并要求它覆盖申请
          范围（有签认范围时按签认闭区间覆盖，否则按最小净里程）。
        """
        reasons: list[str] = []
        pinned = self.trace(endorsement_ref, on_day=on_day)
        if not pinned.exists:
            return EvidenceAssessment(
                endorsement_ref=endorsement_ref, flight=flight, on_day=on_day,
                pinned=pinned, family="", latest_issued=None,
                station_preview_net=0, station_preview_range=(0, 0),
                overlap_km=0, maintenance_excluded_km=0,
                new_cert_issued=False, proves_applied_scope=False,
                used_ref=None,
                reasons=("endorsement-report-missing:"
                         f"{endorsement_ref} 原编号回查不到",))

        family = pinned.family or self.family_of_flight(flight) or ""
        preview = self.station_preview(flight, on_day)
        overlap_km = sum(d.overlap_km for d in preview.disputes)
        maint_km = sum(e.end_km - e.start_km for e in preview.excluded)

        versions = self.family_reports(family, on_day=on_day) if family else []
        latest = versions[-1] if versions else None
        # 旧签注引用的版本必须在族内且原值保持（trace 读的是不可变报告文件）
        pinned_in_family = any(t.ref == endorsement_ref for t in versions) \
            or pinned.ref == endorsement_ref
        if not pinned_in_family:
            reasons.append(f"pinned-version-not-in-family:{endorsement_ref}")

        new_cert_issued = bool(
            latest is not None and latest.ref != endorsement_ref)

        def covers(t: ReportTrace) -> bool:
            if t.net_km is None or t.covered_range is None:
                return False
            if signoff is not None:
                return signoff.covers(t.net_km, t.covered_range)
            return t.net_km >= required_net_km

        # 跨站换签：申请的是签认的完整范围，旧版本通常只证明旧段，
        # 因此必须有更新的已签报告覆盖——旧版本本身不能替新版背书。
        if signoff is not None:
            if latest is None:
                proves = False
                used = None
                reasons.append("new-cert-not-issued:报告族尚无任何已签版本")
            elif not covers(latest):
                proves = False
                used = latest.ref
                reasons.append(
                    f"new-version-does-not-prove-scope:{latest.ref} "
                    f"net={latest.net_km} range={latest.covered_range} "
                    f"signoff={signoff.start_km}-{signoff.end_km}")
            else:
                proves = True
                used = latest.ref
                if not new_cert_issued:
                    reasons.append("pinned-version-covers-signoff")
        else:
            # 普通副手带训：签注原版本证明的里程达标即可（旧证有效），
            # 若族内有更新版本则以最新已签版本复核，但不强制换新证。
            if covers(pinned):
                proves = True
                used = pinned.ref
            elif latest is not None and covers(latest):
                proves = True
                used = latest.ref
            else:
                proves = False
                used = latest.ref if latest else None
                reasons.append(
                    f"evidence-net-insufficient:need>={required_net_km} "
                    f"pinned={pinned.net_km} latest="
                    f"{latest.net_km if latest else None}")

        if new_cert_issued and latest is not None:
            reasons.append(
                f"family-version-chain:{endorsement_ref}({pinned.net_km}km) "
                f"-> {latest.ref}({latest.net_km}km)，旧版本原值保持可读")

        return EvidenceAssessment(
            endorsement_ref=endorsement_ref, flight=flight, on_day=on_day,
            pinned=pinned, family=family, latest_issued=latest,
            station_preview_net=preview.net_km,
            station_preview_range=preview.covered_range,
            overlap_km=overlap_km, maintenance_excluded_km=maint_km,
            new_cert_issued=new_cert_issued,
            proves_applied_scope=proves, used_ref=used,
            reasons=tuple(reasons))
