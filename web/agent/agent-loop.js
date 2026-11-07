/**
 * ═══════════════════════════════════════════════════════════════════════════
 * 文件：agent/agent-loop.js
 * 角色：【核心循环】—— 整个 tool call 最重要的文件，建议第一个读
 *
 * 一次用户提问 = 一个“回合”。回合里可能有好几轮“问模型 → 执行工具”：
 *
 *   用户：“希望多齿、有硫配位”
 *     第 1 轮  ① 问模型          → ② 模型：请调用 search_ligands({donor_elements:["S"], min_denticity:2})
 *              ③ 程序执行搜索    → ④ 把候选列表交回
 *     第 2 轮  ① 带着结果再问模型 → ⑤ 模型：“找到 3 个候选：……”（没有再请求工具，回合结束）
 *
 *   用户：“那就第一个”
 *     第 1 轮  ② 模型：请调用 select_ligand({ligand_id:"L41"})
 *              ③ 程序真的选中 L41，界面变化 → ④ 交回 {ok:true, ...}
 *     第 2 轮  ⑤ 模型：“已选择 L41。”
 *     回合结束后：界面变了，照常触发该步骤的自动讲解
 *
 * 关键约束：
 *   - 模型说“已选择”之前，必须先收到 ok:true 的工具结果（提示词里也这样要求）
 *   - 每个回合最多 MAX_TOOL_ROUNDS 轮工具调用，防止模型反复调用停不下来
 *   - 清屏（chat.gen 变化）或点“停止”后，剩下的工具不再执行
 *
 * 读完本文件你应该理解：
 *   - messages 列表是怎么一步步变长的（每轮都把完整列表发给模型）
 *   - 为什么模型的 tool_calls 消息和工具结果都必须原样存进历史
 * ═══════════════════════════════════════════════════════════════════════════
 */
"use strict";

const MAX_TOOL_ROUNDS = 4;

async function runAgentTurn(question) {
  const gen = beginTurn();                 // 本回合的代号；清屏后 chat.gen 会变，旧回合据此作废
  const signal = chat.ctrl.signal;         // 点“停止”时 aborted 变为 true
  const log = $("#chat-log");
  chat.history.push({ role: "user", content: question, step: state.step });
  addBubble("user", question);
  let uiChanged = false;

  for (let round = 0; ; round++) {
    if (round >= MAX_TOOL_ROUNDS) {
      const text = `操作步骤较多，已暂停。界面当前在第 ${state.step} 步（${STEPS[state.step - 1]}），可以说“继续”。`;
      addBubble("ai", text);
      chat.history.push({role:"assistant", content:text, step:state.step});
      break;
    }
    const bubble = addBubble("ai");
    bubble.classList.add("typing");

    // ① 问模型：把完整 messages + 工具说明书发出去。
    //    💡 tool call 要点：模型没有记忆，每轮都要发完整历史（包括之前的请求单和工具结果）。
    //    达到上限直接暂停，避免额外请求诱发正文工具标记。
    const res = await requestModel({
      messages: chat.history,
      tools: TOOL_SCHEMAS,
      toolChoice: "auto",
      signal,
      onDelta: (text) => { if (gen === chat.gen) { const near = nearBottom(log); setBubble(bubble, text); follow(log, near); } },
    });
    if (gen !== chat.gen) return;          // 用户已清屏：这个回合作废

    // 模型不可用（断网、密钥失效）时，后端会返回离线预写文本。改用离线指令识别兜底。
    if (round === 0 && res.source === "fallback") {
      const reply = await offlineCommand(question);
      const text = reply || res.text;
      finishBubble(bubble, text, res);
      chat.history.push({ role: "assistant", content: text, reasoning_content: res.reasoning ?? undefined, step: state.step });
      break;
    }

    const calls = res.toolCalls || [];

    // 没有工具请求 = 模型给出了最终文字回复，回合结束。（⑤）
    if (!calls.length || res.stopped) {
      let text = res.text;
      if (res.mode === "explain" && text && !uiChanged) text = stripGuidance(text);
      if (!text && res.failed) text = "讲解服务暂时不可用，请继续操作左侧流程。";
      finishBubble(bubble, text, res);
      if (text) chat.history.push({ role: "assistant", content: text, reasoning_content: res.reasoning ?? undefined, step: state.step });
      break;
    }

    // ② 模型请求调用工具：把这条 assistant 消息原样存进历史。
    //    ⚠️ 坑：tool_calls 必须保留；下一轮的 tool 消息靠 tool_call_id 找到它，找不到 API 会报 400。
    //    ⚠️ 坑：DeepSeek 思考模式还要求原样回传 reasoning_content（后端会转发）。
    chat.history.push({
      role: "assistant", content: res.text || "", tool_calls: calls,
      reasoning_content: res.reasoning || undefined, step: state.step,
    });
    if (res.text.trim()) finishBubble(bubble, res.text, {}); else bubble.remove();   // 请求单通常没有正文

    for (const call of calls) {
      // ③ 程序校验并执行。点了“停止”就不再执行，但仍要给每张请求单一个回执，历史才完整。
      const result = signal.aborted
        ? { ok: false, error: "用户点击了停止，此操作未执行。", state: stateBrief() }
        : await executeTool(call, { isCancelled: () => gen !== chat.gen || signal.aborted });
      if (gen !== chat.gen) return;        // 执行期间（如加载体系数据时）用户清屏了
      if (result.ok && !result.unchanged && UI_CHANGING_TOOLS.has(call.function?.name)) uiChanged = true;
      showToolCall(call, result);

      // ④ 结果交回：role 必须是 "tool"，tool_call_id 必须和请求单的 id 一致。
      //    一张请求单里有几个 tool_call，就要有几条 tool 消息。
      chat.history.push({ role: "tool", tool_call_id: call.id, content: JSON.stringify(result), step: state.step });
    }
    if (signal.aborted) break;
    // 回到循环开头，带着工具结果再问一次模型 → 模型要么继续调工具，要么给出最终回复（⑤）
  }

  endTurn();
  // 界面因工具调用而变化：和点按钮一样，触发该步骤的自动讲解（已讲过的步骤不重复）
  if (uiChanged) narrate();
}

/** 在对话框里显示一条工具调用记录（默认折叠；展开可看到请求单和执行结果，便于学习和排查） */
function showToolCall(call, result) {
  const name = call.function?.name || "?";
  let args = {};
  try { args = JSON.parse(call.function?.arguments || "{}"); } catch { /* 残缺 JSON：结果里已有错误说明 */ }
  const argText = Object.values(args).map((v) => (Array.isArray(v) ? v.join("+") : String(v))).join("，");
  const verdict = result.ok ? "成功" : `未完成：${result.error}`;
  const { state: after, ...data } = result;
  const node = el(`<div class="tool-call ${result.ok ? "ok" : "err"}"><details>
      <summary><span class="tc-label">调用工具</span> <code>${esc(name)}</code>${argText ? `（${esc(argText)}）` : ""} → ${esc(verdict)}</summary>
      <pre></pre></details></div>`);
  node.querySelector("pre").textContent =
    `模型的请求单（tool_call）：\n${JSON.stringify({ id: call.id, name, arguments: args }, null, 2)}\n\n` +
    `程序的执行结果（作为 role:"tool" 交回模型）：\n${JSON.stringify(data, null, 2)}\n\n` +
    `执行后的界面状态：\n${JSON.stringify(after, null, 2)}`;
  const log = $("#chat-log"), near = nearBottom(log);
  log.append(node);
  follow(log, near);
}
