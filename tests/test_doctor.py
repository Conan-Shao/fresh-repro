"""freshrepro.doctor：云主机开机以后一条命令查环境（docs/cloud-runbook.md 第 0、1 阶段）。

不碰真的 Docker：docker 命令、磁盘、CPU、内存、环境变量都换成假的。
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from freshrepro import doctor, egress, images

ROOT = Path(__file__).resolve().parent.parent
GB = 1024**3


def done(code=0, out=""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr="")


def fake_run(docker_ok=True, version="27.3.1", root="/var/lib/docker", uv="uv 0.11.32"):
    def run(argv, **_):
        if argv[:2] == ["docker", "version"]:
            return done(0, version + "\n") if docker_ok else done(1)
        if argv[:2] == ["docker", "info"]:
            return done(0, root + "\n") if docker_ok else done(1)
        if argv[:2] == ["uv", "--version"]:
            return done(0, uv + "\n")
        raise AssertionError(f"unexpected command {argv}")

    return run


@pytest.fixture
def ready(monkeypatch):
    """一台都准备好了的机器；测试里改掉其中一项看结果。"""
    monkeypatch.setattr(egress, "ready", lambda docker: [])
    monkeypatch.setattr(images, "missing_images", lambda imgs, docker: [])
    return {
        "env": {
            "DEEPSEEK_API_KEY": "x",
            "GOOGLE_CLOUD_PROJECT": "p",
            "GOOGLE_CLOUD_LOCATION": "global",
        },  # fmt: skip
        "on_gce": lambda: True,  # Google Cloud 的虚拟机：评委用它的服务账号调 Vertex
        "run": fake_run(),
        "which": lambda name: f"/usr/bin/{name}",
        "disk_free": lambda path: 180 * GB,
        "cpus": lambda: 16,
        "memory": lambda: 32 * GB,
        "root": ROOT,
    }


def by_name(checks):
    return {c.name: c for c in checks}


def test_a_ready_machine_has_no_problems(ready):
    checks = doctor.run_checks(**ready)
    assert {c.status for c in checks} == {"ok"}
    names = by_name(checks)
    assert names["Docker"].detail == "27.3.1"
    assert names["uv"].detail == "0.11.32"
    assert doctor.exit_code(checks) == 0


def test_keys_are_checked_for_presence_only(ready):
    ready["env"] = {"DEEPSEEK_API_KEY": "sk-secret-value"}
    checks = by_name(doctor.run_checks(**ready))
    assert checks["DEEPSEEK_API_KEY"].status == "ok"
    assert "sk-secret" not in "".join(c.detail for c in checks.values())  # 不打印值
    assert checks["GOOGLE_CLOUD_PROJECT"].status == "todo"  # 评委第 10 阶段才用
    assert "10" in checks["GOOGLE_CLOUD_PROJECT"].detail
    ready["env"] = {"DEEPSEEK_API_KEY": "  "}
    assert by_name(doctor.run_checks(**ready))["DEEPSEEK_API_KEY"].status == "fail"


def test_docker_problems_fail_stage_zero(ready):
    ready["which"] = lambda name: None if name == "docker" else f"/usr/bin/{name}"
    checks = by_name(doctor.run_checks(**ready))
    assert checks["Docker"].status == "fail" and "not installed" in checks["Docker"].detail
    ready["which"] = lambda name: f"/usr/bin/{name}"
    ready["run"] = fake_run(docker_ok=False)
    checks = by_name(doctor.run_checks(**ready))
    assert checks["Docker"].status == "fail" and "docker group" in checks["Docker"].detail
    assert doctor.exit_code(list(checks.values())) == 1
    # Docker 不通时，镜像和出网网络查不了，不再另报
    assert "agent base image" not in checks and "egress network" not in checks


def test_machine_size_below_recommended_warns_below_minimum_fails(ready):
    ready.update(cpus=lambda: 8, memory=lambda: 16 * GB, disk_free=lambda path: 100 * GB)
    checks = by_name(doctor.run_checks(**ready))
    assert [checks[n].status for n in ("CPU", "memory", "disk")] == ["warn", "warn", "warn"]
    ready.update(cpus=lambda: 4, memory=lambda: 8 * GB, disk_free=lambda path: 40 * GB)
    checks = by_name(doctor.run_checks(**ready))
    assert [checks[n].status for n in ("CPU", "memory", "disk")] == ["fail", "fail", "fail"]
    assert checks["disk"].detail == f"40 GB free in {ROOT}, below the minimum 50 GB"


def test_disk_checks_the_docker_root_too(ready):
    ready["disk_free"] = lambda path: 30 * GB if path == "/var/lib/docker" else 180 * GB
    checks = by_name(doctor.run_checks(**ready))
    assert checks["disk"].status == "fail" and "/var/lib/docker" in checks["disk"].detail


def test_later_stages_show_as_todo(ready, monkeypatch):
    monkeypatch.setattr(egress, "ready", lambda docker: ["the relay container is not running"])

    def missing(imgs, docker):
        return [i for i in imgs if i != egress.BASE_IMAGE]

    monkeypatch.setattr(images, "missing_images", missing)
    checks = by_name(doctor.run_checks(**ready))
    assert checks["agent base image"].status == "ok"
    assert (
        checks["egress network"].status == "todo" and "egress up" in checks["egress network"].detail
    )
    task_images = checks["task images"]
    total = len(list((Path(__file__).resolve().parent.parent / "tasks").glob("*/task.yaml")))
    assert task_images.status == "todo" and task_images.detail.startswith(f"0 of {total} built")
    assert doctor.exit_code(list(checks.values())) == 0  # 后面阶段的事不算失败


def test_uv_version_differs_from_ci(ready):
    ready["run"] = fake_run(uv="uv 0.9.0")
    checks = by_name(doctor.run_checks(**ready))
    assert checks["uv"].status == "warn" and "0.11.32" in checks["uv"].detail


def test_frozen_yaml_out_of_sync_fails(ready, monkeypatch):
    monkeypatch.setattr(doctor, "_frozen_problems", lambda root: (["dsh version differs"], []))
    checks = by_name(doctor.run_checks(**ready))
    assert checks["frozen.yaml"].status == "fail" and "dsh version" in checks["frozen.yaml"].detail


def test_render_lines_up_and_counts():
    checks = [doctor.Check("Docker", "ok", "27.3.1"), doctor.Check("disk", "fail", "40 GB free")]
    text = doctor.render(checks)
    assert "ok    Docker" in text and "FAIL  disk" in text
    assert text.rstrip().endswith("1 ok, 0 todo, 0 warn, 1 fail")


def test_cli(monkeypatch, capsys, ready):
    from freshrepro.cli import main

    monkeypatch.setattr(doctor, "run_checks", lambda **kw: [doctor.Check("disk", "fail", "x")])
    assert main(["doctor"]) == 1
    assert "FAIL  disk" in capsys.readouterr().out


def test_unreadable_config_or_tasks_are_reported_not_raised(ready, tmp_path):
    shutil.copytree(ROOT / "configs", tmp_path / "configs")
    (tmp_path / "tasks").mkdir()
    bad = tmp_path / "tasks" / "aa-1"
    bad.mkdir()
    (bad / "task.yaml").write_text("id: [broken\n")
    ready["root"] = tmp_path
    checks = by_name(doctor.run_checks(**ready))
    assert checks["task images"].status == "fail"
    (tmp_path / "configs" / "frozen.yaml").write_text("frozen: [broken\n")
    checks = by_name(doctor.run_checks(**ready))
    assert checks["frozen.yaml"].status == "fail" and checks["uv"].status == "ok"


# --- 评委（configs/judge.yaml）：按服务商查要什么，换评委 doctor 跟着换 --------------------


def _judge(ready, tmp_path, text, **extra):
    path = tmp_path / "judge.yaml"
    path.write_text(text)
    return {**ready, "judge_file": path, **extra}


def test_the_judge_comes_from_configs_judge_yaml(ready):
    checks = by_name(doctor.run_checks(**ready))
    assert checks["judge"].status == "ok"
    assert checks["judge"].detail.startswith("google/vertex/gemini-4-argon (configs/judge.yaml)")
    assert checks["judge package"].detail == "google-genai"  # Inspect 的 Gemini 要它
    assert "service account" in checks["Google credentials"].detail


def test_a_gemini_judge_on_vertex_needs_project_location_and_credentials(ready, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    args = _judge(ready, tmp_path, "model: google/vertex/gemini-x\n",
                  has_module=lambda name: False, on_gce=lambda: False)  # fmt: skip
    args["env"] = {"DEEPSEEK_API_KEY": "x", "HOME": str(home)}  # 项目、地域都还没设
    checks = by_name(doctor.run_checks(**args))
    assert "ANTHROPIC_API_KEY" not in checks  # 评委是 Gemini，不要 Claude 的 key
    # 包没装是 fail：pyproject.toml 和评委对不上，到第 10 阶段才发现就晚了
    assert checks["judge package"].status == "fail"
    assert "google-genai" in checks["judge package"].detail
    assert checks["GOOGLE_CLOUD_PROJECT"].status == "todo"
    assert checks["GOOGLE_CLOUD_LOCATION"].status == "todo"
    assert checks["Google credentials"].status == "todo"
    # 云主机上：包装了、两个变量设了，用虚拟机的服务账号（不用 key 文件）
    args |= {"has_module": lambda name: name == "google.genai", "on_gce": lambda: True}
    args["env"] |= {"GOOGLE_CLOUD_PROJECT": "p", "GOOGLE_CLOUD_LOCATION": "global"}
    checks = by_name(doctor.run_checks(**args))
    names = ("judge package", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "Google credentials")
    assert {checks[n].status for n in names} == {"ok"}
    assert "service account" in checks["Google credentials"].detail
    # 自己的机器上 gcloud auth application-default login 留下的凭据也行
    adc = home / ".config" / "gcloud" / "application_default_credentials.json"
    adc.parent.mkdir(parents=True)
    adc.write_text("{}")
    args["on_gce"] = lambda: False
    checks = by_name(doctor.run_checks(**args))
    assert checks["Google credentials"].status == "ok"
    assert "application-default" in checks["Google credentials"].detail


def test_alternative_variables_are_one_check(ready, tmp_path):
    args = _judge(ready, tmp_path, "model: google/gemini-x\n", has_module=lambda name: True)
    checks = by_name(doctor.run_checks(**args))
    assert checks["GOOGLE_API_KEY or GEMINI_API_KEY"].status == "todo"
    args["env"] = {**args["env"], "GEMINI_API_KEY": "secret-value"}
    checks = by_name(doctor.run_checks(**args))
    assert checks["GOOGLE_API_KEY or GEMINI_API_KEY"].status == "ok"
    assert "secret-value" not in "".join(c.detail for c in checks.values())  # 不打印值
    assert "Google credentials" not in checks  # AI Studio 用 key，不用默认凭据


def test_an_unknown_provider_or_a_broken_file_is_reported(ready, tmp_path):
    checks = by_name(doctor.run_checks(**_judge(ready, tmp_path, "model: openai/gpt-x\n")))
    assert checks["judge credentials"].status == "warn"
    assert "openai" in checks["judge credentials"].detail
    checks = by_name(doctor.run_checks(**_judge(ready, tmp_path, "model: gpt-x\n")))
    assert checks["judge"].status == "fail" and "provider/model" in checks["judge"].detail
    assert doctor.exit_code(list(checks.values())) == 1
    # generate 里写错的键：Inspect 的 GenerateConfig 才查得出来，doctor 也要报在评委这一项
    typo = "model: anthropic/claude-opus-5-5\ngenerate:\n  max_tokenz: 16000\n"
    checks = by_name(doctor.run_checks(**_judge(ready, tmp_path, typo)))
    assert checks["judge"].status == "fail" and "max_tokenz" in checks["judge"].detail
