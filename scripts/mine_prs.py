"""从 GitHub 挖候选 PR（PLAN 任务 3.2）。实现和说明在 src/freshrepro/mining.py。

GITHUB_TOKEN=... uv run python scripts/mine_prs.py --since 2026-09-14 --repos-file repos.txt
"""

import sys

from freshrepro.mining import main

if __name__ == "__main__":
    sys.exit(main())
