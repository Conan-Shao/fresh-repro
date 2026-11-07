"""check_toy_tasks.py 用的 pytest 插件：每个测试的每个阶段、每次收集失败各写一行 JSON。

用 `-p pytest_outcome_log` 加载，写到环境变量 OUTCOME_LOG 指定的文件。
"""

import json
import os

import pytest


def _write(record: dict) -> None:
    with open(os.environ["OUTCOME_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    _write(
        {
            "nodeid": report.nodeid,
            "when": report.when,
            "outcome": report.outcome,
            "exc_type": call.excinfo.typename if call.excinfo else None,
        }
    )
    return report


def pytest_collectreport(report):
    if report.failed:
        _write({"nodeid": report.nodeid, "when": "collect", "outcome": "failed", "exc_type": None})
