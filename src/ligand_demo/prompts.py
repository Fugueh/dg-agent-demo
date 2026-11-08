"""由对话服务调用：拼提示词、判断轮次类型、保留工具回执和截断历史，不发送模型请求。"""

import json
import re


def fill(template, values):
    """{{a.b}} 占位符替换；缺的值写成"—"，不让模型或兜底文本看到裸占位符。"""

    def get(path):
        cur = values
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                return "—"
        return f"{cur:.2f}" if isinstance(cur, float) else str(cur)

    return re.sub(r"\{\{\s*([\w.]+)\s*\}\}", lambda m: get(m.group(1)), template)


# 操作求助的关键词：命中才允许给“请点击……”。其余提问按技术解释处理。
OP_WORDS = re.compile(
    r"怎么|如何|在哪|哪里|下一步|接下来|点哪|点击|按钮|操作|继续|卡住|没反应|打不开|"
    r"报错|错误|失败|无法|不了|怎么办|开始计算|导出|打印|全屏|清屏|设置|保存|重新开始|重来"
)


MODE_GUIDE = {
    "narrate": "【本轮类型：自动讲解】按步骤提示讲解，最后可以用一句话提示下一步。",
    "explain": (
        "【本轮类型：技术解释】用户只是问一个技术/概念问题，不是让你带他操作。"
        "只回答所问，禁止出现任何操作指令、下一步建议或催促；不要以“请点击……”结尾，"
        "不要出现“下一步”“继续”“接下来您可以”这类话。回答完即止。"
    ),
    "operate": (
        "【本轮类型：操作求助】用户遇到操作或界面问题。先直接回答问题，再给可执行步骤"
        "（按钮名/位置），最多 4 句；不要重复讲解原理，也不要长篇展开。"
    ),
}


def answer_mode(history):
    """判断这一轮的类型。

    💡 tool call 要点：工具循环的第 2、3 轮，messages 的最后一条是 role="tool"（工具结果），
    不是用户的话。这时仍要按“最近一条用户消息”判断类型，而不能当成自动讲解。
    """
    if not history or history[-1].get("role") not in ("user", "tool"):
        return "narrate"
    last_user = next((m for m in reversed(history) if m.get("role") == "user"), None)
    if last_user is None:
        return "narrate"
    return "operate" if OP_WORDS.search(str(last_user.get("content") or "")) else "explain"


HISTORY_LIMIT = 16  # 只带最近若干条消息，控制长度


def to_api_message(m):
    """把前端的一条历史消息整理成 OpenAI 兼容格式，只保留接口认识的字段。

    💡 tool call 要点：三种消息各有必须原样保留的字段——
      assistant：tool_calls（模型的“请求单”）；思考模式下还有 reasoning_content
      tool     ：tool_call_id（说明这是哪张请求单的回执）
    少了任何一个，下一轮请求都会报错。
    """
    role = m.get("role")
    content = m.get("content")
    content = None if content is None else str(content)[:4000]
    if role == "user":
        return {"role": "user", "content": content or ""}
    if role == "assistant":
        out = {"role": "assistant", "content": content or ""}
        if m.get("tool_calls"):
            out["tool_calls"] = m["tool_calls"]
            # ⚠️ 坑：DeepSeek 思考模式（deepseek-flash / v4 等）要求：
            # 带 tool_calls 的 assistant 消息，必须把它的 reasoning_content 原样回传，否则 400。
        if "reasoning_content" in m:
            out["reasoning_content"] = m["reasoning_content"]
        return out
    if role == "tool":
        return {"role": "tool", "tool_call_id": m.get("tool_call_id"), "content": content or ""}
    return None


TOOL_GUIDE = (
    "【本轮可调用工具】如果用户这句话是在要求推荐配体、选择配体、选择离子或进入下一步，"
    "调用对应工具，不要只用文字回答；上面“本轮类型”的说明只约束你的文字措辞，不禁止调用工具。"
    "工具成功后用一句话确认即可。"
)


def read_prompt(name, prompts_dir):
    p = prompts_dir / name
    return p.read_text(encoding="utf-8") if p.exists() else ""


def step_prompt(step, mode, prompts_dir):
    """自动讲解保留“引导”行；用户提问时删掉，避免模型顺手催下一步。"""
    text = read_prompt(f"step{step}.md", prompts_dir)
    if mode != "narrate":
        text = re.sub(r"(?m)^\s*[-*]?\s*（仅自动讲解时）引导[:：].*$", "", text)
    return text


def trim_history(history, limit=HISTORY_LIMIT):
    """取最近 limit 条消息，但不能把一组工具调用切成两半。

    ⚠️ 坑：每条 role="tool" 消息都必须紧跟在发出这个 tool_call 的 assistant 消息后面。
    如果截断点正好落在 tool 消息上，DeepSeek 会因为“找不到对应的 tool_call”而返回 400。
    所以截断点往前挪，直到不是 tool 消息为止。
    """
    start = max(0, len(history) - limit)
    while start > 0 and history[start].get("role") == "tool":
        start -= 1
    return history[start:]


def build_messages(step, state, history, mode, catalog, prompts_dir, runtime, with_tools=False):
    system = (
        read_prompt("system.md", prompts_dir)
        + "\n\n"
        + step_prompt(step, mode, prompts_dir)
        + "\n\n"
        + MODE_GUIDE[mode]
    )
    if with_tools:
        system += "\n\n" + TOOL_GUIDE
    # 配体目录：供模型识别编号和名称。推荐时由 search_ligands 工具在程序里按字段筛选，更可靠。
    catalog = [
        {k: l.get(k) for k in ("id", "name", "kappa", "denticity", "series", "client", "note")} for l in catalog.ligands
    ]
    system += "\n配体目录（识别编号与名称用；推荐请调用 search_ligands）：\n" + json.dumps(catalog, ensure_ascii=False)
    facts = "【当前演示状态（由前端提供，数值以此为准，不得改动或编造）】\n" + json.dumps(
        state, ensure_ascii=False, indent=1
    )
    facts += "\n\n【运行信息】\n" + json.dumps(runtime, ensure_ascii=False)
    msgs = [{"role": "system", "content": system}, {"role": "system", "content": facts}]
    for m in trim_history(history):
        api_m = to_api_message(m)
        # 普通的空消息丢掉；但带 tool_calls 的 assistant 消息 content 本来就可能为空，不能丢
        if api_m and (api_m.get("content") or api_m.get("tool_calls") or api_m["role"] == "tool"):
            msgs.append(api_m)
    if mode == "narrate":
        msgs.append({"role": "user", "content": f"请讲解第 {step} 步，并引导进入下一步。"})
    return msgs
