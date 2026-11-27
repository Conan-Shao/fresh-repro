"""freshrepro.task：task.yaml 的格式和加载器。字段缺失或类型不对直接报错。"""

import copy
from datetime import date, datetime
from pathlib import Path

import pytest
import yaml

from freshrepro.task import (
    BUG_TYPES,
    DIFFICULTIES,
    SPLITS,
    Task,
    TaskDir,
    TaskFormatError,
    difficulty_of,
    load_task,
    load_tasks,
    parse_task,
    pytest_args,
)

ROOT = Path(__file__).resolve().parent.parent
PLAN_EXAMPLE = ROOT / "tests" / "data" / "plan_task.yaml"
REQUIRED = (
    "id",
    "repo",
    "issue",
    "base_commit",
    "fix_commit",
    "merged_at",
    "image",
    "test_cmd",
    "reference_tests",
    "labels",
    "split",
    "budget",
)


@pytest.fixture
def raw() -> dict:
    """PLAN.md 的 task.yaml 示例，按 YAML 读出来的样子。"""
    return yaml.safe_load(PLAN_EXAMPLE.read_text())


def problems(data) -> str:
    with pytest.raises(TaskFormatError) as info:
        parse_task(data)
    return str(info.value)


# --- 合法的输入 -----------------------------------------------------------------


def test_plan_example_is_valid(raw):
    task = parse_task(raw)
    assert task.id == "name-1234"
    assert task.repo == "owner/name"
    assert task.issue == 1230
    assert task.base_commit == "1a2b3c4"
    assert task.merged_at == date(2026, 9, 14)
    assert task.reference_tests == ["tests/test_parser.py::test_alias"]
    assert task.labels.difficulty == "medium"
    assert task.labels.src_files == 1
    assert task.labels.bug_type == "logic"
    assert task.split == "test"
    assert task.budget.max_usd == 0.5
    assert task.budget.max_minutes == 20
    assert not task.is_toy


def test_integer_budget_is_accepted(raw):
    raw["budget"] = {"max_usd": 1, "max_minutes": 20}
    assert parse_task(raw).budget.max_usd == 1.0


def test_full_sha_and_parametrized_node_id(raw):
    raw["base_commit"] = "a" * 40
    raw["reference_tests"] = ["tests/test_parser.py::TestAlias::test_x[a-b]"]
    assert parse_task(raw).base_commit == "a" * 40


def test_python_m_pytest(raw):
    raw["test_cmd"] = "python -m pytest -q -p no:cacheprovider {test_files}"
    assert parse_task(raw).test_cmd.startswith("python -m pytest")


def test_task_is_immutable(raw):
    task = parse_task(raw)
    with pytest.raises(ValueError):
        task.split = "dev"


def test_issue_opened_is_optional(raw):
    """issue 的创建日期（4.5 复查）：云主机上 dataset issues --write 才填，没填的题照样能读。"""
    assert parse_task(raw).issue_opened is None
    raw["issue_opened"] = date(2017, 3, 1)  # YAML 里不加引号的日期
    assert parse_task(raw).issue_opened == date(2017, 3, 1)
    raw["issue_opened"] = "2017-03-01"
    assert "issue_opened: Input should be a valid date" in problems(raw)
    raw["issue_opened"] = datetime(2017, 3, 1, 9, 30)
    assert "a date only" in problems(raw)


# --- 缺字段、多字段 --------------------------------------------------------------


@pytest.mark.parametrize("field", REQUIRED)
def test_missing_field(raw, field):
    del raw[field]
    assert f"{field}: Field required" in problems(raw)


@pytest.mark.parametrize("field", ["difficulty", "src_files", "bug_type"])
def test_missing_label(raw, field):
    del raw["labels"][field]
    assert f"labels.{field}: Field required" in problems(raw)


@pytest.mark.parametrize("field", ["max_usd", "max_minutes"])
def test_missing_budget_item(raw, field):
    del raw["budget"][field]
    assert f"budget.{field}: Field required" in problems(raw)


def test_unknown_field_is_an_error(raw):
    # 拼错的字段不能被悄悄忽略：refrence_tests 会让参考测试丢掉
    raw["refrence_tests"] = raw["reference_tests"]
    assert "refrence_tests: Extra inputs are not permitted" in problems(raw)


def test_unknown_label_is_an_error(raw):
    raw["labels"]["kind"] = "x"
    assert "labels.kind: Extra inputs are not permitted" in problems(raw)


def test_every_problem_is_reported_at_once(raw):
    del raw["image"]
    raw["split"] = "train"
    raw["issue"] = "1230"
    found = problems(raw)
    assert "image" in found and "split" in found and "issue" in found


def test_not_a_mapping():
    assert "a mapping" in problems(["id", "repo"])


# --- 类型不对 -------------------------------------------------------------------


@pytest.mark.parametrize(
    "field, value",
    [
        ("issue", "1230"),  # 字符串不当数
        ("issue", True),  # 布尔不当数
        ("issue", 0),
        ("issue", -3),
        ("repo", "name"),  # 少了 owner
        ("repo", "owner/name/extra"),
        ("repo", "https://github.com/owner/name"),
        ("base_commit", "1a2b3c"),  # 太短
        ("base_commit", "1A2B3C4"),  # 大写
        ("base_commit", "1a2b3cz"),
        ("base_commit", "a" * 41),
        ("merged_at", "not a date"),
        ("image", "fresh-repro/name-1234"),  # 没有 tag
        ("image", "Fresh-Repro/name:v1"),  # 仓库名不能有大写
        ("image", 12),
        ("test_cmd", "pytest -q"),  # 没有 {test_files}
        ("test_cmd", "tox -e py312 {test_files}"),
        ("test_cmd", "pytest -q {test_files} {test_files}"),
        ("test_cmd", "pytest 'unclosed {test_files}"),
        ("reference_tests", []),
        ("reference_tests", "tests/test_parser.py::test_alias"),  # 要列表
        ("reference_tests", ["tests/test_parser.py"]),  # 不是 node id
        ("reference_tests", ["src/parser.py::test_alias"]),  # 不在测试文件里
        ("reference_tests", ["tests/test_parser.txt::test_alias"]),
        ("reference_tests", ["/abs/tests/test_parser.py::test_alias"]),
        ("reference_tests", ["../tests/test_parser.py::test_alias"]),
        ("reference_tests", ["tests/test_a.py::test_x", "tests/test_a.py::test_x"]),
        ("reference_tests", [1]),
        ("split", "train"),
        ("split", None),
        ("labels", "medium"),
        ("budget", 0.5),
    ],
)
def test_wrong_value(raw, field, value):
    raw[field] = value
    assert field in problems(raw)


@pytest.mark.parametrize(
    "field, value",
    [
        ("difficulty", "trivial"),
        ("src_files", 0),
        ("src_files", "1"),
        ("src_files", 1.5),
        ("bug_type", "typo"),
    ],
)
def test_wrong_label(raw, field, value):
    raw["labels"][field] = value
    assert f"labels.{field}" in problems(raw)


@pytest.mark.parametrize(
    "field, value",
    [
        ("max_usd", 0),
        ("max_usd", -0.5),
        ("max_usd", "0.5"),
        ("max_usd", True),
        ("max_minutes", 0),
        ("max_minutes", "20"),
    ],
)
def test_wrong_budget(raw, field, value):
    raw["budget"][field] = value
    assert f"budget.{field}" in problems(raw)


def test_bug_types_follow_plan_4_3():
    assert BUG_TYPES == (
        "logic",
        "boundary",
        "error_handling",
        "parsing_type",
        "compatibility",
        "other",
    )


def test_same_base_and_fix_commit(raw):
    raw["fix_commit"] = raw["base_commit"]
    assert "fix_commit" in problems(raw)


# YAML 把不加引号的纯数字读成数：提交号 1234567 会变成整数，0123456 甚至按八进制读成 42798
@pytest.mark.parametrize("text", ["1234567", "0123456"])
def test_unquoted_numeric_sha_is_caught_with_a_hint(raw, text):
    raw["base_commit"] = yaml.safe_load(f"x: {text}")["x"]
    found = problems(raw)
    assert "base_commit" in found and "quote" in found


def test_quoted_date_gets_a_hint(raw):
    raw["merged_at"] = "2026-09-14"
    found = problems(raw)
    assert "merged_at" in found and "unquoted" in found


# --- id 的规则 ------------------------------------------------------------------


@pytest.mark.parametrize(
    "repo, task_id, ok",
    [
        ("owner/name", "name-1234", True),
        ("pallets/click", "click-2790", True),
        ("owner/name", "name", False),  # 没有 PR 号
        ("owner/name", "other-1234", False),  # 不是这个仓库的名字
        ("owner/name", "name-12a", False),
        ("toy/pager", "toy-pager", True),  # 玩具题：toy-<名字>
        ("toy/pager", "toy-other", False),
        ("toy/pager", "pager-1", False),
    ],
)
def test_id_rules(raw, repo, task_id, ok):
    raw["repo"], raw["id"] = repo, task_id
    if ok:
        assert parse_task(raw).id == task_id
    else:
        assert "id" in problems(raw)


# --- 题目目录 -------------------------------------------------------------------


def write_task(
    root: Path,
    data: dict,
    *,
    files=("issue.md", "fix.patch", "reference_test.patch"),
    name: str | None = None,
) -> Path:
    task_dir = root / (name or data["id"])
    task_dir.mkdir(parents=True)
    (task_dir / "task.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    for f in files:
        (task_dir / f).write_text("x\n")
    return task_dir


def test_load_task(tmp_path, raw):
    task_dir = write_task(tmp_path, raw)
    loaded = load_task(task_dir)
    assert isinstance(loaded, TaskDir)
    assert isinstance(loaded.task, Task)
    assert loaded.path == task_dir
    assert loaded.issue_md == task_dir / "issue.md"
    assert loaded.fix_patch == task_dir / "fix.patch"
    assert loaded.reference_test_patch == task_dir / "reference_test.patch"
    assert loaded.dockerfile is None  # 镜像在 4.1 建，加载时不强求
    assert loaded.repo_snapshot is None


def test_load_task_dockerfile(tmp_path, raw):
    task_dir = write_task(
        tmp_path, raw, files=("issue.md", "fix.patch", "reference_test.patch", "Dockerfile")
    )
    assert load_task(task_dir).dockerfile == task_dir / "Dockerfile"


def test_load_task_names_the_file(tmp_path, raw):
    raw["split"] = "train"
    task_dir = write_task(tmp_path, raw)
    with pytest.raises(TaskFormatError) as info:
        load_task(task_dir)
    assert str(task_dir / "task.yaml") in str(info.value)


def test_id_must_match_the_directory(tmp_path, raw):
    task_dir = write_task(tmp_path, raw, name="name-9999")
    with pytest.raises(TaskFormatError, match="directory"):
        load_task(task_dir)


@pytest.mark.parametrize("missing", ["issue.md", "fix.patch", "reference_test.patch"])
def test_required_file_missing(tmp_path, raw, missing):
    files = [f for f in ("issue.md", "fix.patch", "reference_test.patch") if f != missing]
    task_dir = write_task(tmp_path, raw, files=files)
    with pytest.raises(TaskFormatError, match=missing):
        load_task(task_dir)


def test_required_file_empty(tmp_path, raw):
    task_dir = write_task(tmp_path, raw)
    (task_dir / "fix.patch").write_text("  \n")
    with pytest.raises(TaskFormatError, match="fix.patch is empty"):
        load_task(task_dir)


def test_toy_task_needs_a_repo_snapshot(tmp_path, raw):
    raw["repo"], raw["id"] = "toy/calc", "toy-calc"
    task_dir = write_task(tmp_path, raw)
    with pytest.raises(TaskFormatError, match="repo/"):
        load_task(task_dir)
    (task_dir / "repo").mkdir()
    assert load_task(task_dir).repo_snapshot == task_dir / "repo"


def test_no_task_yaml(tmp_path):
    (tmp_path / "name-1234").mkdir()
    with pytest.raises(TaskFormatError, match="task.yaml"):
        load_task(tmp_path / "name-1234")


def test_invalid_yaml(tmp_path, raw):
    task_dir = write_task(tmp_path, raw)
    (task_dir / "task.yaml").write_text("id: [unclosed\n")
    with pytest.raises(TaskFormatError, match="not valid YAML"):
        load_task(task_dir)


def test_duplicate_key_is_an_error(tmp_path, raw):
    # PyYAML 默认让后一个悄悄覆盖前一个
    task_dir = write_task(tmp_path, raw)
    text = (task_dir / "task.yaml").read_text()
    (task_dir / "task.yaml").write_text(text + "split: dev\n")
    with pytest.raises(TaskFormatError, match="duplicate key 'split'"):
        load_task(task_dir)


def test_load_tasks_reports_every_bad_task(tmp_path, raw):
    write_task(tmp_path, raw)
    bad = copy.deepcopy(raw)
    bad["id"], bad["split"] = "name-2", "train"
    write_task(tmp_path, bad)
    worse = copy.deepcopy(raw)
    worse["id"] = "name-3"
    del worse["budget"]
    write_task(tmp_path, worse)
    with pytest.raises(TaskFormatError) as info:
        load_tasks(tmp_path)
    found = str(info.value)
    assert "name-2" in found and "split" in found
    assert "name-3" in found and "budget" in found
    assert "name-1234" not in found


def test_load_tasks_skips_directories_without_task_yaml(tmp_path, raw):
    write_task(tmp_path, raw)
    (tmp_path / "notes").mkdir()
    assert [t.task.id for t in load_tasks(tmp_path)] == ["name-1234"]


def test_load_tasks_pattern(tmp_path, raw):
    write_task(tmp_path, raw)
    other = copy.deepcopy(raw)
    other["id"] = "name-2"
    write_task(tmp_path, other)
    assert [t.task.id for t in load_tasks(tmp_path, "name-2")] == ["name-2"]


def test_the_toy_tasks_load():
    tasks = load_tasks(ROOT / "tasks", "toy-*")
    assert [t.task.id for t in tasks] == [
        "toy-docperm",
        "toy-pager",
        "toy-qsparse",
        "toy-recstore",
        "toy-todostate",
    ]
    assert all(t.task.is_toy and t.repo_snapshot for t in tasks)


# --- code review 之后补的 -------------------------------------------------------


def test_enums_are_what_the_model_accepts(raw):
    for value in BUG_TYPES:
        raw["labels"]["bug_type"] = value
        assert parse_task(raw).labels.bug_type == value
    for value in DIFFICULTIES:
        raw["labels"]["difficulty"] = value
        assert parse_task(raw).labels.difficulty == value
    for value in SPLITS:
        raw["split"] = value
        assert parse_task(raw).split == value


@pytest.mark.parametrize("field", ["max_usd", "max_minutes"])
@pytest.mark.parametrize("value", [float("inf"), float("nan")])
def test_budget_must_be_finite(raw, field, value):
    raw["budget"][field] = value
    assert f"budget.{field}" in problems(raw)


def test_datetime_gets_a_hint(raw):
    # GitHub 给的是时间戳，YAML 里写成 2026-09-14 10:00:00 会读成 datetime
    raw["merged_at"] = datetime(2026, 9, 14, 10)
    found = problems(raw)
    assert "merged_at" in found and "without the time" in found


def test_non_utf8_patch_is_fine(tmp_path, raw):
    # 上游文件不一定是 UTF-8；补丁按字节检查，不解码
    task_dir = write_task(tmp_path, raw)
    (task_dir / "fix.patch").write_bytes(b"+caf\xe9\n")
    assert load_task(task_dir).task.id == "name-1234"


def test_unhashable_yaml_key_is_a_format_error(tmp_path, raw):
    task_dir = write_task(tmp_path, raw)
    text = (task_dir / "task.yaml").read_text()
    (task_dir / "task.yaml").write_text(text + "? [a, b]\n: 1\n")
    with pytest.raises(TaskFormatError, match="not valid YAML"):
        load_task(task_dir)


def test_load_tasks_missing_root(tmp_path):
    with pytest.raises(TaskFormatError, match="not a directory"):
        load_tasks(tmp_path / "taks")


def test_load_tasks_nothing_matches(tmp_path, raw):
    write_task(tmp_path, raw)
    with pytest.raises(TaskFormatError, match="no task"):
        load_tasks(tmp_path, "toy-*")


@pytest.mark.parametrize(
    "cmd, args",
    [
        ("pytest -q {test_files}", ["-q", "tests/a.py::t", "tests/b.py::u"]),
        (
            "python -m pytest -x {test_files} -p no:cacheprovider",
            ["-x", "tests/a.py::t", "tests/b.py::u", "-p", "no:cacheprovider"],
        ),
    ],
)
def test_pytest_args(cmd, args):
    assert pytest_args(cmd, ["tests/a.py::t", "tests/b.py::u"]) == args


def test_pytest_args_uses_the_same_rule_as_the_model():
    with pytest.raises(ValueError, match="must run pytest"):
        pytest_args("tox {test_files}", ["tests/a.py::t"])


@pytest.mark.parametrize(
    "files, lines, expected",
    [
        (1, 1, "easy"),
        (1, 10, "easy"),
        (1, 11, "medium"),
        (2, 2, "medium"),
        (2, 50, "medium"),
        (2, 51, "hard"),
        (3, 3, "hard"),
    ],
)
def test_difficulty_follows_plan_4_3(files, lines, expected):
    assert difficulty_of(files, lines) == expected
