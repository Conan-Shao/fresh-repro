"""configs/dsh/*.patch.yml 和 configs/opencode/opencode.jsonc。

1.4 定的模型参数、不往 DeepSeek 发日志、不联网搜索这几项写在这些文件里，这里防止被误改。
只核对文件内容；在 DSH、OpenCode 里实际生效的核对见 docs/1.2-dsh.md、docs/1.3-opencode.md。
"""

import json
import re
from pathlib import Path

import pytest
import yaml

from freshrepro.frozen import load_frozen

ROOT = Path(__file__).resolve().parent.parent
DSH = ROOT / "configs" / "dsh"

# 每个预设按顺序叠哪几个补丁：以 configs/frozen.yaml 为准（5.4），这里不另写一份
PRESETS = {
    name: [Path(p).name.removesuffix(".patch.yml") for p in preset.patches]
    for name, preset in load_frozen(ROOT / "configs" / "frozen.yaml").harnesses.dsh.presets.items()
}
HEADLESS = ["standard", "code"]


class _Loader(yaml.SafeLoader):
    """DSH 的配置里有 !!js 表达式，读成 ("js", 源码)。"""


_Loader.add_constructor("tag:yaml.org,2002:js", lambda loader, node: ("js", node.value))


def _patch(name: str) -> list[dict]:
    return yaml.load((DSH / f"{name}.patch.yml").read_text(), Loader=_Loader)


def _compose(preset: str) -> dict[str, dict]:
    """照 DSH 的规则叠补丁：按 id 找行，后面的补丁整块替换同名的键（config 也是整块替换）。"""
    rows: dict[str, dict] = {}
    for name in PRESETS[preset]:
        for entry in _patch(name):
            rows.setdefault(entry["id"], {}).update({k: v for k, v in entry.items() if k != "id"})
    return rows


PATCHES = sorted(p.name.removesuffix(".patch.yml") for p in DSH.glob("*.yml"))


@pytest.mark.parametrize("name", PATCHES)
def test_patch_files_are_plain_row_overrides(name):
    entries = _patch(name)
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids)), "同一个补丁里一个 id 只写一次"
    for e in entries:
        assert set(e) <= {"id", "disabled", "config"}, e
    assert any(name in files for files in PRESETS.values()), "没有预设用到这个补丁"


@pytest.mark.parametrize("preset", PRESETS)
def test_patches_of_one_preset_do_not_overlap(preset):
    # 两个补丁改同一行的同一个键，后面的会整块盖掉前面的，容易看漏
    seen: dict[tuple[str, str], str] = {}
    for name in PRESETS[preset]:
        for entry in _patch(name):
            for key in set(entry) - {"id"}:
                assert (entry["id"], key) not in seen, (name, entry["id"], key, seen)
                seen[entry["id"], key] = name


@pytest.mark.parametrize("preset", PRESETS)
def test_nothing_is_uploaded(preset):
    rows = _compose(preset)
    assert rows["session-log-deepseek"] == {"config": {"enabled": False}}
    assert rows["plugin-package-inventory-deepseek"] == {"config": {"enabled": False}}


@pytest.mark.parametrize("preset", PRESETS)
def test_model_parameters(preset):
    config = _compose(preset)["llm-deepseek"]["config"]
    assert config["reasoningEffort"] == "high" and config["maxTokens"] == 256000
    assert not {"temperature", "topP", "top_p"} & set(config)


@pytest.mark.parametrize("preset", HEADLESS)
def test_headless_model_is_pinned(preset):
    rows = _compose(preset)
    assert rows["agent-default-model"]["config"] == {
        "provider": "deepseek-official",
        "model": "deepseek-flash",
    }
    # 标题请求的用量不进会话日志，关掉；日志不压缩，和 minimal 一样
    assert rows["session-title-llm"] == {"disabled": True}
    # 补丁整块替换 config：root 是 headless 原有的，要照抄（不然日志就不在 $DSH_HOME/sessions 下）
    assert rows["session-persistence-jsonl"]["config"] == {
        "root": ("js", "dshHomePath('sessions')"),
        "compression": "none",
    }


def test_minimal_keeps_the_profile_settings():
    # 补丁整块替换 config：sdk-minimal 这一行原有的三项要照抄进来，不然就丢了
    config = _compose("minimal")["llm-deepseek"]["config"]
    assert config["apiKeyEnv"] == "DEEPSEEK_API_KEY"
    assert config["defaultContextWindow"][0] == "js"
    assert config["streamIdleTimeoutMs"] == 172800000


@pytest.mark.parametrize("preset", HEADLESS)
def test_web_tools_are_off(preset):
    assert _compose(preset)["tool-web"] == {"disabled": True}


def test_code_is_ptc_and_standard_is_not():
    code, standard = _compose("code"), _compose("standard")
    assert code["tool-executor-native"] == {"disabled": True}
    assert code["tool-executor-ptc"] == {"disabled": False}
    assert code["workflow-ptc"] == code["tool-workflow"] == {"disabled": True}
    ptc_rows = {e["id"] for e in _patch("ptc")}
    assert not ptc_rows & set(standard)


# --- OpenCode ------------------------------------------------------------------------


def _opencode() -> dict:
    text = (ROOT / "configs" / "opencode" / "opencode.jsonc").read_text()
    return json.loads(re.sub(r"^\s*//.*$", "", text, flags=re.M))


def test_opencode_config():
    c = _opencode()
    assert c["model"] == c["small_model"] == "deepseek/deepseek-flash"
    assert c["provider"]["deepseek"]["models"]["deepseek-flash"]["options"] == {
        "reasoningEffort": "high"
    }
    assert c["permission"] == {"webfetch": "deny", "websearch": "deny"}
    assert c["agent"]["title"] == {"disable": True}
    assert c["share"] == "disabled" and c["autoupdate"] is False
    assert "temperature" not in json.dumps(c)
