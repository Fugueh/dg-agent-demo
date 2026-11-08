"""不联网验证统一流的结果时机、异常、提前关闭和客户端资源释放。"""

import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ligand_demo.config import Settings
from ligand_demo.llm.base import TextStream
from ligand_demo.llm.deepseek import DeepSeekClient
from ligand_demo.llm.mock import MockClient


def unavailable(stream):
    try:
        stream.result
    except RuntimeError:
        return
    raise AssertionError("未完成的流不能发布最终结果")


def main():
    closed = []

    def produce(result):
        try:
            yield "正文"
            result.finish_reason = "stop"
        finally:
            closed.append(True)

    stream = TextStream(produce)
    unavailable(stream)
    assert next(stream) == "正文"
    stream.close()
    unavailable(stream)
    assert closed == [True]
    with TextStream(produce) as stream:
        assert list(stream) == ["正文"]
        assert stream.result.finish_reason == "stop"

    def failing(result):
        yield "部分正文"
        raise OSError("local failure")

    stream = TextStream(failing)
    try:
        list(stream)
    except OSError:
        pass
    else:
        raise AssertionError("流异常必须传给调用方")
    unavailable(stream)

    class Response:
        def __init__(self):
            self.closed = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.closed = True

        def __iter__(self):
            for event in [
                {"model": "returned", "choices": [{"delta": {"content": "正文", "reasoning_content": "思考"}}]},
                {"choices": [{"delta": {}, "finish_reason": "length"}]},
            ]:
                yield ("data: " + json.dumps(event) + "\n").encode()
            yield b"data: [DONE]\n"

    client = DeepSeekClient(Settings())
    response = Response()
    with patch("urllib.request.urlopen", return_value=response):
        with client.stream([]) as stream:
            assert list(stream) == ["正文"]
            result = stream.result
            assert result.reasoning_content == "思考"
            assert result.finish_reason == "length" and result.runtime == {"model": "returned"}
    assert response.closed
    response = Response()
    with patch("urllib.request.urlopen", return_value=response):
        with client.stream([]) as stream:
            assert next(stream) == "正文"
    assert response.closed
    unavailable(stream)
    mock = MockClient(Settings(mock=True))
    with mock.stream([], tool_choice="none") as stream:
        assert "模拟模型" in "".join(stream)
        assert stream.result.tool_calls == [] and stream.result.finish_reason == "stop"
    print("PASS: 统一流的完成结果、异常、提前关闭、模型响应元数据和连接释放")


if __name__ == "__main__":
    main()
