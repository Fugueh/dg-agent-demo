"""由 ChatService 调用的 DeepSeek 客户端：转发消息、拼接工具分片、收集思考及处理 DSML。"""

import itertools
import json
import logging
import socket
import urllib.error
import urllib.request
from typing import Any, Optional

from ligand_demo.config import Settings
from ligand_demo.llm import dsml
from ligand_demo.llm.base import TextStream

logger = logging.getLogger(__name__)


class DeepSeekClient:
    """连接与响应身份属于客户端实例，客户端不依赖本项目 HTTP 服务层。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # 最近一次响应仅对同一服务、模型及凭据生效；不把配置密钥暴露给前端。
        self.last_runtime: Optional[tuple[Any, dict[str, Any]]] = None
        self.dsml_ids = itertools.count(1)

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
    ) -> TextStream:
        return TextStream(lambda result: self._produce(messages, result, tools, tool_choice))

    def runtime_key(self):
        return (
            self.settings.base_url,
            self.settings.model,
            self.settings.api_key,
            bool(self.settings.mock),
            bool(self.settings.offline_only),
        )

    def runtime_info(self):
        info = {"requested_model": self.settings.model}
        cached = self.last_runtime
        if cached and cached[0] == self.runtime_key():
            info.update(cached[1])
        return info

    def _produce(self, messages, result, tools=None, tool_choice=None):
        """调用 {base_url}/chat/completions（stream=true），逐段产出正文。出错时抛异常。

        推理型模型（如 deepseek-flash / deepseek-reasoner）的思考过程走 reasoning_content，
        不显示，但同样占 max_tokens；max_tokens 设小了正文会在句中被截断（finish_reason = length）。

        结束后发布 stream.result：
          finish_reason      结束原因（"stop" / "length" / "tool_calls"）
          tool_calls         模型请求调用的工具（已拼接完整）；没有则为 []
          reasoning_content  思考内容；有 tool_calls 时前端要原样存下，下一轮回传
        """
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        payload = dict(
            model=self.settings.model,
            messages=messages,
            stream=True,
            temperature=self.settings.temperature,
            max_tokens=self.settings.max_tokens,
        )
        if tools:
            payload["tools"] = tools  # ① 把工具说明书一起发给模型
            if tool_choice:
                payload["tool_choice"] = tool_choice  # "auto"：模型自己决定；"none"：本轮禁止调工具
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.settings.api_key}"},
        )

        request_key = self.runtime_key()
        response_runtime = {}
        calls: dict[int, dict[str, Any]] = {}  # index -> 正在拼接的 tool_call
        reasoning = []
        text_filter = dsml.StreamFilter(self.dsml_ids)  # 兜底：模型把工具调用写进正文时截下来（见 dsml.py）
        with urllib.request.urlopen(req, timeout=self.settings.timeout_s) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                event = json.loads(data)
                for field in ("model", "system_fingerprint"):
                    if event.get(field) is not None:
                        response_runtime[field] = event[field]
                # 每次响应从空值开始，避免把上一响应的指纹误配到本次模型。
                self.last_runtime = (request_key, dict(response_runtime))
                result.runtime = dict(response_runtime)
                for ch in event.get("choices") or []:
                    result.finish_reason = ch.get("finish_reason") or result.finish_reason
                    delta = ch.get("delta") or {}
                    if delta.get("reasoning_content"):
                        reasoning.append(delta["reasoning_content"])
                    if delta.get("content"):
                        yield from text_filter.feed(delta["content"])
                    # ② 模型的“请求单”
                    # ⚠️ 坑：流式模式下，一个 tool_call 会被拆成很多片到达：
                    #   第一片带 id 和 function.name，后面每片只带 arguments 的一小段字符串。
                    #   要按 index 归到同一个 tool_call 里，把 arguments 逐段拼起来，流结束后才是完整 JSON。
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(
                            tc.get("index", 0),
                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name") and not slot["function"]["name"]:
                            slot["function"]["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
        yield from text_filter.finish()
        result.tool_calls = [calls[i] for i in sorted(calls)]
        if text_filter.calls:
            # ⚠️ 坑：DeepSeek V4 偶尔把工具调用写成正文里的 <｜DSML｜…> 标记，而不是 tool_calls 字段。
            # 这里把成功解析的调用补进 tool_calls（与原生调用去重），前端照常执行。
            result.tool_calls, added, dropped = dsml.merge_tool_calls(result.tool_calls, text_filter.calls)
            logger.warning(f"正文中的工具调用标记：转换 {added} 个，与原生 tool_calls 重复而丢弃 {dropped} 个")
        if text_filter.rejected:
            logger.warning(f"正文中有 {text_filter.rejected} 段工具调用标记不完整，未执行，已原样显示")
        result.markup_stats = {
            "native": len(calls),
            "converted": len(text_filter.calls),
            "rejected": text_filter.rejected,
        }
        result.reasoning_content = "".join(reasoning)

    def reachable(self):
        """GET {base_url}/models 探活（3 秒）；只说明网络与密钥可用，不保证后续调用成功。"""
        req = urllib.request.Request(
            self.settings.base_url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {self.settings.api_key}"}
        )
        try:
            with urllib.request.urlopen(req, timeout=3):
                return True
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
            return False
