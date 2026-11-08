"""由 HTTP 层调用的对话服务：选择客户端或兜底文本，产出 tool call 和正文事件，不接触 HTTP。"""

import json
import logging
import re
import socket
import urllib.error
from typing import Optional

from ligand_demo.catalog import Catalog
from ligand_demo.config import Settings
from ligand_demo.llm.base import LLMClient
from ligand_demo.llm.deepseek import DeepSeekClient
from ligand_demo.llm.mock import MockClient
from ligand_demo.prompts import answer_mode, build_messages, fill, read_prompt

logger = logging.getLogger(__name__)


class ChatService:
    """每个配置快照拥有一个服务；可注入模型客户端以便无 HTTP 地验证事件。"""

    def __init__(self, settings: Settings, catalog: Catalog, client: Optional[LLMClient] = None) -> None:
        self.settings = settings
        self.catalog = catalog
        self.probe_client = DeepSeekClient(settings)
        self.client: LLMClient = (
            client if client is not None else (MockClient(settings) if settings.mock else self.probe_client)
        )

    def events(self, body):
        step = int(body.get("step") or 1)
        state = body.get("state") or {}
        history = body.get("messages") or []
        mode = answer_mode(history)
        # 工具只在用户提问时提供；自动讲解不需要改界面，不给工具
        tools = body.get("tools") if mode != "narrate" else None
        tool_choice = body.get("tool_choice") if body.get("tool_choice") in ("auto", "none") else "auto"
        return self._events(step, state, history, mode, tools, tool_choice)

    def _events(self, step, state, history, mode, tools, tool_choice):
        free_question = mode != "narrate"
        error = None
        if self.settings.mock and mode != "narrate":
            llm, source = self.client.stream, "mock"  # 模拟模型：规则代替 DeepSeek，接口完全相同
        elif not self.settings.is_offline() and not self.settings.mock:
            llm, source = self.client.stream, "deepseek"
        else:
            llm, source = None, None  # 离线；或模拟模式下的自动讲解 → 用预写文本
        if llm:
            if tools:
                logger.warning(f"→ {source}：{len(history)} 条消息，{len(tools)} 个工具，tool_choice={tool_choice}")
            try:
                messages = build_messages(
                    step,
                    state,
                    history,
                    mode,
                    self.catalog,
                    self.settings.prompts_dir,
                    self.client.runtime_info(),
                    bool(tools),
                )
                with llm(messages, tools, tool_choice) as stream:
                    for delta in stream:
                        yield dict(delta=delta)
                    result = stream.result
                if result.tool_calls:
                    # ② 模型请求调用工具：已在客户端流里拼完整，这里一次性发给前端去执行
                    yield dict(tool_calls=result.tool_calls, reasoning_content=result.reasoning_content or None)
                yield dict(
                    done=True,
                    source=source,
                    mode=mode,
                    runtime=self.client.runtime_info(),
                    reasoning_content=result.reasoning_content,
                    truncated=result.finish_reason == "length",
                )
                return
            except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, KeyError, json.JSONDecodeError) as e:
                error = f"{type(e).__name__}: {e}"[:200]
                logger.warning(f"LLM 调用失败，改用兜底讲解：{error}")
        if free_question:
            text = (
                read_prompt("fallback_question.md", self.settings.prompts_dir)
                or "当前为离线演示模式，自由提问需要连接 DeepSeek。"
            )
        else:
            text = fill(read_prompt(f"fallback_step{step}.md", self.settings.prompts_dir), state)
        for chunk in re.findall(r".{1,12}", text, flags=re.S):  # 分段推送，前端观感与在线一致
            yield dict(delta=chunk)
        yield dict(done=True, source="mock" if self.settings.mock else "fallback", mode=mode, error=error)
