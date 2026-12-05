"""fixtures/ 里云主机上真模型录的轨迹（1.2、1.3，12.05 录，meta.yaml）：真的解析读得懂。

DSH 0.2.2-rc.1 三个预设和 OpenCode 1.19.5 对着 DeepSeek 真接口跑 toy-pager，在基础镜像里、
接在出网网络上。和假模型的 fixtures（meta.json，tests/test_fake_model_fixtures.py）不同，
这里的回复和用量是 DeepSeek 真给的，所以只核对读得出来、数说得通，不核对具体的数。
"""

from pathlib import Path

import pytest
import yaml

from freshrepro.agents import dsh, opencode
from freshrepro.patches import patched_paths

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
REAL = sorted(p.parent for p in FIXTURES.glob("*/*/meta.yaml"))
DSH = [d for d in REAL if d.parent.name == "dsh"]
OPENCODE = [d for d in REAL if d.parent.name == "opencode"]


def _ids(dirs: list[Path]) -> list[str]:
    return [d.name for d in dirs]


def _sessions(d: Path) -> dict[str, bytes]:
    root = d / "sessions"
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_all_four_configs_recorded() -> None:
    presets = {
        (d.parent.name, yaml.safe_load((d / "meta.yaml").read_text(encoding="utf-8"))["preset"])
        for d in REAL
    }
    expected = {("dsh", "standard"), ("dsh", "code"), ("dsh", "minimal"), ("opencode", "default")}
    assert presets >= expected


@pytest.mark.parametrize("d", REAL, ids=_ids(REAL))
def test_meta(d: Path) -> None:
    meta = yaml.safe_load((d / "meta.yaml").read_text(encoding="utf-8"))
    assert meta["model"] == "deepseek-flash"
    assert meta["exit_code"] == 0
    assert meta["task"] == "toy-pager"


@pytest.mark.parametrize("d", REAL, ids=_ids(REAL))
def test_patch_only_touches_tests(d: Path) -> None:
    paths = patched_paths((d / "patch.diff").read_text(encoding="utf-8"))
    assert paths
    assert all(p.startswith("tests/") for p in paths)


@pytest.mark.parametrize("d", DSH, ids=_ids(DSH))
def test_dsh_real_log_parses(d: Path) -> None:
    files = _sessions(d)
    parsed = dsh.parse_sessions(files)
    assert parsed.has_root
    assert parsed.turn_end == {"kind": "completed"}
    assert parsed.calls and parsed.steps == len(parsed.calls)
    assert parsed.tool_calls > 0
    # DeepSeek 的 Anthropic 接口：input_tokens 不含命中，命中另记在 cache_read_input_tokens
    assert sum(c.tokens.input_cache_hit for c in parsed.calls) > 0
    assert all(c.tokens.input_cache_miss > 0 and c.tokens.output > 0 for c in parsed.calls)
    kinds = {e.kind for e in dsh.trace(files)}
    assert {"call", "result", "text"} <= kinds


@pytest.mark.parametrize("d", OPENCODE, ids=_ids(OPENCODE))
def test_opencode_real_db_parses(d: Path) -> None:
    rows = opencode.read_db((d / "opencode.db").read_bytes())
    parsed = opencode.parse(rows)
    assert parsed.has_root
    assert parsed.error is None
    assert parsed.calls and parsed.steps == len(parsed.calls)
    assert parsed.tool_calls > 0
    # DeepSeek 的 OpenAI 接口带 prompt_tokens_details.cached_tokens，OpenCode 认得，命中不是 0
    assert sum(c.tokens.input_cache_hit for c in parsed.calls) > 0
    kinds = {e.kind for e in opencode.trace(rows)}
    assert {"call", "result", "text"} <= kinds
