"""fresh-repro 命令行。"""

import json
import shutil

import yaml

from freshrepro.cli import main


def test_selfcheck_exit_codes(make_toy_task, capsys):
    good = make_toy_task()
    bad = make_toy_task(refs=["tests/test_ops.py::test_nope"])
    assert main(["selfcheck", "--fast", str(good)]) == 0
    assert main(["selfcheck", "--fast", str(good), str(bad)]) == 1
    out = capsys.readouterr().out
    assert "toy-calc" in out and "FAIL" in out and "1/2 ok" in out


def test_selfcheck_scans_the_tasks_directory(make_toy_task, tmp_path, capsys):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    shutil.copytree(make_toy_task(), tasks / "toy-calc")
    (tasks / "notes").mkdir()
    assert main(["selfcheck", "--fast", "--tasks-dir", str(tasks)]) == 0
    assert "1/1 ok" in capsys.readouterr().out


def test_selfcheck_with_no_tasks(tmp_path, capsys):
    assert main(["selfcheck", "--tasks-dir", str(tmp_path)]) == 2


def test_selfcheck_json(make_toy_task, tmp_path):
    out = tmp_path / "selfcheck.json"
    assert (
        main(
            [
                "selfcheck",
                "--fast",
                "--oracle",
                "--runs",
                "2",
                "--json",
                str(out),
                str(make_toy_task()),
            ]
        )
        == 0
    )
    data = json.loads(out.read_text())
    assert data[0]["ok"] is True
    assert [c["name"] for c in data[0]["controls"]] == ["oracle 1/2", "oracle 2/2"]


def test_print_commits(make_toy_task, capsys):
    task = make_toy_task()
    data = yaml.safe_load((task / "task.yaml").read_text())
    assert main(["selfcheck", "--print-commits", str(task)]) == 0
    out = capsys.readouterr().out
    assert data["base_commit"] in out and data["fix_commit"] in out


def test_selfcheck_skips_tasks_without_a_local_workspace(make_toy_task, tmp_path, capsys):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    shutil.copytree(make_toy_task(), tasks / "toy-calc")
    shutil.copytree(make_toy_task(), tasks / "calc-12")
    shutil.rmtree(tasks / "calc-12" / "repo")
    data = yaml.safe_load((tasks / "calc-12" / "task.yaml").read_text())
    data.update(id="calc-12", repo="owner/calc")
    (tasks / "calc-12" / "task.yaml").write_text(yaml.safe_dump(data))
    assert main(["selfcheck", "--fast", "--tasks-dir", str(tasks)]) == 0
    out = capsys.readouterr().out
    assert "skipped" in out and "1 ok, 1 skipped" in out
