"""freshrepro.patches：把补丁按文件拆开，找出改到的行。"""

from freshrepro.patches import (
    changed_lines,
    is_new_file,
    new_file_patch,
    patch_stats,
    patched_paths,
    split_patch,
)


def test_split_patch_keeps_each_file_verbatim(make_repo):
    repo = make_repo(
        {"src/calc/ops.py": "x = 1\n", "tests/test_ops.py": "def test_a():\n    pass\n"}
    )
    patch = repo.patch(
        {
            "src/calc/ops.py": "x = 2\n",
            "tests/test_ops.py": "def test_a():\n    assert True\n",
            "tests/test_new.py": "def test_b():\n    assert 1\n",
        }
    )
    parts = split_patch(patch)
    assert [p.paths for p in parts] == [
        ("src/calc/ops.py",),
        ("tests/test_new.py",),
        ("tests/test_ops.py",),
    ]
    assert "".join(p.text for p in parts) == patch


def test_split_patch_rename_has_both_paths(make_repo):
    repo = make_repo({"src/calc/helpers.py": "y = 1\n" * 20})
    patch = repo.patch({"src/calc/helpers.py": None, "tests/helpers.py": "y = 1\n" * 20})
    (part,) = split_patch(patch)
    assert set(part.paths) == {"src/calc/helpers.py", "tests/helpers.py"}


def test_split_patch_deleted_file(make_repo):
    repo = make_repo({"tests/test_old.py": "def test_x():\n    pass\n"})
    (part,) = split_patch(repo.patch({"tests/test_old.py": None}))
    assert part.paths == ("tests/test_old.py",)


def test_split_patch_empty():
    assert split_patch("") == []


def test_patched_paths_and_stats(make_repo):
    repo = make_repo({"src/a.py": "a = 1\nb = 2\n"})
    patch = repo.patch({"src/a.py": "a = 1\nb = 3\nc = 4\n", "src/new.py": "z = 0\n"})
    assert patched_paths(patch) == ["src/a.py", "src/new.py"]
    assert patch_stats(patch) == (2, 4)


def test_changed_lines_are_new_file_line_numbers(make_repo):
    base = "".join(f"line{i}\n" for i in range(1, 21))
    repo = make_repo({"src/a.py": base})
    after = base.replace("line5\n", "line5\nINSERTED\n").replace("line15\n", "")
    patch = repo.patch({"src/a.py": after})
    # INSERTED 是新文件第 6 行；删掉的 line15 记在它前面那一行上（原 line14，新文件第 15 行）
    assert changed_lines(patch) == {"src/a.py": {6, 15}}


def test_changed_lines_skips_deleted_files(make_repo):
    repo = make_repo({"src/a.py": "a = 1\n", "src/b.py": "b = 1\n"})
    patch = repo.patch({"src/a.py": None, "src/b.py": "b = 2\n"})
    assert changed_lines(patch) == {"src/b.py": {1}}


def test_changed_lines_on_a_toy_fix():
    from pathlib import Path

    fix = (Path(__file__).parent.parent / "tasks" / "toy-todostate" / "fix.patch").read_text()
    lines = changed_lines(fix)
    assert set(lines) == {"src/todostate/compat.py", "src/todostate/store.py"}
    assert lines["src/todostate/store.py"] == {35, 36}


def test_new_file_patch_applies(make_repo):
    from conftest import git

    repo = make_repo({"src/a.py": "a = 1\n"})
    patch = new_file_patch("tests/test_new.py", "def test_x():\n    pass")
    (repo.root.parent / "new.diff").write_text(patch)
    git(repo.root, "apply", str(repo.root.parent / "new.diff"))
    assert (repo.root / "tests/test_new.py").read_text() == "def test_x():\n    pass\n"
    assert patched_paths(patch) == ["tests/test_new.py"]


def test_only_tests_keeps_test_files_verbatim(make_repo):
    from freshrepro.patches import only_tests

    repo = make_repo({"src/a.py": "a = 1\n", "tests/test_a.py": "def test_a():\n    pass\n"})
    patch = repo.patch(
        {"src/a.py": "a = 2\n", "tests/test_a.py": "def test_a():\n    assert 1\n",
         "tests/conftest.py": "X = 1\n"}
    )  # fmt: skip
    kept = only_tests(patch)
    assert patched_paths(kept) == ["tests/conftest.py", "tests/test_a.py"]
    assert kept in patch or all(p.text in patch for p in split_patch(kept))
    assert only_tests("") == ""


def test_new_files_are_told_apart_from_edits_and_deletions():
    from freshrepro.patches import is_new_file, new_file_patch, split_patch

    added = new_file_patch("tests/test_new.py", "def test_x():\n    assert 1\n")
    edited = (
        "diff --git a/tests/test_ops.py b/tests/test_ops.py\n--- a/tests/test_ops.py\n"
        "+++ b/tests/test_ops.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    )
    deleted = (
        "diff --git a/tests/test_old.py b/tests/test_old.py\ndeleted file mode 100644\n"
        "--- a/tests/test_old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x = 1\n"
    )
    renamed = (
        "diff --git a/tests/test_a.py b/tests/test_b.py\nsimilarity index 100%\n"
        "rename from tests/test_a.py\nrename to tests/test_b.py\n"
    )
    empty = (
        "diff --git a/tests/data.txt b/tests/data.txt\nnew file mode 100644\n"
        "index 0000000..e69de29\n"
    )
    binary = (
        "diff --git a/tests/font.ttf b/tests/font.ttf\nnew file mode 100644\n"
        "index 0000000..1234567\nGIT binary patch\nliteral 4\nLcmZ?d00001\n\n"
    )
    parts = split_patch(added + edited + deleted + renamed + empty + binary)
    assert [is_new_file(p) for p in parts] == [True, False, False, False, True, True]


SUBMODULE = (
    "diff --git a/vendor/suite b/vendor/suite\nindex c3920c8723..a6df8f2063 160000\n"
    "--- a/vendor/suite\n+++ b/vendor/suite\n@@ -1 +1 @@\n"
    "-Subproject commit c3920c8723022901c6693d84c975b0770e6e47e7\n"
    "+Subproject commit a6df8f2063e562c3b71892364601597745f46c47\n"
)


def test_submodule_pointer_is_told_apart_from_files():
    """子模块的指针（mode 160000，“Subproject commit”）git apply 不碰，不算改了源码（4.5 复查）。"""
    from freshrepro.patches import is_submodule

    edited = (
        "diff --git a/src/a.py b/src/a.py\nindex 1111111..2222222 100644\n"
        "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    )
    added = (
        "diff --git a/vendor/new b/vendor/new\nnew file mode 160000\nindex 0000000..a6df8f2\n"
        "--- /dev/null\n+++ b/vendor/new\n@@ -0,0 +1 @@\n"
        "+Subproject commit a6df8f2063e562c3b71892364601597745f46c47\n"
    )
    parts = split_patch(SUBMODULE + edited + added)
    assert [is_submodule(p.text) for p in parts] == [True, False, True]
    # GitHub 的 pulls/<n>/files 只给块，没有文件头：只看内容
    github = "@@ -1 +1 @@\n-Subproject commit c3920c8\n+Subproject commit a6df8f2\n"
    assert is_submodule(github)
    assert not is_submodule("@@ -1 +1 @@\n-Subproject commit c3920c8\n+x = 2\n")
    assert not is_submodule("@@ -1 +1 @@\n-x = 1\n+x = 2\n") and not is_submodule("")


def _staged(repo, change) -> str:
    """change(仓库根目录) 改完以后 git diff 的输出（参数和 Repo.patch 一样），仓库回到 base。"""
    from conftest import git

    change(repo.root)
    git(repo.root, "add", "-A")
    diff = git(repo.root, "diff", "--cached", "--no-color", "--binary", "--no-ext-diff")
    git(repo.root, "reset", "-q", "--hard", repo.base)
    git(repo.root, "clean", "-qfdx")
    return diff


ODD_BASE = {
    "tests/sp ace.py": "a = 1\n",
    "tests/old name.py": "b = 1\n",
    "tests/café.py": "c = 1\n",
    "tests/a b/x.py": "d = 1\n",
    "tests/a b/z.py": "e = 1\n",
}
"""路径里有空格、非 ASCII 字符的文件，git diff 的写法各不一样。"""


def _odd_changes(root):
    (root / "tests/sp ace.py").write_text("a = 2\n")  # 改内容：--- / +++ 行末尾带一个 tab
    (root / "tests/old name.py").rename(root / "tests/new name.py")
    (root / "tests/café.py").rename(root / "tests/re né.py")  # 改名，路径带引号
    (root / "tests/a b/x.py").rename(root / "tests/a b/y.py")  # 块头里切不准在哪里分开
    (root / "tests/a b/z.py").chmod(0o755)  # 只改权限：没有 --- / +++ 行
    (root / "tests/data file.bin").write_bytes(b"\x00\x01bin")  # 二进制：也没有
    (root / "tests/empty one.txt").write_text("")  # 空文件：也没有
    (root / "tests/test_é.py").write_text("def test_e():\n    assert 1\n")
    (root / 'tests/we"ird\tname.py').write_text("f = 1\n")  # 引号、tab 按 C 的写法转义
    (root / "tests/back\\slash.py").write_text("g = 1\n")


def test_split_patch_handles_paths_git_quotes_or_spaces(make_repo):
    repo = make_repo(ODD_BASE)
    patch = _staged(repo, _odd_changes)
    assert '"b/tests/test_\\303\\251.py"' in patch  # git 真的加了引号
    parts = split_patch(patch)
    assert "".join(p.text for p in parts) == patch  # 一段都没丢
    assert sorted(p.paths for p in parts) == sorted(
        [
            ("tests/sp ace.py",),
            ("tests/new name.py", "tests/old name.py"),
            ("tests/café.py", "tests/re né.py"),
            ("tests/a b/x.py", "tests/a b/y.py"),
            ("tests/a b/z.py",),
            ("tests/data file.bin",),
            ("tests/empty one.txt",),
            ("tests/test_é.py",),
            ('tests/we"ird\tname.py',),
            ("tests/back\\slash.py",),
        ]
    )
    new = {p.paths[0] for p in parts if is_new_file(p)}
    assert new == {"tests/data file.bin", "tests/empty one.txt", "tests/test_é.py",
                   'tests/we"ird\tname.py', "tests/back\\slash.py"}  # fmt: skip
    lines = changed_lines(patch)
    assert lines["tests/test_é.py"] == {1, 2} and lines["tests/sp ace.py"] == {1}


def test_split_patch_never_drops_a_file():
    # 块头切不开、又没有别的路径行（不是 git 的输出）：整段照样留着，路径就用块头剩下的
    odd = "diff --git x y z\nold mode 100644\nnew mode 100755\n"
    (part,) = split_patch(odd)
    assert part.text == odd and part.paths == ("x y z",)
    # 第一个 diff --git 之前不属于任何文件的文字（git diff 不会有）不要
    edited = (
        "diff --git a/tests/t.py b/tests/t.py\n--- a/tests/t.py\n+++ b/tests/t.py\n"
        "@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    )
    assert [p.text for p in split_patch("note\n" + edited)] == [edited]
