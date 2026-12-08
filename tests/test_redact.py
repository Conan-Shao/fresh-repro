"""9.2 轨迹脱敏（freshrepro.redact）：容器环境里的密钥值出现在 agent 的输出里，保存和给评委看之前
换成 [REDACTED] 并计数；还有扫描目录和 .eval 的检查。

测试里的“密钥”都是运行时拼出来的假值，仓库里不放长得像 key 的字面量。"""

import base64
import io
import json
import urllib.parse
import zipfile

import pytest

from freshrepro.redact import (
    CREDENTIAL_ENV,
    REDACTED,
    Finding,
    Redactor,
    scan,
)

KEY = "sk-" + "ab12" * 8  # 假的 DeepSeek 风格的 key：sk- 加 32 个字符
OTHER = "sk-" + "Zz9_" * 6  # 另一个长得像 key 的值（环境里没有它）


def test_replaces_the_value_and_counts_each_occurrence():
    red = Redactor([KEY])
    data = f"DEEPSEEK_API_KEY={KEY}\nagain: {KEY}\n".encode()
    out, n = red.bytes(data)
    assert n == 2
    assert out == f"DEEPSEEK_API_KEY={REDACTED}\nagain: {REDACTED}\n".encode()
    assert KEY.encode() not in out


def test_no_match_returns_the_same_bytes_and_zero():
    out, n = Redactor([KEY]).bytes(b"pytest -q: 3 passed")
    assert (out, n) == (b"pytest -q: 3 passed", 0)


def test_the_value_in_json_url_and_base64_forms():
    red = Redactor([KEY])
    forms = [
        json.dumps({"env": {"DEEPSEEK_API_KEY": KEY}}),  # 会话日志（JSONL）里的样子
        urllib.parse.quote(KEY, safe=""),
        base64.b64encode(KEY.encode()).decode(),  # echo $KEY | base64
    ]
    for text in forms:
        out, n = red.text(text)
        assert n == 1, text
        assert REDACTED in out
        assert KEY not in out
    # JSON 仍然是合法的：脱敏以后轨迹还能被解析
    assert json.loads(red.text(forms[0])[0])["env"]["DEEPSEEK_API_KEY"] == REDACTED


def test_a_json_escaped_value_with_special_characters():
    secret = 'pa"ss\\word-' + "x" * 12  # 引号和反斜杠在 JSON 里要转义
    red = Redactor([secret])
    line = json.dumps({"k": secret})
    out, n = red.text(line)
    assert n == 1
    assert json.loads(out) == {"k": REDACTED}


def test_unknown_key_shaped_values_are_replaced_too():
    # 环境变量没取到（比如在别的机器上重新脱敏旧轨迹）：按 key 的样子兜底
    out, n = Redactor([]).text(f"Authorization: Bearer {OTHER}")
    assert n == 1 and OTHER not in out


@pytest.mark.parametrize(
    "text",
    [
        "disk-monitor[412]: /home/user uses 91% of its quota",
        "task-management-system-configuration-layer",  # sk- 前面是字母：不是 key 的开头
        "see sk-short",  # 太短
        "risk-assessment-framework-for-llm-agents",
        "# Last page is lost",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert Redactor([]).text(text) == (text, 0)


def test_short_secrets_are_ignored():
    # 环境变量里设成很短的值（比如 "1"）时不能把到处的 "1" 都换掉
    out, n = Redactor(["1", "abc"]).text("exit 1, abc 111")
    assert (out, n) == ("exit 1, abc 111", 0)


def test_files_sums_counts_over_all_files_and_keeps_names():
    red = Redactor([KEY])
    files = {
        "stdout.txt": f"env: {KEY}".encode(),
        "stderr.txt": b"",
        "sessions/a/session.v4.jsonl": (json.dumps({"x": KEY}) + "\n").encode(),
        "opencode.json": json.dumps({"parts": [{"output": f"KEY={KEY}"}]}).encode(),
    }
    out, n = red.files(files)
    assert n == 3
    assert set(out) == set(files)
    assert all(KEY.encode() not in v for v in out.values())
    assert json.loads(out["opencode.json"])["parts"][0]["output"] == f"KEY={REDACTED}"


def test_from_env_reads_the_credential_variables_only():
    env = {name: "" for name in CREDENTIAL_ENV}
    env["DEEPSEEK_API_KEY"] = KEY
    env["GOOGLE_CLOUD_PROJECT"] = "project-0509db01-027b-41ca-a19"  # 不是密钥，不换
    red = Redactor.from_env(env)
    assert red.text(f"{KEY} project-0509db01-027b-41ca-a19")[0] == (
        f"{REDACTED} project-0509db01-027b-41ca-a19"
    )


def test_repr_and_errors_never_show_the_secret():
    red = Redactor([KEY])
    assert KEY not in repr(red) and KEY not in str(red)


# --- 扫描：目录里的文件和 .eval（zip，里面的文件可能是 zstd 压缩的） ----------------------------


def make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_scan_finds_plain_files_and_looks_inside_eval_archives(tmp_path):
    (tmp_path / "trajectories" / "run-1").mkdir(parents=True)
    (tmp_path / "trajectories" / "run-1" / "stdout.txt").write_text(f"KEY={KEY}\nKEY={KEY}\n")
    (tmp_path / "trajectories" / "run-1" / "clean.txt").write_text("3 passed\n")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "a.eval").write_bytes(
        make_zip(
            {"samples/x_epoch_1.json": json.dumps({"out": KEY}).encode(), "header.json": b"{}"}
        )
    )
    found = scan([tmp_path], Redactor([KEY]))
    by_name = {f.where: f.count for f in found}
    assert by_name == {
        str(tmp_path / "trajectories/run-1/stdout.txt"): 2,
        f"{tmp_path / 'logs/a.eval'}!samples/x_epoch_1.json": 1,
    }
    assert all(isinstance(f, Finding) for f in found)
    assert KEY not in repr(found)  # 结果里只有位置和个数，没有匹配到的文字


def test_scan_reads_zstd_compressed_entries_in_an_eval(tmp_path):
    # Inspect 的 .eval 里的文件是 zstd 压缩的（zipfile-zstd）；扫描要能读
    zipfile_zstd = pytest.importorskip("zipfile_zstd")  # noqa: F841 导入就注册了压缩方法
    path = tmp_path / "b.eval"
    with zipfile.ZipFile(path, "w", compression=93) as z:  # 93 = zstd
        z.writestr("samples/s.json", json.dumps({"out": f"env {KEY}"}))
    found = scan([path], Redactor([KEY]))
    assert [(f.where, f.count) for f in found] == [(f"{path}!samples/s.json", 1)]


def test_scan_of_a_clean_tree_is_empty_and_missing_paths_fail(tmp_path):
    (tmp_path / "ok.txt").write_text("nothing here")
    assert scan([tmp_path], Redactor([KEY])) == []
    with pytest.raises(FileNotFoundError):
        scan([tmp_path / "nope"], Redactor([KEY]))


def test_scan_skips_a_broken_archive_but_reports_it(tmp_path):
    bad = tmp_path / "broken.eval"
    bad.write_bytes(b"PK\x03\x04 this is not a zip")
    found = scan([tmp_path], Redactor([KEY]))
    assert [(f.where, f.count, f.error != "") for f in found] == [(str(bad), 0, True)]
