"""直接测试对话服务事件与兜底，不启动 HTTP 服务器，不请求真实模型。"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ligand_demo.catalog import Catalog
from ligand_demo.chat import ChatService
from ligand_demo.config import Settings
from ligand_demo.llm.base import TextStream


def main():
    baseline = json.loads((ROOT / "docs/validation/package-refactor/phase1-http.json").read_text(encoding="utf-8"))
    for mode in ("offline", "mock"):
        settings = Settings(offline_only=mode == "offline", mock=mode == "mock")
        service = ChatService(settings, Catalog(settings.data_dir))
        for name in ("narrate", "question"):
            expected = [
                json.loads(line[5:]) for line in baseline[mode][name]["sse"].splitlines() if line.startswith("data:")
            ]
            assert list(service.events(baseline[mode][name]["request"])) == expected

    class Client:
        def __init__(self, fail=False):
            self.fail = fail
            self.closed = False
            self.tools = None

        def runtime_info(self):
            return {"requested_model": "test"}

        def reachable(self):
            return True

        def stream(self, messages, tools=None, tool_choice=None):
            self.tools = tools

            def produce(result):
                try:
                    yield "部分正文"
                    if self.fail:
                        raise OSError("local failure")
                    result.tool_calls = [
                        {"id": "call_test", "type": "function", "function": {"name": "advance_step", "arguments": "{}"}}
                    ]
                    result.reasoning_content = "思考"
                    result.finish_reason = "length"
                finally:
                    self.closed = True

            return TextStream(produce)

    settings = Settings(api_key="local-test")
    catalog = Catalog(settings.data_dir)
    client = Client()
    service = ChatService(settings, catalog, client)
    events = list(service.events({"messages": [{"role": "user", "content": "下一步"}]}))
    assert events[0] == {"delta": "部分正文"}
    assert events[1]["tool_calls"][0]["id"] == "call_test"
    assert events[1]["reasoning_content"] == "思考"
    assert events[-1]["truncated"] is True and events[-1]["source"] == "deepseek"
    assert client.closed
    client = Client(fail=True)
    events = list(
        ChatService(settings, catalog, client).events({"step": 2, "state": {"metal": {"label": "Eu³⁺", "charge": 3}}})
    )
    assert events[0] == {"delta": "部分正文"}
    assert events[-1] == {"done": True, "source": "fallback", "mode": "narrate", "error": "OSError: local failure"}
    assert "Eu" in "".join(event.get("delta", "") for event in events)
    assert client.closed and client.tools is None
    client = Client()
    events = ChatService(settings, catalog, client).events({"messages": [{"role": "user", "content": "下一步"}]})
    next(events)
    events.close()
    assert client.closed
    print("PASS: 无 HTTP 对话服务基准、工具事件、截断、部分正文后兜底和提前关闭")


if __name__ == "__main__":
    main()
