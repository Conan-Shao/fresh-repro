"""6.3 评委的设置（configs/judge.yaml）：评委、轨迹标注、偏差实验、4.6 的改写都从这一个文件取模型和
生成参数，换评委只改它。这里测读文件和校验，不导入 Inspect、不调模型。"""

import textwrap
from pathlib import Path

import pytest

from freshrepro import judge_spec
from freshrepro.judge_core import JudgeError
from freshrepro.judge_spec import JudgeSpec, JudgeSpecError, Needs, load, needs

ROOT = Path(__file__).resolve().parent.parent

GOOD = """\
model: anthropic/claude-opus-5-5
generate:
  max_tokens: 16000
  reasoning_effort: medium
model_args: {}
runtime:
  concurrency: 4
  max_retries: null
  timeout: null
"""


def write(tmp_path, text, name="judge.yaml"):
    path = tmp_path / name
    path.write_text(textwrap.dedent(text))
    return path


def test_the_shipped_config_is_the_default_file():
    assert judge_spec.DEFAULT_FILE == ROOT / "configs" / "judge.yaml"
    spec = load()
    assert spec == load(judge_spec.DEFAULT_FILE)
    assert spec.model == "google/vertex/gemini-4-argon"  # 11.24 本人定：Vertex AI 上的 Gemini
    # 思考也算在 max_tokens 里，给小了判定会被截断：给到非流式一次回答的上限；思考深度 medium
    # （Gemini 4 的默认档）；不设 temperature（Gemini 4 不认自定的值）
    assert spec.generate == {"max_tokens": 32768, "reasoning_effort": "medium"}
    assert spec.model_args == {} and spec.runtime.concurrency == 4
    assert (spec.price.input, spec.price.output) == (4.0, 20.0)  # estimate 估评委的钱用


def test_shipped_judge_configs_cap_a_call_at_ten_minutes():
    # 9.3：6.3 遇到过一次调用十几分钟不返回；runtime 不算进评委版本，加上不用重判
    for name in ("judge.yaml", "judge-claude.yaml"):
        spec = load(ROOT / "configs" / name)
        assert spec.runtime.timeout == 600, name
        assert spec.runtime.inspect_args()["timeout"] == 600
    from freshrepro.judge import judge_version

    spec = load()
    runtime = spec.runtime.model_copy(update={"timeout": None})
    uncapped = spec.model_copy(update={"runtime": runtime})
    assert judge_version(spec) == judge_version(uncapped)


def test_claude_stays_as_the_backup_judge():
    # 原来的评委（11.10 定）留作备选：--judge-config configs/judge-claude.yaml
    spec = load(ROOT / "configs" / "judge-claude.yaml")
    assert spec.model == "anthropic/claude-opus-5-5"
    assert spec.generate == {"max_tokens": 16000, "reasoning_effort": "medium"}
    assert (spec.price.input, spec.price.output) == (4.0, 20.0)


def test_every_judge_config_in_configs_loads():
    files = sorted((ROOT / "configs").glob("judge*.yaml"))
    assert files and all(load(f).model for f in files)


def test_a_minimal_config_only_needs_the_model(tmp_path):
    spec = load(write(tmp_path, "model: mockllm/model\n"))
    assert (spec.generate, spec.model_args, spec.runtime.concurrency) == ({}, {}, 4)
    assert spec.runtime.max_retries is None and spec.runtime.timeout is None


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (GOOD.replace("model_args", "model_argz"), "model_argz"),  # 写错的键不悄悄忽略
        (GOOD.replace("max_retries", "retries"), "retries"),
        (GOOD.replace("concurrency: 4", "concurrency: 0"), "concurrency"),
        (GOOD.replace("timeout: null", "timeout: 0"), "timeout"),
        (GOOD + "price:\n  input: -1\n  output: 20\n", "price.input"),
        (GOOD + "price:\n  input: 4\n  outptu: 20\n", "outptu"),
        (GOOD.replace("anthropic/claude-opus-5-5", "claude-opus-5-5"), "provider/model"),
        (GOOD.replace("anthropic/claude-opus-5-5", "''"), "provider/model"),
        (GOOD.replace("anthropic/claude-opus-5-5", "openai-api/ds/DeepSeek-V4"), "DeepSeek"),
        ("- model: anthropic/claude-opus-5-5\n", "mapping"),
        ("", "mapping"),
        ("model: [unclosed\n", "YAML"),
    ],
)
def test_mistakes_in_the_file_are_refused_with_the_file_name(tmp_path, text, match):
    path = write(tmp_path, text)
    with pytest.raises(JudgeSpecError, match=match) as err:
        load(path)
    assert str(path) in str(err.value)
    assert isinstance(err.value, JudgeError)  # 命令行照 JudgeError 处理（退出码 2）


def test_a_missing_file_is_refused(tmp_path):
    with pytest.raises(JudgeSpecError, match="not found"):
        load(tmp_path / "nope.yaml")


@pytest.mark.parametrize("key", ["max_connections", "max_retries", "timeout", "attempt_timeout"])
def test_settings_that_do_not_change_answers_go_under_runtime(tmp_path, key):
    # 放在 generate 里会算进评委版本：调个并发、重试，以前的判定就都作废了
    path = write(tmp_path, f"model: mockllm/model\ngenerate:\n  {key}: 3\n")
    with pytest.raises(JudgeSpecError, match=f"generate.{key}.*runtime"):
        load(path)


@pytest.mark.parametrize("key", ["api_key", "API_KEY", "token", "client_secret", "password"])
def test_no_keys_in_model_args(tmp_path, key):
    # CLAUDE.md：API key 只从环境变量读，不写进任何文件
    path = write(tmp_path, f"model: mockllm/model\nmodel_args:\n  {key}: x\n")
    with pytest.raises(JudgeSpecError, match="environment variable"):
        load(path)


def test_model_args_without_secrets_are_kept(tmp_path):
    path = write(tmp_path, "model: google/vertex/gemini-x\nmodel_args:\n  safety_settings: {}\n")
    assert load(path).model_args == {"safety_settings": {}}


def test_with_model_changes_only_the_model():
    spec = load()
    other = spec.with_model("google/vertex/gemini-x")  # --model
    assert other.model == "google/vertex/gemini-x"
    assert (other.generate, other.runtime) == (spec.generate, spec.runtime)
    assert spec.model == "google/vertex/gemini-4-argon"  # 原来的不变
    with pytest.raises(JudgeSpecError, match="DeepSeek"):
        spec.with_model("deepseek/deepseek-v4-flash")
    with pytest.raises(JudgeSpecError, match="provider/model"):
        spec.with_model("gemini-x")


@pytest.mark.parametrize(
    ("model", "provider", "service"),
    [
        ("anthropic/claude-opus-5-5", "anthropic", None),
        ("anthropic/vertex/claude-opus-5-5", "anthropic", "vertex"),
        ("google/vertex/gemini-x", "google", "vertex"),
        ("google/gemini-x", "google", None),
        ("openai/azure/gpt-x", "openai", "azure"),
        ("openrouter/google/gemini-x", "openrouter", None),  # 第二段不是服务名
    ],
)
def test_provider_and_service(model, provider, service):
    spec = JudgeSpec(model=model)
    assert (spec.provider, spec.service) == (provider, service)


def test_what_each_provider_needs_on_the_cloud_host():
    def of(model, env=None):
        return needs(JudgeSpec(model=model), env or {})

    assert of("anthropic/claude-opus-5-5") == Needs(
        module="anthropic", package="anthropic", env=(("ANTHROPIC_API_KEY",),), adc=False
    )
    # Vertex 上用默认凭据（云主机就是虚拟机的服务账号），不用 key；项目、地域放环境变量
    assert of("google/vertex/gemini-x") == Needs(
        module="google.genai",
        package="google-genai",
        env=(("GOOGLE_CLOUD_PROJECT",), ("GOOGLE_CLOUD_LOCATION",)),
        adc=True,
    )
    assert of("anthropic/vertex/claude-opus-5-5") == Needs(
        module="google.auth",
        package="google-auth",
        env=(("ANTHROPIC_VERTEX_PROJECT_ID",), ("ANTHROPIC_VERTEX_REGION", "CLOUD_ML_REGION")),
        adc=True,
    )
    assert of("google/gemini-x").env == (("GOOGLE_API_KEY", "GEMINI_API_KEY"),)  # AI Studio
    # Inspect 也认这个开关：不写 vertex/ 也走 Vertex
    assert of("google/gemini-x", {"GOOGLE_GENAI_USE_VERTEXAI": "True"}) == of(
        "google/vertex/gemini-x"
    )
    assert of("openai/gpt-x") is None  # 不认识的服务商：doctor 提醒自己查
