"""后端 tool call 测试：起一个“假 DeepSeek”，检查后端服务（python -m ligand_demo serve）的转发是否正确。

    python tests/tool-call-server.py

检查：
  1. tools 随请求转发给模型
  2. 流式分片到达的 tool_calls 被按 index 拼完整，一次性发给前端
  3. 下一轮请求里，assistant 的 tool_calls、reasoning_content 和 tool 的 tool_call_id 被原样回传
  4. 最后一条是 tool 消息时，不会被误判成“自动讲解”
  5. 历史截断不会把 tool 消息和它的请求单切开
  6. --mock 模拟模型走完整流程
  7. 模型把工具调用写进正文（DeepSeek V4 的 DSML 标记）时，能截下并转换；与原生调用重复时去重
     （标记本身的各种边界情况见 tests/tool-markup.py）
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
RECEIVED = []  # 假 DeepSeek 收到的请求体


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeDeepSeek(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # /models 探活
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        RECEIVED.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        last = body["messages"][-1]
        if last["role"] == "user" and "随便" in last["content"]:
            # 模拟 DeepSeek V4 的毛病：工具调用被写进正文（DSML 标记），而且被切成碎片
            text = (
                "好的。<｜DSML｜tool_calls>\n<｜DSML｜invoke name=\"search_ligands\">\n</｜DSML｜invoke>\n"
                "<｜DSML｜invoke name=\"select_ligand\">\n<｜DSML｜parameter name=\"ligand_id\" string=\"true\">L06"
                "</｜DSML｜parameter>\n</｜DSML｜invoke>\n<｜DSML｜invoke name=\"search_ligands\">\n"
                "<｜DSML｜parameter name=\"min_denticity\" string=\"false\">2</｜DSML｜parameter>\n"
                "</｜DSML｜invoke>\n</｜DSML｜tool_calls>"
            )
            text = text.replace("｜DSML｜", "｜DSML｜ ").replace("tool_calls>", "calls>")
            chunks = [{"content": text[i : i + 5]} for i in range(0, len(text), 5)]
        elif last["role"] == "user" and "重复" in last["content"]:
            # 同一个 advance_step 既在 tool_calls 字段里，又写进了正文
            chunks = [
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_n",
                            "type": "function",
                            "function": {"name": "advance_step", "arguments": "{}"},
                        }
                    ]
                },
                {"content": '<｜DSML｜invoke name="advance_step"/>'},
            ]
        elif last["role"] == "user" and "小于" in last["content"]:
            chunks = [{"content": "ΔG <"}, {"content": " 0 表示取代反应自发。"}]
        elif last["role"] == "user":
            # 模拟真实 DeepSeek：思考内容 + 被拆成多片的 tool_call
            chunks = [
                {"reasoning_content": "用户要硫配位，"},
                {"reasoning_content": "调用搜索。"},
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_abc",
                            "type": "function",
                            "function": {"name": "search_ligands", "arguments": ""},
                        }
                    ]
                },
                {"tool_calls": [{"index": 0, "function": {"arguments": '{"donor_'}}]},
                {"tool_calls": [{"index": 0, "function": {"arguments": 'elements": ["S"]}'}}]},
            ]
        else:
            chunks = [{"reasoning_content": "最终回复思考"}, {"content": "找到 L41"}, {"content": "。"}]
        for c in chunks:
            ev = {
                "model": "deepseek-returned-test",
                "system_fingerprint": "fp_test",
                "choices": [{"index": 0, "delta": c, "finish_reason": None}],
            }
            self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def sse(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read().decode()
    return [json.loads(line[5:]) for line in raw.split("\n\n") if line.startswith("data:")]


def start_server(args):
    port = free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(HERE / "src"), env.get("PYTHONPATH")) if p)
    p = subprocess.Popen(
        [sys.executable, "-m", "ligand_demo", "serve", "--port", str(port), *args],
        cwd=HERE,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1)
            return p, f"http://127.0.0.1:{port}"
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise SystemExit("python -m ligand_demo serve 没有启动")


def main():
    up_port = free_port()
    threading.Thread(
        target=ThreadingHTTPServer(("127.0.0.1", up_port), FakeDeepSeek).serve_forever, daemon=True
    ).start()
    cfg = Path(tempfile.mkdtemp()) / "config.json"
    cfg.write_text(json.dumps({"base_url": f"http://127.0.0.1:{up_port}", "model": "fake", "api_key": "sk-test"}))
    tools = [
        {"type": "function", "function": {"name": "search_ligands", "parameters": {"type": "object", "properties": {}}}}
    ]
    proc, url = start_server(["--config", str(cfg)])
    try:
        initial = json.load(urllib.request.urlopen(url + "/api/status"))
        assert initial["model"] == "fake" and initial["system_fingerprint"] is None
        # 第 1 轮：用户提问
        history = [{"role": "user", "content": "希望有硫配位", "step": 1}]
        events = sse(
            url + "/api/chat", {"step": 1, "state": {}, "messages": history, "tools": tools, "tool_choice": "auto"}
        )
        sent = RECEIVED[-1]
        status = json.load(urllib.request.urlopen(url + "/api/status"))
        assert status["model"] == "deepseek-returned-test" and status["requested_model"] == "fake"
        assert status["system_fingerprint"] == "fp_test"
        assert next(e for e in events if e.get("done"))["runtime"]["model"] == "deepseek-returned-test"
        assert sent["tools"] == tools and sent["tool_choice"] == "auto", "tools 没有转发"
        tc = next(e for e in events if "tool_calls" in e)
        assert tc["tool_calls"] == [
            {
                "id": "call_abc",
                "type": "function",
                "function": {"name": "search_ligands", "arguments": '{"donor_elements": ["S"]}'},
            }
        ], tc
        assert tc["reasoning_content"] == "用户要硫配位，调用搜索。"
        print("PASS: tools 已转发；分片的 tool_calls 已拼成完整 JSON；reasoning_content 已收集")

        # 第 2 轮：带着请求单和工具结果再问
        history += [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": tc["tool_calls"],
                "reasoning_content": tc["reasoning_content"],
                "step": 1,
            },
            {"role": "tool", "tool_call_id": "call_abc", "content": '{"ok": true}', "step": 1},
        ]
        events = sse(url + "/api/chat", {"step": 1, "state": {}, "messages": history, "tools": tools})
        sent = RECEIVED[-1]["messages"]
        assert any(
            "【运行信息】" in m.get("content", "")
            and "deepseek-returned-test" in m["content"]
            and "fp_test" in m["content"]
            for m in sent
        )
        a, t = sent[-2], sent[-1]
        assert (
            a["role"] == "assistant"
            and a["tool_calls"] == tc["tool_calls"]
            and a["reasoning_content"] == tc["reasoning_content"]
        ), a
        assert t == {"role": "tool", "tool_call_id": "call_abc", "content": '{"ok": true}'}, t
        assert not any(m["role"] == "user" and "请讲解" in m["content"] for m in sent), "工具结果被误判成自动讲解"
        assert "".join(e.get("delta", "") for e in events) == "找到 L41。"
        assert next(e for e in events if e.get("done"))["mode"] == "explain"
        assert next(e for e in events if e.get("done"))["reasoning_content"] == "最终回复思考"
        history.append({"role": "assistant", "content": "找到 L41。", "reasoning_content": "最终回复思考"})
        sse(url + "/api/chat", {"step": 1, "state": {}, "messages": history, "tools": tools})
        assert (
            next(m for m in RECEIVED[-1]["messages"] if m.get("content") == "找到 L41。")["reasoning_content"]
            == "最终回复思考"
        )
        print("PASS: 第 2 轮原样回传 tool_calls / reasoning_content / tool_call_id，模式判断正确")

        # 模型把工具调用写进正文（DSML）：要截下来、转换成 tool_calls，用户看不到标记
        events = sse(
            url + "/api/chat",
            {"step": 1, "state": {}, "messages": [{"role": "user", "content": "你随便选一个配体"}], "tools": tools},
        )
        shown = "".join(e.get("delta", "") for e in events)
        assert shown == "好的。", repr(shown)
        calls = next(e for e in events if "tool_calls" in e)["tool_calls"]
        assert [(c["function"]["name"], json.loads(c["function"]["arguments"])) for c in calls] == [
            ("search_ligands", {}),
            ("select_ligand", {"ligand_id": "L06"}),
            ("search_ligands", {"min_denticity": 2}),
        ], calls
        events = sse(
            url + "/api/chat",
            {"step": 1, "state": {}, "messages": [{"role": "user", "content": "小于零什么意思"}], "tools": tools},
        )
        assert "".join(e.get("delta", "") for e in events) == "ΔG < 0 表示取代反应自发。"
        assert not any("tool_calls" in e for e in events)
        print("PASS: 正文里的 DSML 工具调用被截下并转换；正常文字里的“<”不受影响")
        events = sse(
            url + "/api/chat",
            {"step": 1, "state": {}, "messages": [{"role": "user", "content": "重复一下"}], "tools": tools},
        )
        calls = next(e for e in events if "tool_calls" in e)["tool_calls"]
        assert [c["id"] for c in calls] == ["call_n"], calls
        assert "".join(e.get("delta", "") for e in events) == ""
        print("PASS: 原生 tool_calls 与正文标记重复时只执行一次")
    finally:
        proc.kill()

    from dataclasses import replace

    sys.path.insert(0, str(HERE / "src"))
    from ligand_demo.config import Settings
    from ligand_demo.llm.deepseek import DeepSeekClient

    server = DeepSeekClient(Settings(model="a", base_url="http://test", api_key="test"))
    server.last_runtime = (server.runtime_key(), {"model": "returned", "system_fingerprint": "fp"})
    assert server.runtime_info()["model"] == "returned"
    server.settings = replace(server.settings, model="b")
    assert server.runtime_info() == {"requested_model": "b"}
    print("PASS: 响应身份进入状态接口、done事件及下一轮运行信息；切换配置不泄露旧身份")
    hist = [{"role": "user", "content": str(i)} for i in range(14)]
    hist += [
        {"role": "assistant", "tool_calls": [{"id": "x"}]},
        {"role": "tool", "tool_call_id": "x"},
        {"role": "tool", "tool_call_id": "y"},
        {"role": "assistant", "content": "ok"},
    ]
    from ligand_demo.prompts import trim_history

    trimmed = trim_history(hist, limit=3)
    assert trimmed[0]["role"] == "assistant" and trimmed[0].get("tool_calls"), trimmed[0]
    print("PASS: 历史截断不会把 tool 消息和它的请求单切开")

    # --mock：不需要密钥
    proc, url = start_server(["--mock", "--config", str(cfg.parent / "none.json")])
    try:
        assert json.load(urllib.request.urlopen(url + "/api/status"))["llm"] == "mock"
        schema = [{"type": "function", "function": {"name": n}} for n in ("search_ligands", "select_ligand")]
        h = [{"role": "user", "content": "希望多齿、有硫配位"}]
        ev = sse(url + "/api/chat", {"step": 1, "state": {}, "messages": h, "tools": schema})
        call = next(e for e in ev if "tool_calls" in e)["tool_calls"][0]
        assert call["function"]["name"] == "search_ligands"
        h += [
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(
                    {"ok": True, "candidates": [{"no": 1, "id": "L41", "name": "菲啰啉-P=S", "kappa": "κ⁴ S,N,N,S"}]}
                ),
            },
            {"role": "assistant", "content": "找到 L41"},
            {"role": "user", "content": "那就第一个"},
        ]
        ev = sse(url + "/api/chat", {"step": 1, "state": {}, "messages": h, "tools": schema})
        call = next(e for e in ev if "tool_calls" in e)["tool_calls"][0]
        assert json.loads(call["function"]["arguments"]) == {"ligand_id": "L41"}
        ev = sse(url + "/api/chat", {"step": 1, "state": {}, "messages": h, "tools": schema, "tool_choice": "none"})
        assert not any("tool_calls" in e for e in ev), "tool_choice=none 时不应调用工具"
        print("PASS: --mock 模拟模型能搜索、能解析“第一个”、遵守 tool_choice=none")
    finally:
        proc.kill()


if __name__ == "__main__":
    main()
