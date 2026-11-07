"""3.1 的系统扫描：按条件拉出全部候选仓库，再逐个数时间窗内关联了 issue 的已合并 PR。

只用 GitHub 搜索（要登录过的 gh），不调模型。搜索每分钟限 30 次，每次请求间隔 2.1 秒；
2600 个仓库要一个半小时左右。两步都可以中断后接着跑。

    python scripts/scan_repos.py repos --out scan-repos.json
    python scripts/scan_repos.py count scan-repos.json --since 2026-09-01 --out scan-counts.tsv

第一步的条件：Python、MIT / BSD-3 / BSD-2 / Apache-2.0、星数超过 --min-stars、
--pushed-since 之后有推送、没归档、不是 fork。每个搜索最多返回 1000 个，所以按星数切段。
第二步先排除说明里明显不是代码库的（教程、资源清单、论文复现、ComfyUI 和 Home Assistant 插件等）。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

LICENSES = ("mit", "bsd-3-clause", "bsd-2-clause", "apache-2.0")
BANDS = ((1001, 1300), (1301, 1700), (1701, 2300), (2301, 3500), (3501, 6000), (6001, 12000),
         (12001, 10**7))  # fmt: skip
NOT_A_LIBRARY = re.compile(
    r"awesome|tutorial|course|cheat ?sheet|interview|leetcode|curated|\blist of\b|\bbook\b|"
    r"notebooks?\b|official implementation|pytorch implementation|\bpaper\b|comfyui|"
    r"home[- ]assistant|custom[_ ]component|\bhacs\b|learning resources|roadmap|100 days|"
    r"study notes",
    re.I,
)
PAUSE = 2.1


def gh_search(kind: str, query: str, **params: str) -> dict | None:
    args = ["gh", "api", "-X", "GET", f"search/{kind}", "-f", f"q={query}"]
    for key, value in params.items():
        args += ["-f", f"{key}={value}"]
    for _ in range(3):
        done = subprocess.run(args, capture_output=True, text=True)
        time.sleep(PAUSE)
        if done.returncode == 0:
            return json.loads(done.stdout)
        time.sleep(30)  # 多半是限流，多等一会
    print(f"failed: {query}: {done.stderr.strip()[:200]}", file=sys.stderr)
    return None


def repos(args: argparse.Namespace) -> None:
    seen: dict[str, dict] = {}
    for lic in LICENSES:
        for lo, hi in BANDS:
            lo = max(lo, args.min_stars + 1)
            if lo > hi:
                continue
            q = (f"language:python stars:{lo}..{hi} pushed:>={args.pushed_since} archived:false "
                 f"fork:false license:{lic}")  # fmt: skip
            page = 1
            while True:
                data = gh_search("repositories", q, per_page="100", page=str(page))
                if data is None:
                    break
                for it in data["items"]:
                    seen[it["full_name"]] = {
                        "repo": it["full_name"],
                        "license": (it.get("license") or {}).get("spdx_id"),
                        "stars": it["stargazers_count"],
                        "pushed": it["pushed_at"][:10],
                        "description": it.get("description") or "",
                        "topics": it.get("topics") or [],
                    }
                total = data["total_count"]
                if total > 1000:
                    print(f"warning: {q} has {total} results, only 1000 read", file=sys.stderr)
                if page * 100 >= min(total, 1000):
                    break
                page += 1
    rows = sorted(seen.values(), key=lambda r: -r["stars"])
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=0))
    print(f"{len(rows)} repos -> {args.out}", file=sys.stderr)


def count(args: argparse.Namespace) -> None:
    rows = json.loads(args.repos.read_text())
    kept = [
        r for r in rows if not NOT_A_LIBRARY.search(r["description"] + " " + " ".join(r["topics"]))
    ]
    done = set()
    if args.out.exists():
        done = {line.split("\t")[0] for line in args.out.read_text().splitlines()[1:]}
    else:
        args.out.write_text("repo\tlicense\tstars\tlinked\n")
    print(f"{len(rows)} repos, {len(kept)} kept, {len(done)} already counted", file=sys.stderr)
    with args.out.open("a") as f:
        for r in kept:
            if r["repo"] in done:
                continue
            q = f"repo:{r['repo']} is:pr is:merged merged:>={args.since} linked:issue"
            data = gh_search("issues", q, per_page="1")
            n = "ERR" if data is None else str(data["total_count"])
            f.write(f"{r['repo']}\t{r['license']}\t{r['stars']}\t{n}\n")
            f.flush()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("repos", help="第一步：拉出全部候选仓库")
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--min-stars", type=int, default=1000)
    a.add_argument("--pushed-since", default="2026-10-07")
    b = sub.add_parser("count", help="第二步：数关联了 issue 的已合并 PR（可接着跑）")
    b.add_argument("repos", type=Path)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--since", default="2026-09-01")
    args = parser.parse_args(argv)
    repos(args) if args.command == "repos" else count(args)


if __name__ == "__main__":
    main()
