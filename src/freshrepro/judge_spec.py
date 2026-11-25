"""6.3 评委的设置：configs/judge.yaml。

评委（judge run、judge bias、judge trajectories、judge ping）和 4.6 的改写（paraphrase make）都从
这里取模型和生成参数，换评委只改这一个文件；命令行 --judge-config 指另一份，--model 只换模型名。

- model：Inspect 的写法（服务商/模型，Vertex 上是 google/vertex/<模型>）。不能是 DeepSeek 的模型
  （被测的 agent 都用 DeepSeek，PLAN 6.3：避免给自家打高分）
- generate：Inspect 的 GenerateConfig（max_tokens、reasoning_effort 这些），在 judge.generate_config
  里交给 GenerateConfig 校验，写错的键会报错
- model_args：原样传给 Inspect 的 get_model（比如 Gemini 的 safety_settings）。不能放 key：
  CLAUDE.md 规定 key 只从环境变量读
- runtime：只管怎么调（并发、重试、超时），不影响回答
- price：每百万 token 的美元价（输入、输出，输出含思考），fresh-repro estimate 估评委的钱用；
  不写就不估
- 评委版本（judge.judge_version、trajectory_labels.label_version）算 model、generate、model_args，
  不算 runtime 和 price：调个并发、改个价，以前的判定照样能用
- needs：这个评委在云主机上要什么（Python 包、环境变量、Google 的默认凭据），doctor 按它查

不导入 Inspect：doctor、frozen check 读它不用拉上 Inspect。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from freshrepro.judge_core import JudgeError

DEFAULT_FILE = Path(__file__).resolve().parents[2] / "configs" / "judge.yaml"
"""仓库里的评委设置；不给 --judge-config 时用它。"""
RUNTIME_KEYS = frozenset(
    {"max_retries", "timeout", "attempt_timeout", "stream_idle_timeout", "max_connections",
     "adaptive_connections"}
)  # fmt: skip
"""GenerateConfig 里只管怎么调、不影响回答的项：不能写在 generate 里，也不算进评委版本。"""
SECRET_HINTS = ("key", "token", "secret", "password", "credential")
"""model_args 的键名里带这些的拒绝：key 只从环境变量读。"""
SERVICES = frozenset({"vertex", "bedrock", "azure"})
"""Inspect 的服务商/服务/模型写法里，第二段可以是的服务名。"""


class JudgeSpecError(JudgeError):
    """评委设置读不了或者写得不对。"""


def _forbid_deepseek(name: str) -> str:
    if "/" not in name.strip("/") or not all(name.split("/")):
        raise ValueError(f"model: {name!r} is not provider/model (Inspect's form)")
    if "deepseek" in name.lower():
        raise ValueError(f"model: {name} is a DeepSeek model; the judge must not be (PLAN 6.3)")
    return name


class Runtime(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    concurrency: int = Field(4, ge=1)
    """同时调几次模型；命令行 --concurrency 优先。试用账号限流低时调小。"""
    max_retries: int | None = Field(None, ge=0)
    """限流、超时以后重试几次；None 是 Inspect 的默认。"""
    timeout: int | None = Field(None, ge=1)
    """一次调用（含重试）最多几秒；None 是 Inspect 的默认。"""

    def inspect_args(self) -> dict[str, int]:
        """交给 GenerateConfig 的几项（没设的不给）。"""
        return {k: v for k, v in (("max_retries", self.max_retries),
                                  ("timeout", self.timeout)) if v is not None}  # fmt: skip


class Price(BaseModel):
    """每百万 token 的美元价（estimate 估评委的钱用）。不影响回答，不算进评委版本。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    """输出的价；思考也按输出算。"""


class JudgeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str
    generate: dict[str, Any] = {}
    model_args: dict[str, Any] = {}
    runtime: Runtime = Runtime()
    price: Price | None = None

    @field_validator("model")
    @classmethod
    def _model(cls, name: str) -> str:
        return _forbid_deepseek(name)

    @field_validator("generate")
    @classmethod
    def _generate(cls, generate: dict[str, Any]) -> dict[str, Any]:
        for key in generate:
            if key in RUNTIME_KEYS:
                raise ValueError(
                    f"generate.{key} does not change the answers: put it under runtime "
                    "(concurrency, max_retries, timeout), so it does not change the judge version"
                )
        return generate

    @field_validator("model_args")
    @classmethod
    def _model_args(cls, args: dict[str, Any]) -> dict[str, Any]:
        for key in args:
            if any(hint in key.lower() for hint in SECRET_HINTS):
                raise ValueError(
                    f"model_args.{key}: keys and secrets come from environment variables only, "
                    "never from a file (CLAUDE.md)"
                )
        return args

    @property
    def provider(self) -> str:
        return self.model.split("/")[0]

    @property
    def service(self) -> str | None:
        """google/vertex/<模型> 的 vertex；没写服务时 None。"""
        parts = self.model.split("/")
        return parts[1] if len(parts) > 2 and parts[1] in SERVICES else None

    def with_model(self, name: str) -> JudgeSpec:
        """换个模型名，别的设置不变（命令行 --model）。"""
        try:
            return self.model_copy(update={"model": _forbid_deepseek(name)})
        except ValueError as exc:
            raise JudgeSpecError(f"--model: {exc}") from None


def _problems(exc: ValidationError) -> str:
    out = []
    for e in exc.errors():
        where = ".".join(str(p) for p in e["loc"])
        msg = e["msg"].removeprefix("Value error, ")
        out.append(f"{where}: {msg}" if where and not msg.startswith(f"{where}") else msg)
    return "; ".join(out)


def load(path: str | Path | None = None) -> JudgeSpec:
    """读评委设置，不给 path 是 configs/judge.yaml。写得不对抛 JudgeSpecError（带文件名）。"""
    path = Path(path) if path is not None else DEFAULT_FILE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise JudgeSpecError(f"{path}: judge settings not found") from None
    except yaml.YAMLError as exc:
        raise JudgeSpecError(f"{path}: not valid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise JudgeSpecError(f"{path}: expected a mapping with model, generate, ...")
    try:
        return JudgeSpec.model_validate(data)
    except ValidationError as exc:
        raise JudgeSpecError(f"{path}: {_problems(exc)}") from None


@dataclass(frozen=True)
class Needs:
    """一个评委在云主机上要什么。"""

    module: str
    """要能导入的 Python 包（Inspect 的这个服务商要它）。"""
    package: str
    """它在 PyPI 上的名字（pyproject.toml 里写的）。"""
    env: tuple[tuple[str, ...], ...]
    """环境变量：每组至少设一个。"""
    adc: bool
    """要 Google 的默认凭据（Vertex）：云主机上是虚拟机的服务账号，不用 key 文件。"""


def needs(spec: JudgeSpec, env: dict[str, str] | None = None) -> Needs | None:
    """spec 的评委在云主机上要什么；不认识的服务商 None。env 用来看 GOOGLE_GENAI_USE_VERTEXAI。"""
    env = env or {}
    provider, service = spec.provider, spec.service
    if provider == "google" and service is None:
        if env.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() == "true":  # Inspect 也认这个开关
            service = "vertex"
    if provider == "anthropic" and service is None:
        return Needs("anthropic", "anthropic", (("ANTHROPIC_API_KEY",),), adc=False)
    if provider == "anthropic" and service == "vertex":
        regions = ("ANTHROPIC_VERTEX_REGION", "CLOUD_ML_REGION")
        return Needs("google.auth", "google-auth", (("ANTHROPIC_VERTEX_PROJECT_ID",), regions),
                     adc=True)  # fmt: skip
    if provider == "google" and service == "vertex":
        where = (("GOOGLE_CLOUD_PROJECT",), ("GOOGLE_CLOUD_LOCATION",))
        return Needs("google.genai", "google-genai", where, adc=True)
    if provider == "google" and service is None:
        return Needs("google.genai", "google-genai", (("GOOGLE_API_KEY", "GEMINI_API_KEY"),),
                     adc=False)  # fmt: skip
    return None


__all__ = [
    "DEFAULT_FILE",
    "RUNTIME_KEYS",
    "JudgeSpec",
    "JudgeSpecError",
    "Needs",
    "Price",
    "Runtime",
    "load",
    "needs",
]
