"""由 DeepSeekClient 调用的兜底：把模型写进正文里的“文本形式工具调用”转换成真正的 tool_calls。

══ 为什么需要它 ════════════════════════════════════════════════════════════
  正常情况下，DeepSeek 会把工具调用放在响应的 tool_calls 字段里（结构化 JSON）。
  但 DeepSeek V4 系列（包括 deepseek-flash）偶尔会把它内部的工具调用标记
  直接写进正文 content，例如：

      <｜DSML｜tool_calls>
      <｜DSML｜invoke name="select_ligand">
      <｜DSML｜parameter name="ligand_id" string="true">L06</｜DSML｜parameter>
      </｜DSML｜invoke>
      </｜DSML｜tool_calls>

  这是模型/接口那一侧没有把它解析成 tool_calls。不处理的话：
    · 用户在对话框里看到一堆乱码；
    · 工具根本没有执行，界面不动。

══ 处理规则 ════════════════════════════════════════════════════════════════
  · 流式输出时，正文照常放行；遇到标记就扣住，直到这一段标记完整闭合。
  · 闭合后逐个检查 <invoke>：
      完整且参数齐全   → 转换成 tool_call，这段标记不显示；
      参数残缺/有杂质  → 拒绝，不执行，这段标记原样显示（不吞内容，也不猜参数）。
  · 标记后面的正文继续放行（例如 “说明<invoke …/>后续说明” 会显示“说明后续说明”）。
  · 流结束时仍未闭合的标记：拒绝，原样显示。
  · 兼容 ｜DSML｜、||DSML||、| |DSML| | 等写法，以及没有 DSML 前缀的 <invoke>。
════════════════════════════════════════════════════════════════════════════
"""
import itertools
import json
import logging
import re

logger = logging.getLogger(__name__)

# “｜DSML｜”前缀：全角或半角竖线，中间可能有空格；也允许没有前缀
_P = r"\s*(?:[｜|][｜|\s]*DSML[｜|\s]*[｜|])?\s*"
# 可能是一段标记的开头（用于在正文里定位）
START = re.compile(r"<\s*/?\s*[｜|][｜|\s]*DSML[｜|\s]*[｜|]|<\s*(?:calls|tool_calls|toolcalls|function_calls)>|<\s*invoke\s+name=")
ORPHAN = re.compile(r"<\s*/\s*[｜|][｜|\s]*DSML[｜|\s]*[｜|]\s*(?:invoke|calls|tool_calls|toolcalls|function_calls)\s*>")
# 标记块的起始标签：外层包装（tool_calls / function_calls）或单独的 invoke
OPEN = re.compile(rf"<{_P}(calls|tool_calls|toolcalls|function_calls|invoke)\b")
INVOKE_SELF_CLOSING = re.compile(rf"<{_P}invoke\s+name=\"([^\"]+)\"\s*/>")
INVOKE_OPEN = re.compile(rf"<{_P}invoke\s+name=\"([^\"]+)\"\s*>")
INVOKE_CLOSE = re.compile(rf"</{_P}invoke\s*>")
INVOKE = re.compile(rf"<{_P}invoke\s+name=\"([^\"]+)\"\s*(?:/>|>(.*?)</{_P}invoke\s*>)", re.S)
PARAM = re.compile(rf"<{_P}parameter\s+name=\"([^\"]+)\"([^>]*)>(.*?)</{_P}parameter\s*>", re.S)

HOLD = 16        # 正文结尾若有“<”且离末尾不到这么多字符，先扣住，看下一片是不是标记开头
MAX_TAG = 64     # “<”后这么多字符内还认不出是标记，就当普通文字


def _block_end(buf):
    """buf 以一个标记开头。返回这段标记块结束的位置；还没收完返回 None；不是标记返回 -1。"""
    m = OPEN.match(buf)
    if not m:
        return None if (">" not in buf and len(buf) < MAX_TAG) else -1
    kind = m.group(1)
    if kind == "invoke":
        sc = INVOKE_SELF_CLOSING.match(buf)
        if sc:
            return sc.end()
        if not INVOKE_OPEN.match(buf):
            return None if ">" not in buf else -1
        close = INVOKE_CLOSE.search(buf)
        return close.end() if close else None
    close = re.compile(rf"</{_P}{kind}\s*>").search(buf)
    return close.end() if close else None


def _parse_invoke(name, body, ids):
    """解析一个 invoke 的参数。参数残缺或有多余内容时返回 None（拒绝执行）。"""
    args = {}
    body = body or ""
    for p in PARAM.finditer(body):
        pname, attrs, raw = p.groups()
        if re.search(r'string\s*=\s*"true"', attrs):
            args[pname] = raw
        else:
            try:
                args[pname] = json.loads(raw)
            except json.JSONDecodeError:
                args[pname] = raw.strip()
    if PARAM.sub("", body).strip():      # 去掉完整参数后还剩东西：有残缺的参数标签或杂质
        return None
    return {"id": f"call_text_{next(ids)}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def parse_block(block, ids=None):
    """解析一段完整闭合的标记块。返回 (可执行的 tool_calls, 被拒绝的原文)。"""
    ids = ids if ids is not None else itertools.count(1)
    calls, rejected = [], []
    m = OPEN.match(block)
    if m and m.group(1) != "invoke":                    # 外层包装：取出内部
        inner = block[m.end():]
        inner = inner[inner.find(">") + 1:] if ">" in inner else ""
        inner = re.sub(rf"</{_P}{m.group(1)}\s*>\s*$", "", inner)
    else:
        inner = block
    for inv in INVOKE.finditer(inner):
        call = _parse_invoke(inv.group(1), inv.group(2), ids)
        if call:
            calls.append(call)
        else:
            rejected.append(inv.group(0))
    leftover = INVOKE.sub("", inner).strip()            # 包装里不成形的 invoke 等
    if leftover:
        rejected.append(leftover)
    if not calls and not rejected:                      # 空包装，原样显示
        rejected.append(block)
    return calls, "\n".join(rejected)


class StreamFilter:
    """流式过滤器：正文照常放行，完整的工具调用标记截下来转换。

        f = StreamFilter()
        for delta in 正文增量:  yield from f.feed(delta)
        yield from f.finish()      # 结束后 f.calls 是解析出来的 tool_calls，f.rejected 是拒绝的个数
    """

    def __init__(self, ids=None):
        self.ids = ids if ids is not None else itertools.count(1)
        self.buf = ""
        self.calls = []
        self.rejected = 0

    def feed(self, delta):
        self.buf += delta
        yield from self._drain(final=False)

    def finish(self):
        yield from self._drain(final=True)

    def _drain(self, final):
        while self.buf:
            m = START.search(self.buf)
            if not m:
                # 没有标记。结尾若可能是半个标记（如“<｜DS”），先扣住
                cut = self.buf.rfind("<")
                if not final and cut >= 0 and len(self.buf) - cut < HOLD:
                    out, self.buf = self.buf[:cut], self.buf[cut:]
                else:
                    out, self.buf = self.buf, ""
                if out:
                    yield out
                return
            if m.start():
                yield self.buf[:m.start()]
                self.buf = self.buf[m.start():]
            orphan = ORPHAN.match(self.buf)
            if orphan:
                logger.warning(f"删除孤立 DSML 闭合标签：{orphan.group(0)!r}")
                self.buf = self.buf[orphan.end():]
                continue
            end = _block_end(self.buf)
            if end == -1:                    # 看着像、其实不是标记：放行一个字符继续找
                logger.warning(f"未知 DSML 标签：{self.buf[:200]!r}")
                yield self.buf[0]
                self.buf = self.buf[1:]
                continue
            if end is None:                  # 标记还没收完
                if final:                    # 流已结束仍未闭合：拒绝，原样显示
                    logger.warning(f"拒绝未闭合 DSML：{self.buf[:200]!r}")
                    self.rejected += 1
                    yield self.buf
                    self.buf = ""
                return
            block, self.buf = self.buf[:end], self.buf[end:]
            calls, rejected_text = parse_block(block, self.ids)
            self.calls += calls
            if rejected_text:
                self.rejected += 1
                logger.warning(f"拒绝 DSML：{rejected_text[:200]!r}")
                yield rejected_text


def merge_tool_calls(native, from_text):
    """把正文里解析出的调用补进原生 tool_calls，按（工具名, 参数）去重。

    ⚠️ 坑：模型有时同一个调用既放进 tool_calls 字段、又写进正文。
    直接拼接会执行两次（例如 advance_step 连推两步）。
    原生调用全部保留；正文里的调用只在“没出现过”时才补进去。
    """
    def signature(call):
        fn = call.get("function") or {}
        try:
            args = json.dumps(json.loads(fn.get("arguments") or "{}"), sort_keys=True, ensure_ascii=False)
        except json.JSONDecodeError:
            args = fn.get("arguments")  # type: ignore[assignment]  # 不是合法 JSON 时按原文比较
        return fn.get("name"), args

    seen = {signature(c) for c in native}
    merged, added, dropped = list(native), 0, 0
    for c in from_text:
        sig = signature(c)
        if sig in seen:
            dropped += 1
            continue
        seen.add(sig)
        merged.append(c)
        added += 1
    return merged, added, dropped
