"""An issued flight certificate retains its original public total."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carbonchain import Certifier
from carbonchain.bootstrap import AIRPORT, D_CORRECTED, D_RESTORED, FLIGHT, build_calculation_demo
from carbonchain.station import TRUSTEE_MODE


def run():
    with TemporaryDirectory() as scratch:
        build_calculation_demo(scratch)
        certifier = Certifier(scratch)
        first = certifier.submit_merge(flight=FLIGHT, airport_id=AIRPORT,
                                       request_date=D_CORRECTED, mode=TRUSTEE_MODE)
        later = certifier.submit_merge(flight=FLIGHT, airport_id=AIRPORT,
                                       request_date=D_RESTORED, mode=TRUSTEE_MODE)
        assert first.family == later.family and later.supersedes_report == first.report_id
        reopened = Certifier(scratch)
        assert reopened.query(first.report_id, requester=AIRPORT)["public"]["net_km"] == 80
        assert reopened.query(later.report_id, requester=AIRPORT)["public"]["net_km"] == 100
        print("重新开启出证服务：同一报告族的旧编号仍为 80 公里，新编号为 100 公里。")


if __name__ == "__main__":
    run()
