#!/usr/bin/env python3
"""飞行教室值班新入口的根级便捷脚本：等价于 `python -m flightschool.cli`。

例：python3 duty.py roster --root var/demo
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flightschool.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
