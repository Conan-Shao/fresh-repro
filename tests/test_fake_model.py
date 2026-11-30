"""scripts/fake_model.py：录 fixtures 用的假模型，两种流式接口照脚本回话。"""

import importlib.util
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("fake_model", ROOT / "scripts" / "fake_model.py")
fm = importlib.util.module_from_spec(_spec)
sys.modules["fake_model"] = fm
_spec.loader.exec_module(fm)

TURN = {
    "thinking": "hmm",
    "text": "Reading",
    "tools": [{"name": "read", "input": {"file_path": "a.py"}}],
    "usage": {"input": 300, "cache_read": 1200, "output": 50, "reasoning": 20},
}


def test_anthropic_events_follow_the_messages_stream():
    events = fm.anthropic_events(TURN, 3)
    names = [n for n, _ in events]
    assert names[0] == "message_start" and names[-2:] == ["message_delta", "message_stop"]
    assert names.count("content_block_start") == names.count("content_block_stop") == 3
    starts = [d["content_block"]["type"] for n, d in events if n == "content_block_start"]
    assert starts == ["thinking", "text", "tool_use"]
    deltas = [d["delta"] for n, d in events if n == "content_block_delta"]
    assert {"type": "input_json_delta", "partial_json": '{"file_path": "a.py"}'} in deltas
    usage = events[0][1]["message"]["usage"]
    assert (usage["input_tokens"], usage["cache_read_input_tokens"]) == (300, 1200)
    delta = events[-2][1]
    assert delta["delta"]["stop_reason"] == "tool_use" and delta["usage"]["output_tokens"] == 50
    # 停住的那轮只到第一块的开头
    stalled = fm.anthropic_events({**TURN, "stall": True}, 0)
    assert [n for n, _ in stalled] == ["message_start", "content_block_start"]


def test_openai_chunks_report_both_usage_spellings_unless_told_not_to():
    chunks = fm.openai_chunks(TURN, 0)
    assert chunks[-2]["choices"][0]["finish_reason"] == "tool_calls"
    call = [c for c in chunks if c["choices"] and "tool_calls" in c["choices"][0]["delta"]][0]
    assert call["choices"][0]["delta"]["tool_calls"][0]["function"]["name"] == "read"
    usage = chunks[-1]["usage"]
    assert (usage["prompt_tokens"], usage["completion_tokens"]) == (1500, 50)
    assert (usage["prompt_cache_hit_tokens"], usage["prompt_cache_miss_tokens"]) == (1200, 300)
    assert usage["prompt_tokens_details"] == {"cached_tokens": 1200}
    assert usage["completion_tokens_details"] == {"reasoning_tokens": 20}
    omit = {**TURN, "usage": {**TURN["usage"], "omit": ["prompt_tokens_details"]}}
    assert "prompt_tokens_details" not in fm.openai_chunks(omit, 0)[-1]["usage"]


@pytest.fixture
def server(tmp_path):
    started = []

    def start(turns):
        log = tmp_path / "requests.jsonl"
        srv, script = fm.serve(turns, log)
        started.append((srv, script))
        return f"http://127.0.0.1:{srv.server_address[1]}", log

    yield start
    for srv, script in started:
        fm.shutdown(srv, script)


def _post(url: str, body: dict, headers: dict | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _sse(data: bytes) -> list[dict]:
    return [
        json.loads(line[6:])
        for line in data.decode().split("\n")
        if line.startswith("data: ") and line != "data: [DONE]"
    ]


def test_server_answers_both_apis_in_order_and_logs_without_keys(server):
    base, log = server([{"text": "one", "usage": {"input": 1}}, {"text": "two"}])
    tools = [{"name": "read"}]
    status, data = _post(f"{base}/anthropic/v1/messages", {"tools": tools}, {"x-api-key": "k"})
    assert status == 200 and _sse(data)[2]["delta"]["text"] == "one"
    status, data = _post(f"{base}/v1/chat/completions", {}, {"Authorization": "Bearer k"})
    assert status == 200 and _sse(data)[1]["choices"][0]["delta"]["content"] == "two"
    assert data.rstrip().endswith(b"data: [DONE]")
    # 轮数用完了：回一句 SCRIPT ERROR，日志里记 error
    _, data = _post(f"{base}/v1/chat/completions", {})
    assert "SCRIPT ERROR" in _sse(data)[1]["choices"][0]["delta"]["content"]
    rows = [json.loads(line) for line in log.read_bytes().split(b"\n") if line]
    assert [r["turn"] for r in rows] == [0, 1, 2] and rows[0]["tools"] == ["read"]
    assert "error" in rows[2] and "error" not in rows[0]
    assert not any(k.lower() in ("x-api-key", "authorization") for r in rows for k in r["headers"])


def test_server_refuses_tools_the_harness_did_not_offer(server):
    turns = [
        {"tools": [{"name": "bash", "input": {}}]},
        {"tools": [{"name": "nope", "input": {}, "offered": False}]},
    ]
    base, log = server(turns)
    _, data = _post(f"{base}/anthropic/v1/messages", {"tools": [{"name": "read"}]})
    assert "SCRIPT ERROR" in json.dumps(_sse(data))
    _, data = _post(f"{base}/anthropic/v1/messages", {"tools": [{"name": "read"}]})
    assert '"name": "nope"' in json.dumps(_sse(data))
    rows = [json.loads(line) for line in log.read_bytes().split(b"\n") if line]
    assert "tools not offered" in rows[0]["error"] and "error" not in rows[1]


def test_server_splits_tracks_by_session_and_returns_errors(server):
    turns = [
        {"text": "main 1"},
        {"text": "sub 1", "track": "sub1"},
        {"text": "main 2"},
    ]
    base, _ = server(turns)
    url = f"{base}/anthropic/v1/messages"

    def ask(session: str) -> str:
        _, data = _post(url, {}, {"x-deepseek-harness-session-id": session})
        return _sse(data)[2]["delta"]["text"]

    assert [ask("parent"), ask("child"), ask("parent")] == ["main 1", "sub 1", "main 2"]
    error = {"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}}
    base, _ = server([{"status": 429, "sticky": True, "error": error}])
    for _ in range(2):  # sticky：一直回同一轮
        status, data = _post(f"{base}/anthropic/v1/messages", {})
        assert status == 429 and json.loads(data) == error
