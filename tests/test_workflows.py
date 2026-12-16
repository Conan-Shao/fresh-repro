""".github/workflows/：CI 和 3.2 挖 PR 的工作流。在 GitHub 上才跑得起来，这里只查写法上的约定。"""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def _load(name: str) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text())
    # YAML 1.1 把 on 读成 True
    data["on"] = data.pop(True, data.get("on"))
    return data


def _steps(workflow: dict) -> list[dict]:
    return [step for job in workflow["jobs"].values() for step in job["steps"]]


@pytest.mark.parametrize("name", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_inputs_never_reach_a_shell_directly(name):
    # 页面上填的参数经环境变量传进去，不拼进 run（否则能注入命令）
    for step in _steps(_load(name)):
        run = step.get("run", "")
        assert "${{ inputs." not in run and "${{ github.event" not in run, step.get("name")


@pytest.mark.parametrize("name", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_tools_are_pinned_like_ci(name):
    uv = [s for s in _steps(_load(name)) if s.get("uses", "").startswith("astral-sh/setup-uv")]
    assert uv and all(s["with"]["version"] == "0.11.32" for s in uv)
    assert any(s.get("run") == "uv sync --locked" for s in _steps(_load(name)))


def test_mining_is_manual_with_a_time_window():
    wf = _load("mine-prs.yml")
    inputs = wf["on"]["workflow_dispatch"]["inputs"]
    assert set(wf["on"]) == {"workflow_dispatch"}
    assert inputs["since"]["required"] is True
    assert inputs["since"]["default"] == "2026-10-17"  # 1.4 定的时间窗起点
    assert inputs["until"]["required"] is False and inputs["repos"]["required"] is False
    # 只要往结果分支推的权限
    assert wf["permissions"] == {"contents": "write"}
    assert wf["concurrency"]["cancel-in-progress"] is False


def test_mining_uses_the_secret_token_and_stops_before_the_job_limit():
    wf = _load("mine-prs.yml")
    (job,) = wf["jobs"].values()
    (mine,) = [s for s in job["steps"] if "scripts/mine_prs.py" in s.get("run", "")]
    assert mine["env"]["GITHUB_TOKEN"] == "${{ secrets.MINING_TOKEN || github.token }}"
    assert mine["env"]["SINCE"] == "${{ inputs.since }}"
    # 挖 PR 和拉详情共用一个截止时间，到点先停下来保存结果；job 自己的时限要留出推结果的时间
    # （GitHub 托管的机器最多 360 分钟）
    (deadline,) = [s for s in job["steps"] if "DEADLINE=" in s.get("run", "")]
    (minutes,) = map(int, re.findall(r"\+ (\d+) \* 60", deadline["run"]))
    assert minutes + 15 <= job["timeout-minutes"] <= 360
    assert job["steps"].index(deadline) < job["steps"].index(mine)
    assert 'timeout --signal=INT "$(( DEADLINE - $(date +%s) ))s"' in mine["run"]
    assert '--out "$DIR/candidates.jsonl"' in mine["run"]
    assert '--rejected "$DIR/rejected.jsonl"' in mine["run"]
    assert '--max-src-files "$MAX_SRC_FILES"' in mine["run"]


def test_mining_results_go_to_their_own_branch_even_after_a_failure():
    wf = _load("mine-prs.yml")
    (job,) = wf["jobs"].values()
    (push,) = [s for s in job["steps"] if "git push" in s.get("run", "")]
    assert push["if"] == "${{ !cancelled() }}"
    # 挖之前就失败了、或者挖失败又一条结果都没有：不推，免得拿空文件盖掉已有的结果
    assert push["env"]["MINE_OUTCOME"] == "${{ steps.mine.outcome }}"
    assert (
        '[ ! -f "$DIR/window.json" ]' in push["run"]
        and '"$MINE_OUTCOME" != "success"' in push["run"]
    )
    assert wf["env"]["RESULTS_BRANCH"] == "data/mining"
    assert 'HEAD:"refs/heads/$RESULTS_BRANCH"' in push["run"]
    assert "main" not in push["run"]


def test_fetch_for_3_3_runs_after_mining_within_the_same_deadline():
    wf = _load("mine-prs.yml")
    (job,) = wf["jobs"].values()
    steps = job["steps"]
    (mine,) = [s for s in steps if "scripts/mine_prs.py" in s.get("run", "")]
    (fetch,) = [s for s in steps if "scripts/screen_candidates.py fetch" in s.get("run", "")]
    (push,) = [s for s in steps if "git push" in s.get("run", "")]
    assert steps.index(mine) < steps.index(fetch) < steps.index(push)
    assert fetch["env"]["GITHUB_TOKEN"] == "${{ secrets.MINING_TOKEN || github.token }}"
    assert 'fetch "$DIR/candidates.jsonl" --dir "$DIR/screening"' in fetch["run"]
    assert 'timeout --signal=INT "$(( DEADLINE - $(date +%s) ))s"' in fetch["run"]
    # 挖失败了也拉：已经挖到的候选照样有用；只有没跑到挖那一步时不拉
    assert fetch["if"] == "${{ !cancelled() && steps.mine.outcome != 'skipped' }}"
    # 续跑时拉过的详情也接着用，不重新拉
    (resume,) = [s for s in steps if "previous-window.json" in s.get("run", "")]
    assert 'git checkout FETCH_HEAD -- "$DIR"' in resume["run"]


# --- 9.10：源码文件上限、结果目录 ------------------------------------------------------------


def _resume_step() -> dict:
    (job,) = _load("mine-prs.yml")["jobs"].values()
    (resume,) = [s for s in job["steps"] if "previous-window.json" in s.get("run", "")]
    return resume


def test_mining_inputs_default_to_v0_1():
    wf = _load("mine-prs.yml")
    inputs = wf["on"]["workflow_dispatch"]["inputs"]
    assert inputs["max_src_files"]["default"] == "3" and inputs["dir"]["default"] == "mining"
    assert inputs["max_src_files"]["required"] is False and inputs["dir"]["required"] is False
    # 经环境变量进 shell（test_inputs_never_reach_a_shell_directly）
    assert wf["env"]["DIR"] == "${{ inputs.dir }}"
    assert wf["env"]["MAX_SRC_FILES"] == "${{ inputs.max_src_files }}"
    (job,) = wf["jobs"].values()
    (push,) = [s for s in job["steps"] if "git push" in s.get("run", "")]
    # 只换掉这一个目录，别的目录（v0.1 的 mining/）不动
    assert 'rm -rf "${results:?}/$DIR"' in push["run"] and 'git add -A "$DIR"' in push["run"]


def _check_inputs(env: dict[str, str]) -> int:
    import subprocess

    run = _resume_step()["run"]
    checks = run[: run.index("# 时间窗")]
    return subprocess.run(["bash", "-c", checks], env=env, capture_output=True).returncode


@pytest.mark.parametrize(
    ("dir_", "limit", "ok"),
    [
        ("mining", "3", True),
        ("mining-v0.2", "6", True),
        ("../mining", "3", False),
        ("/tmp/x", "3", False),
        ("a b", "3", False),
        ("", "3", False),
        ("mining", "", False),
        ("mining", "6; rm -rf /", False),
    ],
)
def test_mining_inputs_are_checked_before_use(dir_, limit, ok):
    assert (_check_inputs({"DIR": dir_, "MAX_SRC_FILES": limit}) == 0) is ok


def _same_window(previous: dict, since: str, until: str, limit: str) -> bool:
    import json
    import subprocess

    run = _resume_step()["run"]
    (window,) = re.findall(r"window='(.+)'\n", run)
    (compare,) = re.findall(r"python3 -c '(import json, os, sys; w = .+?)' ", run)
    env = {"SINCE": since, "UNTIL": until, "MAX_SRC_FILES": limit}
    current = subprocess.run(
        ["python3", "-c", window], env=env, capture_output=True, text=True, check=True
    ).stdout
    with __import__("tempfile").NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(previous, f)
    return subprocess.run(["python3", "-c", compare, f.name, current]).returncode == 0


def test_mining_resumes_only_with_the_same_window_and_limit():
    old = {"since": "2026-10-17", "until": ""}  # v0.1 的 window.json 没写上限：按 3 算
    assert _same_window(old, "2026-10-17", "", "3")
    assert not _same_window(old, "2026-10-17", "", "6")
    new = {"since": "2026-10-17", "until": "2026-12-15", "max_src_files": 6}
    assert _same_window(new, "2026-10-17", "2026-12-15", "6")
    assert not _same_window(new, "2026-10-17", "2026-12-15", "3")
    assert not _same_window(new, "2026-10-17", "", "6")


def test_ci_only_reads():
    assert _load("ci.yml")["permissions"] == {"contents": "read"}


# --- CI 省分钟数（私有仓库的 Actions 按分钟算钱）------------------------------------


def test_ci_runs_on_pull_requests_and_by_hand_but_not_again_on_main():
    # PR 上已经测过合进 main 以后的代码（GitHub 测的是 PR 和 main 的合并结果），合进 main 时
    # 不再跑一遍；要在 main 上跑就手动触发
    wf = _load("ci.yml")
    assert set(wf["on"]) == {"pull_request", "workflow_dispatch"}
    assert wf["concurrency"]["cancel-in-progress"] is True  # 同一个 PR 新推一次，旧的那次停掉


def test_ci_runs_the_tests_in_parallel_with_a_pinned_plugin():
    wf = _load("ci.yml")
    (job,) = wf["jobs"].values()
    (tests,) = [s for s in job["steps"] if "pytest" in s.get("run", "")]
    # pytest-xdist 只在 CI 里临时装（uv run --with，不进 uv.lock），版本钉死；本地照样 uv run pytest
    assert re.search(r"uv run --with pytest-xdist==\d+\.\d+\.\d+ pytest -q -n auto\b", tests["run"])
    assert job["timeout-minutes"] <= 15
