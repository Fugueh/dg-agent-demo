"""模拟模型（python -m ligand_demo --mock）：用几条规则冒充 DeepSeek。

══ 为什么要有它 ════════════════════════════════════════════════════════════
  · 没有 API key、没网的时候，也能把 tool call 的完整流程跑一遍、看清楚；
  · 它的输入输出格式和真模型 **完全一样**（同样读 messages，同样产出 tool_calls），
    所以前端的循环代码不需要区分真假模型。
  · 它当然不聪明：只认几种固定说法。真正理解自然语言的是 DeepSeek。

══ 它做的事，和真模型一模一样，只是用规则代替“理解” ═════════════════════════
  看 messages 的最后一条：
    · 是用户的话   → 决定要不要调工具；要调就产出一张“请求单”（tool_calls），正文为空
    · 是工具结果   → 根据结果说一句人话（成功就确认，失败就如实说原因）
════════════════════════════════════════════════════════════════════════════

由 ChatService 调用；接口与 DeepSeekClient 相同：
    with client.stream(messages, tools, tool_choice) as stream:
        for delta in stream: ...
        calls = stream.result.tool_calls
"""

import itertools
import json
import re
from typing import Any, Optional

from ligand_demo.config import Settings
from ligand_demo.llm.base import TextStream

METAL_WORDS = [  # (正则, 工具参数里的金属 key)
    (r"NpO2|NpO₂|镎酰|(?<![A-Za-z])Np(?![a-z])|镎", "NpO2"),
    (r"UO2|UO₂|铀酰|(?<![A-Za-z])U(?![A-Za-z])|铀", "UO2"),
    (r"Eu|铕", "Eu"),
    (r"Am|镅", "Am"),
    (r"Pu|钚", "Pu"),
]
ORDINALS = {"第一个": 0, "第二个": 1, "第三个": 2, "第四个": 3, "第1个": 0, "第2个": 1, "第3个": 2, "第4个": 3}
ACT_WORDS = r"选|用|换|切换|算|那就|就要|我要|确定|确认"


def _decide(q, messages):
    """根据用户的话，决定调哪个工具、传什么参数。返回 (工具名, 参数) 或 None。"""
    q = q.strip()
    # 提问（“为什么选 L06？”）不是指令：不改界面，但仍可以搜索推荐
    if re.search(r"不要|别|不选|为什么|是否|区别|比较|吗|？|\?", q):
        return _search_args(q)

    for word, idx in ORDINALS.items():  # “那就第一个”：从上一次搜索结果里找编号
        if word in q:
            cands = _last_candidates(messages)
            if cands and idx < len(cands):
                return "select_ligand", {"ligand_id": cands[idx]["id"]}
            return None

    # ⚠️ 中文和字母都算 \w，“选L06”里没有 \b 边界，所以用“前面不是字母”来判断
    m = re.search(r"(?<![A-Za-z])[Ll]\s*0*(\d{1,2})(?!\d)", q)
    if m and (re.search(ACT_WORDS, q) or re.fullmatch(r"[Ll]\s*0*\d{1,2}", q)):
        return "select_ligand", {"ligand_id": f"L{int(m.group(1)):02d}"}

    if re.search(r"下一步|继续|开始计算|往下", q):
        return "advance_step", {}

    if re.search(ACT_WORDS, q):
        for pattern, key in METAL_WORDS:
            if re.search(pattern, q):
                return "select_metal", {"metal": key}

    return _search_args(q)


def _search_args(q):
    if re.search(r"推荐|希望|想要|有没有|找|多齿|单齿|双齿|二齿|三齿|四齿|配位", q):
        args: dict[str, Any] = {}
        elems = [e for word, e in (("硫", "S"), ("氮", "N"), ("氧", "O")) if word in q]
        if elems:
            args["donor_elements"] = elems
        if "多齿" in q:
            args["min_denticity"] = 2
        for word, n in (("单齿", 1), ("双齿", 2), ("二齿", 2), ("三齿", 3), ("四齿", 4)):
            if word in q:
                args["denticity"] = n
        return "search_ligands", args
    return None


def _last_candidates(messages):
    for m in reversed(messages):
        if m.get("role") == "tool":
            try:
                res = json.loads(m.get("content") or "{}")
            except json.JSONDecodeError:
                continue
            if res.get("candidates"):
                return res["candidates"]
    return None


def _tool_name_of(messages, tool_msg):
    """找到这条工具结果对应的那张请求单，取出工具名。"""
    for m in reversed(messages):
        for tc in m.get("tool_calls") or []:
            if tc.get("id") == tool_msg.get("tool_call_id"):
                return tc["function"]["name"]
    return ""


def _describe_result(messages, tool_msg):
    name = _tool_name_of(messages, tool_msg)
    try:
        res = json.loads(tool_msg.get("content") or "{}")
    except json.JSONDecodeError:
        return "（模拟模型）工具结果无法解析。"
    if not res.get("ok"):
        return f"未完成：{res.get('error', '原因未知')}"
    if name == "search_ligands":
        cands = res.get("candidates") or []
        if not cands:
            return "目录里没有满足这些条件的配体，可以放宽条件再试。"
        lines = [f"{c['no']}. **{c['id']}** {c['name']}：{c['kappa']}" for c in cands]
        return (
            "按预置模型的实际配位元素和齿数筛选（不是结合性能排名）：\n\n"
            + "\n".join(lines)
            + "\n\n可以说“那就第一个”或“选择 "
            + cands[0]["id"]
            + "”。"
        )
    if name == "select_ligand":
        lig = res.get("ligand") or {}
        return f"已选择 {lig.get('id')}（{lig.get('name')}）。"
    if name == "select_metal":
        return f"已选择 {(res.get('metal') or {}).get('label')}。"
    if name == "advance_step":
        return f"已进入第 {res.get('to')} 步：{res.get('step_name')}。"
    return "已完成。"


def _plain_answer():
    return (
        "（模拟模型）我只认得几种固定说法，例如：“希望多齿、有硫配位”“那就第一个”“选择 L06”"
        "“选 Eu”“下一步”。连接 DeepSeek 后可以自由提问。"
    )


class MockClient:
    """规则模拟客户端；编号序列属于实例，不与其他服务共享。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._ids = itertools.count(1)

    def reachable(self) -> bool:
        return True

    def runtime_info(self) -> dict[str, Any]:
        return {"requested_model": self.settings.model}

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
    ) -> TextStream:
        return TextStream(lambda result: self._produce(messages, result, tools, tool_choice))

    def _produce(self, messages, result, tools=None, tool_choice=None):
        result.tool_calls = []
        result.reasoning_content = ""
        result.finish_reason = "stop"
        tool_names = {t["function"]["name"] for t in (tools or [])}
        allow_tools = bool(tool_names) and tool_choice != "none"
        last = messages[-1] if messages else {}

        if last.get("role") == "tool":
            # ⑤ 收到工具结果：说人话
            text = _describe_result(messages, last)
        elif last.get("role") == "user" and allow_tools:
            call = _decide(last.get("content") or "", messages)
            if call and call[0] in tool_names:
                # ② 产出“请求单”：和 DeepSeek 返回的格式一样，arguments 是 JSON 字符串
                result.tool_calls = [
                    {
                        "id": f"call_mock_{next(self._ids)}",
                        "type": "function",
                        "function": {"name": call[0], "arguments": json.dumps(call[1], ensure_ascii=False)},
                    }
                ]
                result.finish_reason = "tool_calls"
                return
            text = _plain_answer()
        else:
            text = _plain_answer()

        for chunk in re.findall(r".{1,8}", text, flags=re.S):
            yield chunk
