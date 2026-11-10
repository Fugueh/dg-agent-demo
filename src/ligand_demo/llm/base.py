"""模型客户端公共协议与流结果；ChatService 消费正文后读取完整工具请求单。"""

from __future__ import annotations

from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol


@dataclass
class StreamResult:
    """一次响应的最终结果；正文通过迭代器逐段传出，不重复缓存。"""

    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reasoning_content: str = ""
    finish_reason: Optional[str] = None
    markup_stats: dict[str, int] = field(default_factory=dict)
    runtime: dict[str, Any] = field(default_factory=dict)


class TextStream(Iterator[str]):
    """一次性流；只有正常耗尽后才发布 result，提前关闭会释放连接。"""

    def __init__(self, produce: Callable[[StreamResult], Generator[str, None, None]]) -> None:
        self._result = StreamResult()
        self._iterator = produce(self._result)
        self._complete = False
        self._closed = False

    def __iter__(self) -> TextStream:
        return self

    def __next__(self) -> str:
        if self._closed:
            raise StopIteration
        try:
            return next(self._iterator)
        except StopIteration:
            self._complete = True
            self._closed = True
            raise
        except BaseException:
            self.close()
            raise

    @property
    def result(self) -> StreamResult:
        if not self._complete:
            raise RuntimeError("流尚未正常结束，不能读取最终结果")
        return self._result

    def close(self) -> None:
        self._closed = True
        self._iterator.close()

    def __enter__(self) -> TextStream:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


class LLMClient(Protocol):
    """真实与模拟客户端使用完全一致的调用接口。"""

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
    ) -> TextStream: ...

    def reachable(self) -> bool: ...

    def runtime_info(self) -> dict[str, Any]: ...
