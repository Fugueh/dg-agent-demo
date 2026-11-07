/**
 * ═══════════════════════════════════════════════════════════════════════════
 * 文件：agent/model-client.js
 * 角色：【和模型通信】—— 发一次请求，收一次回复
 *
 * 在 tool call 五步流程中的位置：第 ① 步发出、第 ② 步收回
 *
 * 浏览器 ──POST /api/chat──► server.py ──► DeepSeek（或 --mock 模拟模型）
 *        ◄──SSE 事件流─────
 *
 * 后端返回的事件（server.py 已把 DeepSeek 的格式整理好）：
 *   {"delta": "..."}                               正文的一小段，边收边显示
 *   {"tool_calls": [...], "reasoning_content"}     模型请求调用工具（已拼接完整，可直接执行）
 *   {"done": true, "source": "...", "mode": ...}   本次回复结束
 *
 * 💡 tool call 要点：一次回复要么是“正文”，要么是“工具请求单”（偶尔两者都有）。
 *   有 tool_calls 时 content 通常为空——模型这次不是在说话，而是在请程序办事。
 *
 * 读完本文件你应该理解：
 *   - 模型没有记忆：每次都要把完整的 messages 发过去
 *   - 每次请求都会带上最新的界面状态（stateSummary），模型因此知道刚才的工具调用改变了什么
 * ═══════════════════════════════════════════════════════════════════════════
 */
"use strict";

/**
 * 请求模型一次。
 * @param {object}   o
 * @param {Array}    o.messages    对话历史（含 tool_calls 和 tool 结果）
 * @param {Array}    [o.tools]     工具说明书；不给就是纯讲解
 * @param {string}   [o.toolChoice] "auto"（模型自己决定）或 "none"（本轮禁止调工具）
 * @param {AbortSignal} o.signal   点“停止”时中断
 * @param {function} [o.onDelta]   每收到一段正文就回调一次（参数是到目前为止的全文）
 * @returns {Promise<{text, toolCalls, reasoning, source, mode, error, truncated, stopped, failed}>}
 */
async function requestModel({ messages, tools = null, toolChoice = "auto", signal, onDelta }) {
  const res = { text: "", toolCalls: [], reasoning: null, source: "", mode: "", error: null,
                truncated: false, stopped: false, failed: false };
  try {
    const resp = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal,
      // 每次都发最新的步骤和状态：工具改了界面之后，后端会据此换成新步骤的提示词
      body: JSON.stringify({ step: state.step, state: stateSummary(), messages, tools, tool_choice: toolChoice }),
    });
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {           // SSE：每个事件以空行结尾
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 2);
        if (!line.startsWith("data:")) continue;
        const ev = JSON.parse(line.slice(5));
        if (ev.delta) { res.text += ev.delta; onDelta?.(res.text); }
        if (ev.tool_calls) { res.toolCalls = ev.tool_calls; res.reasoning = ev.reasoning_content || null; }
        if (ev.done && ev.runtime && ev.source !== "mock") updateRuntimeLabel(ev.runtime);
        if (ev.done) Object.assign(res, { reasoning: ev.reasoning_content ?? res.reasoning, source: ev.source, error: ev.error, truncated: !!ev.truncated, mode: ev.mode || "" });
      }
    }
  } catch (e) {
    if (e.name === "AbortError") res.stopped = true;
    else { res.failed = true; res.error = String(e); }
  }
  return res;
}
