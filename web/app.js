/* 前端掌控流程状态。DeepSeek 负责讲解，并可以通过工具调用（tool call）操作界面：
   模型只能“请求”调用 web/agent/tool-schemas.js 里列出的四个工具，
   真正执行的是本文件里的业务动作层（selectLigand / selectMetal / advanceStep / searchLigands），
   按钮、下拉菜单和聊天共用这一套。整体说明见 docs/HOW_TOOL_CALL_WORKS.md。 */
"use strict";

const STEPS = ["输入配体", "选择离子", "构建模型", "计算方案", "执行计算", "结果解析", "导出报告"];
const EXAMPLES = [
  { label: "L19 四甲基脲", q: "CN(C)C(=O)N(C)C" },
  { label: "L04", q: "L04" },
  { label: "L44", q: "L44" },
  { label: "苯（未预置）", q: "c1ccccc1" },
];
const S2_IDEAL = { Eu: 12, Am: 12, Pu: 6, NpO2: 2, UO2: 0 };

const state = { step: 1, maxStep: 1, query: "", ligand: null, metal: null, system: null, ran: false };
let LIGANDS = [], METALS = [], LIGAND_BY_ID = {};
const chat = { history: [], busy: false, narrated: new Set() };

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? "—" : Number(v).toFixed(d));
const sign = (v, d = 2) => (v === null || v === undefined ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d));
const metalOf = (key) => METALS.find((m) => m.key === key);
const SUP = { 1: "", 2: "²", 3: "³", 4: "⁴" };
const core = (M) => ({ UO2: "UO₂", NpO2: "NpO₂" }[M.key] || M.key);           // 不带电荷的金属核
const chg = (M) => `${SUP[M.charge]}⁺`;
const hydrateF = (M) => `[${core(M)}(H₂O)${M.n_hydrate}]${chg(M)}`;
const complexF = (M, L, k) => `[${core(M)}(${L.id})${M.n_hydrate - k ? `(H₂O)${M.n_hydrate - k}` : ""}]${chg(M)}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

async function getJSON(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

function el(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

function fmtDuration(s) {
  if (!s && s !== 0) return "—";
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h ? `${h} 小时 ${m} 分` : `${Math.max(m, 1)} 分钟`;
}

/* 自由文本里的 flags 用"；"分隔，这里只做显示用的拆分 */
function splitFlags(flags) {
  // "配合物: a；b；配体: c" -> ["配合物：a", "配合物：b", "配体：c"]，每条都带上所属物种
  let who = "";
  return (flags || "").split("；").map((s) => s.trim()).filter(Boolean).map((s) => {
    const m = s.match(/^(配合物|水合物|配体)\s*[:：]\s*(.*)$/);
    if (m) { who = m[1]; s = m[2]; }
    return who ? `${who}：${s}` : s;
  });
}
/* ---------- 发给 DeepSeek 的状态摘要（字段名与 prompts/fallback_*.md 的 {{占位符}} 一致） ---------- */
function deviations(sys) {
  const out = [];
  const roles = [["配合物", sys.complex], ["水合物", sys.hydrate], ["配体", sys.ligand_species]];
  for (const [who, s] of roles) {
    if (s.opt_functional && s.opt_functional !== "PBE0") out.push(`${who}几何与校正用 ${s.opt_functional}（PBE0 会落入电子转移态）`);
    if (s.opt_solvent && !s.opt_solvent.startsWith("SMD")) out.push(`${who}几何与校正用 ${s.opt_solvent}（避开 SMD 势能面尖点）`);
    if (s.freq_type === "NumFreq") out.push(`${who}用数值频率（解析 Hessian 不可靠）`);
    if (s.PCD) out.push(`${who}单点裁剪了线性相关的辅助基（PCD）`);
  }
  return out;
}

function compareSummary() {
  const per = state.ligand?.systems || {};
  const rows = METALS.filter((m) => per[m.key]).map((m) => ({ key: m.key, label: m.label, dG: per[m.key].dG_aq, usable: per[m.key].usable }));
  if (!rows.length) return {};
  const sorted = [...rows].sort((a, b) => a.dG - b.dG);
  const me = rows.find((r) => r.key === state.metal?.key);
  const ddG = me ? rows.filter((r) => r.key !== me.key).map((r) => ({ vs: r.label, ddG: +(me.dG - r.dG).toFixed(2) })) : [];
  return {
    dG_aq: Object.fromEntries(rows.map((r) => [r.label, r.dG])),
    strongest: sorted[0].label, weakest: sorted.at(-1).label,
    ddG_vs_others: ddG,
    ddG_text: me ? `${me.label} 相对其他离子的 ΔΔG：` + ddG.map((d) => `${d.vs} ${sign(d.ddG)}`).join("，") + " kcal/mol（负值表示更偏向 " + me.label + "）。" : "",
  };
}

function stateSummary() {
  const L = state.ligand, M = state.metal, S = state.system;
  const out = { step: state.step, step_name: STEPS[state.step - 1], note: "演示数据为预计算结果" };
  // 配体目录由后端附在系统提示词里（server.py build_messages），这里不再重复发送
  if (L) out.ligand = { id: L.id, name: L.name, formula: L.formula, smiles: L.smiles, kappa: L.kappa, denticity: L.denticity, donor_elem: L.donor_elem, note: L.note || undefined };
  if (M) out.metal = { label: M.label, charge: M.charge, mult: M.mult, config: M.config, n_hydrate: M.n_hydrate, family: M.family };
  if (S) {
    const sh = S.coordination?.shell || [];
    const dist = (k) => sh.filter((s) => s.kind === k).map((s) => `${s.element} ${s.r.toFixed(2)} Å`);
    const dev = deviations(S);
    out.system = {
      complex_job: S.complex_job, n_water: S.n_water, cn: S.coordination?.cn,
      donor_dist: dist("ligand").join("、") || "—", water_dist: dist("water").length ? `${dist("water").length} 个，${Math.min(...sh.filter((s) => s.kind === "water").map((s) => s.r)).toFixed(2)}–${Math.max(...sh.filter((s) => s.kind === "water").map((s) => s.r)).toFixed(2)} Å` : "无",
      usable: S.usable, flags: S.flags || undefined,
      usable_text: S.usable === "Y" ? "四个物种均通过检查（优化收敛、无显著虚频、自旋态正确）。" : `注意：本体系标为 CHECK，原因：${S.flags}。结论可用，但报告中需注明。`,
      deviations: dev, deviations_text: dev.length ? dev.join("；") + "。" : "无，完全按标准方案计算。",
      rank_in_metal: S.rank_in_metal,
    };
    if (state.step >= 5) {
      out.system.time_text = [["配合物", S.complex], ["水合物", S.hydrate], ["配体", S.ligand_species]]
        .map(([w, s]) => `${w} 几何优化+频率 ${fmtDuration(s.time_opt_s)}、单点 ${fmtDuration(s.time_sp_s)}`).join("；");
    }
    if (state.step >= 6) {
      Object.assign(out.system, S.reaction);
      out.compare = compareSummary();
    }
  }
  return out;
}
/* ---------- 对话框 ---------- */
/* 用户往上翻看时不强行拉回底部；只有本来就在底部附近才跟随新内容 */
function nearBottom(log) { return log.scrollHeight - log.scrollTop - log.clientHeight < 48; }
function follow(log, wasNear) { if (wasNear) log.scrollTop = log.scrollHeight; }

function setBubble(b, text) {
  const body = b.querySelector(".md") || b;
  if (b.classList.contains("ai")) body.innerHTML = window.renderMarkdown(text);   // renderMarkdown 先整体转义
  else body.textContent = text;
}

function addBubble(role, text = "") {
  const log = $("#chat-log"), wasNear = nearBottom(log);
  const b = el(`<div class="bubble ${role === "user" ? "me" : "ai"}">${role === "user" ? "" : '<div class="md"></div>'}</div>`);
  setBubble(b, text);
  log.append(b);
  follow(log, wasNear || role === "user");
  return b;
}

/* 技术解释的回答不允许以“请点击/下一步”收尾；只删末尾的引导句，不动正文 */
function stripGuidance(text) {
  const re = /(请|可以|建议|下一步|接下来|现在|然后)[^。！？!?]{0,30}(点击|点选|进入|继续|查看|打开|选择|执行|操作)|^\s*(下一步|请点击|请选择)/;
  const parts = String(text).split(/(?<=[。！？!?\n])/);
  while (parts.length && !parts[parts.length - 1].trim()) parts.pop();
  let guard = 0;
  while (parts.length && guard++ < 4 && re.test(parts[parts.length - 1].trim())) parts.pop();
  return parts.join("").trim();
}


/* ═══════════════════════════════════════════════════════════════════════════
 * 业务动作层（Actions）
 *
 * 在 tool call 里的位置：工具真正“干活”的地方（第 ③ 步的最后一环）。
 *
 *   界面按钮 ─┐
 *   下拉菜单 ─┼──►  selectLigand / selectMetal / advanceStep / searchLigands  ──► state ──► go() 重新渲染
 *   聊天工具 ─┘        （只改 state、只做校验，不直接碰 DOM）
 *
 * 为什么这样分：
 *   以前“选配体”有两条路径（下拉菜单、聊天正则），各写各的，行为不一致；
 *   pickMetal 直接操作第 2 步面板上的按钮，换到别的步骤调用就会改错地方。
 *   现在所有入口都调用同一个函数，校验规则只写一份，模型也绕不过去。
 *
 * 返回值统一为 { ok: true, ... } 或 { ok: false, error: "具体原因" }，
 * 工具执行器会把它原样交给模型。
 * ═══════════════════════════════════════════════════════════════════════════ */

function stateBrief() {
  return {
    step: state.step, step_name: STEPS[state.step - 1],
    ligand: state.ligand?.id || null, metal: state.metal?.key || null,
    calculation_replayed: state.ran,
  };
}

/** 换了配体：下游的离子、体系、计算回放全部作废 */
function resetDownstream() {
  state.metal = null; state.system = null; state.ran = false; state.maxStep = 1;
  metalLoadSeq++;                                    // 正在加载的旧体系作废（见 selectMetal）
  chat.narrated.clear();
}

function selectLigand(L, { how = "", query = null } = {}) {
  if (!L) return { ok: false, error: "配体不存在。" };
  if (state.ligand?.id !== L.id) resetDownstream();
  state.ligand = L;
  state.query = query ?? L.id;
  L.how = how;
  go(1, { speak: false });
  return { ok: true, ligand: { id: L.id, name: L.name, kappa: L.kappa, denticity: L.denticity } };
}

function selectLigandById(id, how) {
  const L = LIGAND_BY_ID[String(id || "").toUpperCase()];
  if (!L) return { ok: false, error: `目录中没有 ${id}。编号不是连续的，可用 search_ligands 查找。` };
  return selectLigand(L, { how });
}

/* 加载体系 JSON 是异步的。用户快速连点 A、B 两个离子时，A 的请求可能比 B 晚返回，
   如果不处理，界面会显示离子 B、体系数据却是 A。每次加载记一个序号，返回时不是最新的就丢弃。 */
let metalLoadSeq = 0;

/**
 * @param {string} key  离子 key
 * @param {object} [o]
 * @param {() => boolean} [o.isCancelled]  由聊天工具调用时传入：加载期间用户清屏或点了停止，就不再落到界面上
 */
async function selectMetal(key, { isCancelled } = {}) {
  const M = metalOf(key);
  if (!M) return { ok: false, error: `没有离子 ${key}。可选：${METALS.map((m) => m.key).join("、")}。` };
  const L = state.ligand;
  if (!L) return { ok: false, error: "尚未选择配体，请先选择配体。" };
  if (!L.systems?.[M.key]) return { ok: false, error: `${L.id} 没有与 ${M.label} 的预计算体系。` };
  if (state.metal?.key === M.key && state.system) {
    return { ok: true, unchanged: true, metal: { key: M.key, label: M.label } };
  }
  const seq = ++metalLoadSeq;
  let system;
  try {
    system = await getJSON(`data/systems/${M.key}_${L.id}.json`);
  } catch (e) {
    return { ok: false, error: `体系数据加载失败：${e.message}` };
  }
  if (seq !== metalLoadSeq) return { ok: false, error: "这次选择已被更新的操作取代。" };
  if (isCancelled?.()) return { ok: false, error: "对话已清空或已停止，这次选择没有生效。" };
  state.metal = M; state.system = system; state.ran = false; state.maxStep = 2;
  go(2, { speak: false });
  return { ok: true, metal: { key: M.key, label: M.label } };
}

/** 能否进入下一步。按钮的 disabled 和 advance_step 工具都用它，规则只写这一份。 */
function canAdvance() {
  if (state.step >= STEPS.length) return { ok: false, reason: "已经是最后一步（导出报告）。" };
  if (state.step === 1 && !state.ligand) return { ok: false, reason: "尚未选择配体。" };
  if (state.step === 2 && !(state.metal && state.system)) return { ok: false, reason: "尚未选择金属离子。" };
  if (state.step === 5 && !state.ran) return { ok: false, reason: "计算日志回放尚未完成，请稍候。" };
  return { ok: true };
}

function advanceStep({ speak = true } = {}) {
  const check = canAdvance();
  if (!check.ok) return { ok: false, error: `不能进入下一步：${check.reason}` };
  const from = state.step;
  go(from + 1, { speak });
  return { ok: true, from, to: state.step, step_name: STEPS[state.step - 1] };
}

/** 按配位信息筛选配体。只读，不改界面。 */
async function searchLigands({ query, donor_elements = [], exclude_elements = [], min_denticity, denticity,
                               series, client_only = false, limit = 4 } = {}) {
  const pick = (l, i) => ({
    no: i + 1, id: l.id, name: l.name, kappa: l.kappa, denticity: l.denticity,
    donor_elements: l.metadata?.donor_elements || [], series: l.series, client: !!l.client, note: l.note || undefined,
  });
  if (query) {                                       // 按 SMILES / 编号 / 名称精确匹配（后端可用 RDKit 规范化）
    const r = await getJSON("/api/match", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query }) });
    if (!r.matched) {
      return { ok: true, total_matched: 0, candidates: [],
        basis: r.reason === "invalid_smiles" ? "无法解析该 SMILES。" : "该结构不在预置目录中，没有预计算结果。" };
    }
    return { ok: true, total_matched: 1, candidates: [pick(LIGAND_BY_ID[r.ligand_id], 0)], basis: `按${r.how}匹配` };
  }
  const has = (l, e) => (l.metadata?.donor_elements || []).includes(e);
  const hits = LIGANDS.filter((l) =>
    donor_elements.every((e) => has(l, e)) &&
    !exclude_elements.some((e) => has(l, e)) &&
    (min_denticity == null || l.denticity >= min_denticity) &&
    (denticity == null || l.denticity === denticity) &&
    (!series || l.series === series) &&
    (!client_only || l.client));
  return {
    ok: true, total_matched: hits.length,
    candidates: hits.slice(0, Math.min(Math.max(limit, 1), 6)).map(pick),
    basis: "按预置模型的实际配位元素（donor_elements）和齿数筛选，不是结合性能排名。",
  };
}

/* ═══════════════════════════════════════════════════════════════════════════
 * 离线兜底：没有模型时，用正则识别几种明确的指令，调用上面同一套动作
 * （在线时由模型通过工具调用完成，不走这里）
 * ═══════════════════════════════════════════════════════════════════════════ */

function resolveLigandSelection(question, catalog) {
  const q = question.trim();
  if (/不要|别选|不选|不使用|不计算|不想|取消|为什么|是否|能否|比较|区别|推荐|怎么样|如何|吗|？|\?/.test(q)) return null;
  if (/^(?:请)?(?:帮我|给我)?(?:随便|任意|随机)(?:选|选择)(?:一)?个配体[。！!\s]*$/.test(q)) {
    const ligand = catalog.find(l => l.id === 'L06') || catalog[0];
    return ligand ? {ligand} : {error:'当前配体目录为空。'};
  }
  const direct = /^(?:(?:好的|好|行)[，,\s]*)?(?:那就|那|就|确定|确认|我选|我要|请)?(?:帮我|给我)?(?:选择|选用|选|使用|用|计算|算|换成|切换到)?\s*L\s*0*\d{1,2}(?!\d)/i.test(q)
    || /^(?:请)?(?:帮我|给我)?(?:选择|选用|选|使用|用|计算|算|换成|切换到)/.test(q);
  const bare = /^L\s*0*\d{1,2}$/i.test(q) || catalog.some(l => l.name === q);
  if (!direct && !bare) return null;
  const ids = [...q.matchAll(/\bL\s*0*(\d{1,2})(?!\d)/gi)].map(m => 'L' + Number(m[1]).toString().padStart(2,'0'));
  const names = catalog.filter(l => q.includes(l.name)).map(l => l.id);
  const targets = [...new Set([...ids,...names])];
  if (!targets.length) return null;
  if (targets.length > 1) return {error:'一次只能选择一个配体，请明确指定一个编号。'};
  const ligand = catalog.find(l => l.id === targets[0]);
  return ligand ? {ligand} : {error:'预置目录中没有 ' + targets[0] + '，请从配体下拉菜单选择。'};
}

/** 识别并执行一条离线指令。认得就执行并返回回复文本；不认得返回 null。 */
async function offlineCommand(question) {
  const q = question.trim();
  const sel = resolveLigandSelection(q, LIGANDS);
  if (sel) {
    if (sel.error) return sel.error;
    const r = selectLigand(sel.ligand, { how: "聊天指定" });
    return r.ok ? `已选择 ${sel.ligand.id}（${sel.ligand.name}），左侧已同步。` : r.error;
  }
  if (/^(请)?(继续|下一步|进入下一步|开始计算)[。！!\s]*$/.test(q)) {
    const r = advanceStep();
    return r.ok ? `已进入第 ${r.to} 步：${r.step_name}。` : r.error;
  }
  if (!/推荐|希望|想要|多齿|硫配位/.test(q) || /不要|不含|排除|不希望/.test(q)) return null;
  const donor_elements = [["硫", "S"], ["氮", "N"], ["氧", "O"]].filter(([w]) => q.includes(w)).map(([, s]) => s);
  const exact = [["单齿", 1], ["双齿", 2], ["二齿", 2], ["三齿", 3], ["四齿", 4]].find(([w]) => q.includes(w));
  const r = await searchLigands({ donor_elements, min_denticity: /多齿/.test(q) ? 2 : undefined, denticity: exact?.[1] });
  if (!r.candidates.length) return "目录中没有同时满足这些配位条件的配体，请调整条件。";
  return "按预置模型的配位信息推荐（不是结合性能排名）：\n\n" +
    r.candidates.map((c) => `• ${c.id} ${c.name}：${c.kappa}${c.note ? "；" + c.note : ""}`).join("\n\n") +
    `\n\n可以说“选择 ${r.candidates[0].id}”，再说“下一步”。`;
}

/* ═══════════════════════════════════════════════════════════════════════════
 * 对话入口
 *   在线（DeepSeek 或模拟模型）→ 用户提问交给 runAgentTurn（web/agent/agent-loop.js），模型通过工具操作界面
 *   离线                        → 先试 offlineCommand，认不出再用预写文本
 *   自动讲解（question 为空）    → 不给工具，只讲解
 * ═══════════════════════════════════════════════════════════════════════════ */

/** 当前是否有模型可用（决定用户提问走工具调用还是离线兜底） */
function modelAvailable() { return chat.llm === "online" || chat.llm === "mock"; }

/** 开始一轮对话：锁住输入框，准备“停止”按钮。返回本轮的代号 gen。 */
function beginTurn() {
  chat.busy = true;
  chat.ctrl = new AbortController();
  $("#chat-send").disabled = true;
  $("#chat-stop").hidden = false;
  return (chat.gen = (chat.gen || 0) + 1);           // 清屏会让 gen 变化，旧回合的回调据此作废
}

function endTurn() {
  chat.busy = false;
  chat.ctrl = null;
  $("#chat-send").disabled = false;
  $("#chat-stop").hidden = true;
}

/** 给一个 AI 气泡收尾：去掉打字动画，加上来源说明 */
function finishBubble(bubble, text, res) {
  setBubble(bubble, text || (res.stopped ? "（已停止）" : ""));
  bubble.classList.remove("typing");
  const notes = [];
  if (res.source === "fallback") notes.push(`离线讲解${res.error ? "（DeepSeek 未连通）" : ""}`);
  if (res.source === "mock") notes.push("模拟模型");
  if (res.truncated) notes.push("回答达到长度上限被截断，可在 config.json 调大 max_tokens");
  if (res.stopped) notes.push("已停止生成");
  if (notes.length) bubble.append(el(`<span class="src">${esc(notes.join("　·　"))}</span>`));
}

async function askLLM({ question = null } = {}) {
  if (chat.busy) return;
  if (question && /^(?:你是|你用的是|你调用的是|当前是|具体|到底是)?(?:哪个|什么|哪一个)(?:模型|型号|版本)[？?。\s]*$/.test(question.trim())) {
    // 身份属于运行事实，直接读取状态，避免模型忽略系统信息或沿用旧回答。
    try {
      const info = await getJSON("/api/status");
      const text = info.llm === "mock" ? "当前是本地模拟模型（--mock），未调用 DeepSeek。" : info.llm === "offline" ? "当前为离线讲解，未调用模型。" : identityText(info);
      addBubble("user", question); addBubble("ai", text);
      chat.history.push({role:"user",content:question,step:state.step},{role:"assistant",content:text,step:state.step});
      if (info.llm === "online") updateRuntimeLabel(info);
      return;
    } catch { /* 状态读取失败则交给正常对话处理，不编造版本。 */ }
  }
  if (question && modelAvailable()) return runAgentTurn(question);
  if (question) {
    const reply = await offlineCommand(question);
    if (reply) {
      addBubble("user", question); addBubble("ai", reply);
      chat.history.push({ role: "user", content: question, step: state.step }, { role: "assistant", content: reply, step: state.step });
      return;
    }
  }
  const gen = beginTurn();
  if (question) {
    chat.history.push({ role: "user", content: question, step: state.step });
    addBubble("user", question);
  }
  const bubble = addBubble("ai");
  bubble.classList.add("typing");
  const log = $("#chat-log");
  const res = await requestModel({
    messages: question ? chat.history : [],
    signal: chat.ctrl.signal,
    onDelta: (text) => { if (gen === chat.gen) { const near = nearBottom(log); setBubble(bubble, text); follow(log, near); } },
  });
  if (gen !== chat.gen) return;                       // 已清屏：这条回复丢弃
  let text = res.text;
  // 技术提问的兜底：模型若仍在末尾加了“请点击…”，这里去掉（流式过程中已显示，收尾时纠正）
  if (res.mode === "explain" && text) text = stripGuidance(text);
  if (!text && res.failed) text = "讲解服务暂时不可用，请继续操作左侧流程。";
  finishBubble(bubble, text, res);
  if (text) chat.history.push({ role: "assistant", content: text, reasoning_content: res.reasoning ?? undefined, step: state.step });
  endTurn();
}

function clearChat() {
  chat.ctrl?.abort();
  chat.gen = (chat.gen || 0) + 1;
  chat.history = [];
  endTurn();
  $("#chat-log").replaceChildren();
  addBubble("ai", "对话已清空。左侧流程不受影响，可以继续操作或提问。");
}

/* 每步首次到达时讲解一次；回退再前进不重复讲 */
function narrate() {
  if (state.step === 2 && !state.metal) return;      // 未选离子时状态里全是“—”，等选了再讲
  if (chat.busy) return;                             // 正在回答别的问题：这次不插话
  const key = `${state.step}|${state.ligand?.id}|${state.metal?.key}`;
  if (chat.narrated.has(key)) return;
  chat.narrated.add(key);
  askLLM();
}

/* ---------- 步骤条与导航 ---------- */
function renderSteps() {
  $("#steps").replaceChildren(...STEPS.map((t, i) => {
    const n = i + 1;
    const cls = n === state.step ? "cur" : n < state.maxStep || (n <= state.maxStep && n !== state.step) ? "done" : "";
    const li = el(`<li class="${cls}"><span class="n">${n}</span><span class="t">${t}</span></li>`);
    if (n <= state.maxStep && n !== state.step) {
      li.style.cursor = "pointer";
      li.title = `回到第 ${n} 步`;
      li.tabIndex = 0;
      li.onclick = () => go(n);
      li.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(n); } };
    }
    if (n === state.step) li.setAttribute("aria-current", "step");
    return li;
  }));
}

const RENDER = {};
function go(step, { speak = true } = {}) {
  state.step = step;
  state.maxStep = Math.max(state.maxStep, step);
  renderSteps();
  const panel = $("#panel");
  panel.replaceChildren();
  RENDER[step](panel);
  observeReactionEquations(panel);
  panel.scrollTop = 0;
  panel.focus({ preventScroll: true });
  if (speak && step > 1) narrate();
}

function actions(...btns) {
  const div = el(`<div class="actions"></div>`);
  div.append(...btns);
  return div;
}
function btn(label, onClick, { ghost = false, disabled = false } = {}) {
  const b = el(`<button type="button" class="${ghost ? "ghost" : ""}">${esc(label)}</button>`);
  b.disabled = disabled;
  b.onclick = onClick;
  return b;
}

/* ---------- 第 1 步：输入配体 ---------- */
/* smiles-drawer 2.x：SmiDrawer.draw 的目标必须是 CSS 选择器字符串；结构式区域固定白底，用浅色主题 */
function draw2D(canvas, smiles, onError) {
  if (!canvas) return;
  canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
  const sd = new SmilesDrawer.SmiDrawer({ width: canvas.width, height: canvas.height, bondThickness: 1.1, padding: 18 });
  sd.draw(smiles, "#" + canvas.id, "light", () => {}, onError);
}

RENDER[1] = (panel) => {
  panel.append(el(`<div>
    <h2>第 1 步　输入配体 SMILES</h2>
    <p class="lede">输入配体的 SMILES（也可输入预置配体编号，如 L19）。系统校验格式、渲染结构式，并检查是否有预计算结果。</p>
    <label for="smi" class="muted">配体 SMILES</label>
    <div class="row" style="flex-wrap:nowrap"><input id="smi" type="text" autocomplete="off" spellcheck="false" placeholder="例如 CN(C)C(=O)N(C)C"><button id="smi-go" type="button">识别</button></div>
    <div class="examples" id="examples"><span class="muted" style="font-size:12px">示例：</span></div>
    <div id="smi-msg"></div>
    <div class="grid2" style="margin-top:14px" id="lig-view" hidden>
      <canvas class="canvas2d" id="smi-canvas" width="420" height="315" aria-label="配体二维结构式"></canvas>
      <dl class="kv" id="lig-info"></dl>
    </div>
  </div>`));
  const input = $("#smi", panel);
  input.value = state.query;
  const select = el(`<select aria-label="配体目录"><option value="">选择配体：编号 · 名称 · 配位标签</option>${LIGANDS.map(l => `<option value="${esc(l.id)}">${esc(l.id + ' · ' + l.name + ' · ' + l.kappa + (l.client ? ' · ★甲方指定' : ''))}</option>`).join('')}</select>`);
  select.value = state.ligand?.id || '';
  select.onchange = () => { if (select.value) { input.value = select.value; identify(); } };
  $('#examples', panel).append(select);
  for (const ex of EXAMPLES) $("#examples", panel).append(btn(ex.label, () => { input.value = ex.q; identify(); }, { ghost: true }));
  $("#smi-go", panel).onclick = identify;
  input.onkeydown = (e) => { if (e.key === "Enter") identify(); };
  panel.append(actions(btn("下一步：选择金属离子", () => advanceStep(), { disabled: !canAdvance().ok })));
  if (state.ligand) showLigand(state.ligand, state.ligand.how);
};

function showLigand(L, how) {
  $("#lig-view").hidden = false;
  draw2D($("#smi-canvas"), L.smiles, () => {});
  const n = Object.keys(L.systems || {}).length;
  $("#lig-info").innerHTML = `
    <dt>编号</dt><dd class="mono">${esc(L.id)}</dd>
    <dt>名称</dt><dd>${esc(L.name)}</dd>
    <dt>分子式</dt><dd class="mono">${esc(L.formula)}</dd>
    <dt>规范 SMILES</dt><dd class="mono" style="word-break:break-all">${esc(L.smiles)}</dd>
    <dt>配位方式</dt><dd>${esc(L.kappa)}（${L.denticity} 齿）</dd>
    <dt>预计算体系</dt><dd>${n} 种离子</dd>
    ${how ? `<dt>匹配方式</dt><dd class="muted">${esc(how)}</dd>` : ""}`;
  $("#smi-msg").innerHTML = `<div class="msg ok">已匹配到预计算体系 ${esc(L.id)}，可以继续。</div>`;
}

async function identify() {
  const q = $("#smi").value.trim();
  const msg = $("#smi-msg");
  if (!q) { msg.innerHTML = `<div class="msg err">请输入 SMILES 或配体编号。</div>`; return; }
  state.query = q;
  const r = await getJSON("/api/match", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query: q }) });
  const next = $(".actions button", $("#panel"));
  if (!r.matched) {
    state.ligand = null; resetDownstream();
    next.disabled = true;
    renderSteps();
    if (r.reason === "invalid_smiles") {
      $("#lig-view").hidden = true;
      msg.innerHTML = `<div class="msg err">无法解析该 SMILES，请检查格式（括号、环闭合编号、芳香原子小写）。</div>`;
      return;
    }
    const can = $("#smi-canvas");
    $("#lig-view").hidden = false;
    $("#lig-info").innerHTML = r.canonical ? `<dt>规范 SMILES</dt><dd class="mono">${esc(r.canonical)}</dd><dt>InChIKey</dt><dd class="mono">${esc(r.inchikey)}</dd>` : "";
    draw2D(can, r.canonical || q, () => { $("#lig-view").hidden = true; });
    msg.innerHTML = `<div class="msg err"><b>该体系暂无预计算结果。</b>格式校验通过，但它不在演示数据库中。真实计算（结构构建、几何优化、频率与高精度单点）需提交技术支持完成，通常需数天超算机时。</div>`;
    addBubble("ai", "这个配体不在当前配体目录中。您可以选择目录中的配体，例如 L19。");
    return;
  }
  selectLigand(LIGAND_BY_ID[r.ligand_id], { how: r.how, query: q });   // 和聊天工具走同一个动作
  narrate();
}

/* ---------- 第 2 步：选择金属离子 ---------- */
RENDER[2] = (panel) => {
  panel.append(el(`<div>
    <h2>第 2 步　选择金属离子</h2>
    <p class="lede">选择要研究的离子。反应物取其水合离子：Eu³⁺、Am³⁺、Pu⁴⁺ 为八水合，UO₂²⁺、NpO₂⁺ 为赤道面五水合。</p>
    <div class="metals" id="metals" role="group" aria-label="金属离子"></div>
  </div>`));
  const box = $("#metals", panel);
  for (const m of METALS) {
    const has = !!state.ligand.systems?.[m.key];
    const b = el(`<button type="button" class="metal" aria-pressed="${state.metal?.key === m.key}">
      <span class="sym">${m.label}</span><span class="fam">${m.family}</span>
      <span class="meta">${m.config}　2S+1 = ${m.mult}</span>
      <span class="meta">${hydrateF(m)}</span></button>`);
    b.disabled = !has;
    b.onclick = () => pickMetal(m);
    box.append(b);
  }
  panel.append(actions(btn("上一步", () => go(1), { ghost: true }), btn("下一步：构建配合物模型", () => advanceStep(), { disabled: !canAdvance().ok })));
};

async function pickMetal(m) {
  const r = await selectMetal(m.key);                 // 和聊天工具走同一个动作
  if (r.ok) narrate();
  else if (!/取代/.test(r.error)) addBubble("ai", r.error);
}
/* ---------- 第 3 步：构建配合物模型 ---------- */
let viewer = null;
function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

function show3D(container, xyz, coord) {
  if (viewer) { viewer.clear(); viewer = null; }
  viewer = $3Dmol.createViewer(container, { backgroundColor: cssVar("--stage") || "#e4e9ee", antialias: true });
  viewer.addModel(xyz, "xyz");
  viewer.setStyle({}, { stick: { radius: 0.13, colorscheme: "Jmol" }, sphere: { scale: 0.22, colorscheme: "Jmol" } });
  if (coord) {
    const metal = coord.metal_index;
    viewer.setStyle({ index: metal }, { sphere: { radius: 0.62, color: cssVar("--metal") } });
    const donors = coord.shell.filter((s) => s.kind === "ligand").map((s) => s.index);
    if (donors.length) viewer.setStyle({ index: donors }, { stick: { radius: 0.13, colorscheme: "Jmol" }, sphere: { radius: 0.42, color: cssVar("--donor") } });
    const atoms = viewer.getModel().selectedAtoms({});
    const M = atoms.find((a) => a.index === metal);
    for (const s of coord.shell) {
      const A = atoms.find((a) => a.index === s.index);
      if (!M || !A || s.kind === "yl") continue;
      viewer.addCylinder({ start: { x: M.x, y: M.y, z: M.z }, end: { x: A.x, y: A.y, z: A.z }, radius: 0.045, dashed: true, fromCap: 1, toCap: 1,
        color: s.kind === "ligand" ? cssVar("--donor") : "#8a97a5" });
    }
  }
  viewer.zoomTo();
  viewer.render();
  if (!reduceMotion) viewer.spin("y", 0.4);
}

let reactionResizeObserver;
function observeReactionEquations(panel) {
  reactionResizeObserver?.disconnect();
  const frames = [...panel.querySelectorAll(".reaction-equation-frame")];
  const fit = () => frames.forEach(frame => {
    const math = frame.querySelector("math");
    const available = frame.clientWidth;
    if (!available) return;
    // 按公式的实际排版宽度缩放，不依赖整个浏览器的 vw；保留少量边距避免舍入裁切。
    math.style.fontSize = "24px";
    const natural = math.getBoundingClientRect().width;
    if (natural > available - 8) math.style.fontSize = `${24 * Math.max(1, available - 8) / natural}px`;
  });
  fit();
  reactionResizeObserver = new ResizeObserver(fit);
  frames.forEach(frame => reactionResizeObserver.observe(frame));
  document.fonts?.ready.then(fit);
}

function substitutionFormula(M, L, k, hydrateOnly = false) {
  const atom = s => '<mi mathvariant="normal">'+esc(s)+'</mi>';
  const sub = (s,n) => '<msub>'+s+'<mn>'+n+'</mn></msub>';
  const water = sub(atom('H'),2)+atom('O');
  const coreMath = atom(M.element)+(/O2$/.test(M.key) ? sub(atom('O'),2) : '');
  const coreTex = M.element+(/O2$/.test(M.key) ? 'O_2' : '');
  const charge = (M.charge === 1 ? '' : M.charge)+'+';
  const group = n => n ? sub('<mrow><mo>(</mo>'+water+'<mo>)</mo></mrow>',n) : '';
  const species = product => '<msup><mrow><mo>[</mo>'+coreMath+(product ? '<mo>(</mo>'+atom(L.id)+'<mo>)</mo>' : '')+group(M.n_hydrate-(product?k:0))+'<mo>]</mo></mrow><mrow><mn>'+(M.charge===1?'':M.charge)+'</mn><mo>+</mo></mrow></msup>';
  const texSpecies = product => String.raw`\left[\mathrm{`+coreTex+(product?'('+L.id+')':'')+(M.n_hydrate-(product?k:0)>0?'(H_2O)_{'+(M.n_hydrate-(product?k:0))+'}':'')+String.raw`}\right]^{`+charge+'}';
  const tex = texSpecies(false)+(hydrateOnly?'':' + '+String.raw`\mathrm{`+L.id+String.raw`} \longrightarrow `+texSpecies(true)+' + '+k+String.raw`\,\mathrm{H_2O}`);
  const body = species(false)+(hydrateOnly?'':'<mo>+</mo>'+atom(L.id)+'<mo>⟶</mo>'+species(true)+'<mo>+</mo><mn>'+k+'</mn>'+water);
  const math = '<math xmlns="http://www.w3.org/1998/Math/MathML" display="'+(hydrateOnly?'inline':'block')+'" class="'+(hydrateOnly?'hydrate-formula':'reaction-equation')+'"><semantics><mrow>'+body+'</mrow><annotation encoding="application/x-tex">'+esc(tex)+'</annotation></semantics></math>';
  return hydrateOnly ? math : '<div class="reaction-equation-frame">' + math + '</div>';
}
RENDER[3] = (panel) => {
  const S = state.system, L = state.ligand, M = state.metal;
  const sh = S.coordination?.shell || [];
  panel.append(el(`<div>
    <h2>第 3 步　构建配合物模型</h2>
    <p class="lede">配体取代反应：配体 ${esc(L.id)} 取代金属水合物 ${substitutionFormula(M, L, S.n_water, true)} 上的 ${S.n_water} 个水。</p>
    ${substitutionFormula(M, L, S.n_water)}
    <div class="grid2">
      <div>
        <div class="stage"><span class="tag">${complexF(M, L, S.n_water)}　DFT 优化结构　${S.complex.natoms} 原子</span><div class="v3d" id="v3d" role="img" aria-label="配合物三维结构，可拖动旋转"></div></div>
        <div class="legend"><span><i style="background:var(--metal)"></i>金属</span><span><i style="background:var(--donor)"></i>配体给体原子</span><span>虚线：配位键</span><span>拖动旋转，滚轮缩放</span></div>
      </div>
      <div>
        <dl class="kv">
          <dt>配合物</dt><dd class="mono">${esc(S.complex_job)}</dd>
          <dt>电荷 / 多重度</dt><dd class="mono">+${S.complex.charge} / ${S.complex.mult}</dd>
          <dt>配位数</dt><dd>${S.coordination?.cn ?? "—"}</dd>
          <dt>置换配位水</dt><dd>${S.n_water} 个</dd>
        </dl>
        <table class="t" style="margin-top:12px"><thead><tr><th>配位原子</th><th>来源</th><th class="num">M–X / Å</th></tr></thead><tbody>
          ${sh.map((s) => `<tr><td class="mono">${s.element}${s.index + 1}</td><td>${{ ligand: "配体", water: "配位水", yl: "金属酰氧" }[s.kind]}</td><td class="num">${s.r.toFixed(3)}</td></tr>`).join("")}
        </tbody></table>
        <p class="note">距离取自 DFT 优化结构（PBE0-D4/def2-SVP，SMD 水）。配位层按 M–X &lt; 3.1 Å 统计。</p>
      </div>
    </div>
  </div>`));
  panel.append(actions(btn("上一步", () => go(2), { ghost: true }), btn("下一步：计算方案", () => advanceStep())));
  requestAnimationFrame(() => show3D($("#v3d", panel), S.xyz, S.coordination));
};

/* ---------- 第 4 步：计算方案 ---------- */
RENDER[4] = (panel) => {
  const S = state.system, M = state.metal;
  const dev = deviations(S);
  panel.append(el(`<div>
    <h2>第 4 步　计算方案</h2>
    <p class="lede">两级策略：便宜的级别做几何与频率，贵的级别在优化好的几何上算一次电子能量。计算程序 ORCA 6.1.1。</p>
    <table class="t">
      <thead><tr><th style="width:120px">项目</th><th>几何优化 + 频率</th><th>单点能</th></tr></thead>
      <tbody>
        <tr><td>泛函</td><td>PBE0-D4（杂化 GGA + D4 色散）</td><td>revDSD-PBEP86-D4/2021（双杂化）</td></tr>
        <tr><td>配体基组</td><td>def2-SVP</td><td>ma-ZORA-def2-TZVPP</td></tr>
        <tr><td>金属基组</td><td>def-SVP + def-ECP（小核赝势）</td><td>SARC-ZORA-TZVPP（全电子）</td></tr>
        <tr><td>相对论</td><td>由赝势吸收标量相对论效应</td><td>ZORA 标量相对论</td></tr>
        <tr><td>溶剂</td><td>SMD（水）</td><td>SMD（水）</td></tr>
        <tr><td>加速 / 积分</td><td>RIJCOSX，AutoAux，DefGrid2</td><td>RIJCOSX，AutoAux</td></tr>
        <tr><td>电子结构</td><td colspan="2">${M.mult > 1 ? `UKS，自旋多重度 ${M.mult}；检查 ⟨S²⟩ 偏离理想值 ≤ 0.1` : "闭壳层"}</td></tr>
        <tr><td>热力学</td><td colspan="2">298.15 K，准 RRHO；ΔG_aq = ΔG(1 atm) + 标准态修正（1 M；放出的水取纯水 55.34 M）</td></tr>
      </tbody>
    </table>
    <p class="note">选择依据：revDSD-PBEP86 在团队以 DLPNO-CCSD(T)/ma-ZORA-def2-TZVPP 为参考的 f 区取代反应基准测试中误差最小；几何与振动对方法不敏感，用双 ζ 基组即可。</p>
    ${dev.length ? `<div class="flag"><b>本体系与标准方案的差别</b><br>${dev.map(esc).join("<br>")}</div>` : `<div class="msg ok">本体系四个物种全部按标准方案计算。</div>`}
  </div>`));
  panel.append(actions(btn("上一步", () => go(3), { ghost: true }), btn("开始计算", () => advanceStep())));
};
/* ---------- 第 5 步：执行计算（回放真实日志） ---------- */
function jobsOf() {
  const S = state.system;
  return [
    { key: "lig", title: S.ligand_species.job, role: "自由配体", s: S.ligand_species },
    { key: "hyd", title: S.hydrate.job, role: "金属水合物", s: S.hydrate },
    { key: "cpx", title: S.complex.job, role: "配合物", s: S.complex },
    { key: "wat", title: "H2O_free", role: "水", s: null },
  ];
}

function logClass(line) {
  if (/OPTIMIZATION HAS CONVERGED|TERMINATED NORMALLY|SCF CONVERGED/.test(line)) return "hl";
  if (/GEOMETRY OPTIMIZATION CYCLE|VIBRATIONAL FREQUENCIES|FINAL SINGLE POINT/.test(line)) return "hd";
  return "";
}

RENDER[5] = (panel) => {
  const S = state.system, L = state.ligand, M = state.metal;
  panel.append(el(`<div>
    <h2>第 5 步　执行计算（演示）</h2>
    <p class="lede">对于配体取代反应</p>
    ${substitutionFormula(M, L, S.n_water)}
    <p class="lede">计算各物种的 Gibbs 自由能。四个物种依次做几何优化和频率计算，再做高精度单点计算。</p>
    <div class="jobs" id="jobs"></div>
    <div class="row" style="justify-content:space-between"><span id="run-label" class="muted">准备就绪</span><span id="run-pct" class="mono muted">0%</span></div>
    <div class="progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" id="run-bar"><div></div></div>
    <pre class="log" id="log" aria-label="ORCA 日志片段"></pre>
  </div>`));
  $("#jobs", panel).append(...jobsOf().map((j) => el(`<div class="job" id="job-${j.key}"><b>${esc(j.title)}</b>${esc(j.role)}<div class="st">等待</div></div>`)));
  const nextBtn = btn("下一步：结果解析", () => advanceStep(), { disabled: !state.ran });
  const runBtn = btn(state.ran ? "重新回放" : "开始", () => runReplay(runBtn, nextBtn));
  panel.append(actions(btn("上一步", () => go(4), { ghost: true }), runBtn, nextBtn));
  if (state.ran) { finishJobs(); setProgress(100, "已载入预计算结果"); }
  else runReplay(runBtn, nextBtn);
};

function setProgress(pct, label) {
  const bar = $("#run-bar");
  if (!bar) return;
  bar.firstElementChild.style.width = pct + "%";
  bar.setAttribute("aria-valuenow", Math.round(pct));
  $("#run-pct").textContent = Math.round(pct) + "%";
  if (label) $("#run-label").textContent = label;
}

function finishJobs() {
  for (const j of jobsOf()) {
    const box = $(`#job-${j.key}`);
    if (!box) continue;
    box.className = "job ok";
    $(".st", box).textContent = j.s ? `完成　${fmtDuration((j.s.time_opt_s || 0) + (j.s.time_sp_s || 0))}` : "完成";
  }
}

let replayToken = 0;
async function runReplay(runBtn, nextBtn) {
  const token = ++replayToken;
  runBtn.disabled = true;
  nextBtn.disabled = true;
  const log = $("#log");
  log.textContent = "";
  const jobs = jobsOf().filter((j) => j.s);
  const stages = [];
  // 每段保留开头和结尾（结尾含 FINAL SINGLE POINT ENERGY、热化学、TERMINATED NORMALLY），中间省略
  const headTail = (lines, n) => (lines.length <= n ? lines
    : [...lines.slice(0, Math.ceil(n * 0.55)), `   ... （回放省略 ${lines.length - n} 行） ...`, ...lines.slice(-Math.floor(n * 0.45))]);
  for (const j of jobs) {
    stages.push({ j, kind: "几何优化 + 频率", lines: headTail(j.s.log_opt, 60) });
    stages.push({ j, kind: "单点能 revDSD-PBEP86", lines: headTail(j.s.log_sp, 22) });
  }
  const total = stages.reduce((n, s) => n + s.lines.length, 0) + 1;
  const perLine = reduceMotion ? 0 : Math.max(18, Math.min(60, 13000 / total));   // 全程约 10–15 s
  let done = 0;
  for (const st of stages) {
    const box = $(`#job-${st.j.key}`);
    if (!box) return;
    box.className = "job run";
    $(".st", box).textContent = st.kind;
    const head = `\n==> ${st.j.title}  ${st.kind}  (${st.kind.startsWith("几何") ? st.j.s.opt_file : st.j.s.sp_file})\n`;
    log.append(el(`<span class="hd">${esc(head)}</span>`));
    for (const line of st.lines) {
      if (token !== replayToken || !$("#log")) return;
      const cls = logClass(line);
      log.append(cls ? el(`<span class="${cls}">${esc(line)}\n</span>`) : document.createTextNode(line + "\n"));
      log.scrollTop = log.scrollHeight;
      setProgress((++done / total) * 100, `${st.j.role}：${st.kind}`);
      if (perLine) await sleep(perLine);
    }
    if (st.kind.startsWith("单点")) { box.className = "job ok"; $(".st", box).textContent = "完成"; }
  }
  const wbox = $("#job-wat");
  if (wbox) { wbox.className = "job ok"; $(".st", wbox).textContent = "完成（共用）"; }
  log.append(el(`<span class="hl">\n已载入预计算结果：4 个物种的几何优化、频率与单点能输出。\n</span>`));
  log.scrollTop = log.scrollHeight;
  finishJobs();
  setProgress(100, "已载入预计算结果");
  state.ran = true;
  runBtn.disabled = false;
  runBtn.textContent = "重新回放";
  nextBtn.disabled = false;
  narrate();
}
/* ---------- 第 6 步：结果解析 ---------- */
function barChart(rows, selKey) {
  // 水平条形图：每个离子一行，0 线居中可正可负；选中的离子用强调色，其余中性色
  // 负值标签画在条的左端外侧、正值在右端外侧：两侧各留 46 的标签区，离子名在最左 52 宽
  const W = 420, rowH = 30, nameW = 52, lab = 46, padL = nameW + lab, padR = lab, top = 10, H = top + rows.length * rowH + 22;
  const vals = rows.map((r) => r.v);
  const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  const span = hi - lo || 1;
  const x = (v) => padL + ((v - lo) / span) * (W - padL - padR);
  const step = span > 40 ? 10 : span > 16 ? 5 : 2;
  const ticks = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) ticks.push(t);
  const accent = cssVar("--accent"), neutral = cssVar("--bar-pos"), warn = cssVar("--warn");
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="五种离子的取代反应 ΔG_aq 对比">
    ${ticks.map((t) => `<line class="axis" x1="${x(t)}" x2="${x(t)}" y1="${top - 6}" y2="${H - 22}"/><text class="tick" x="${x(t)}" y="${H - 6}" text-anchor="middle">${t}</text>`).join("")}
    <line class="zero" x1="${x(0)}" x2="${x(0)}" y1="${top - 8}" y2="${H - 22}" stroke-width="1.2"/>
    ${rows.map((r, i) => {
      const y = top + i * rowH, x0 = x(Math.min(0, r.v)), w = Math.max(1.5, Math.abs(x(r.v) - x(0)));
      const fill = r.key === selKey ? accent : neutral;
      // 负值条的数值标签默认放在条外侧（左侧）；若条已经顶到绘图区左边界，就放进条内，避免压住离子名
      const insideLeft = r.v < 0 && x(r.v) < padL + 44;
      const insideRight = r.v > 0 && x(r.v) > W - padR - 44;
      const inside = insideLeft || insideRight;
      const lx = insideLeft ? x(r.v) + 7 : insideRight ? x(r.v) - 7 : (r.v < 0 ? x(r.v) - 6 : x(r.v) + 6);
      const anchor = insideLeft ? "start" : insideRight ? "end" : (r.v < 0 ? "end" : "start");
      return `<g><title>${esc(r.label)}: ΔG_aq = ${fmt(r.v)} kcal/mol${r.usable !== "Y" ? "（CHECK）" : ""}</title>
        <text x="${nameW - 6}" y="${y + rowH / 2 + 4}" text-anchor="end" font-weight="${r.key === selKey ? 600 : 400}">${esc(r.label)}</text>
        <rect x="${x0}" y="${y + 7}" width="${w}" height="${rowH - 14}" rx="2" fill="${fill}"/>
        <text class="tick" x="${lx}" y="${y + rowH / 2 + 4}" text-anchor="${anchor}" style="fill:${inside ? (r.key === selKey ? "#fff" : "var(--fg)") : (r.usable !== "Y" ? warn : "")}">${fmt(r.v)}${r.usable !== "Y" ? " *" : ""}</text></g>`;
    }).join("")}
  </svg>`;
}

RENDER[6] = (panel) => {
  const S = state.system, L = state.ligand, M = state.metal, R = S.reaction;
  const ions = METALS.filter((m) => L.systems?.[m.key]).map((m) => ({ key: m.key, label: m.label, v: L.systems[m.key].dG_aq, usable: L.systems[m.key].usable }));
  const cmp = compareSummary();
  const sp = [["配合物", S.complex, 1], ["水", null, S.n_water], ["水合物", S.hydrate, -1], ["配体", S.ligand_species, -1]];
  const W = window.WATER?.level;
  const ideal = S2_IDEAL[M.key];
  panel.append(el(`<div>
    <h2>第 6 步　结果解析</h2>
    <p class="lede">从 ORCA 输出提取单点能与热校正，组装取代反应自由能。单位 kcal/mol，298.15 K。</p>
    <div class="kpi">
      <div><div class="k">ΔG_aq（${esc(M.label)}）</div><div class="v">${fmt(R.dG_aq)} <small>kcal/mol</small></div></div>
      <div><div class="k">${esc(M.label)} 内排名（越小结合越强）</div><div class="v">${S.rank_in_metal} <small>/ ${S.n_ranked} 个配体</small></div></div>
      <div><div class="k">五离子中结合最强</div><div class="v" style="font-family:var(--sans)">${esc(cmp.strongest || "—")}</div></div>
    </div>
    <h3 style="font-size:14px;margin:0 0 6px">该配体对五种离子的 ΔG_aq <span class="muted" style="font-weight:400">（kcal/mol）</span></h3>
    <div style="max-width:640px">${barChart(ions, M.key)}</div>
    <p class="note">越负结合越强。${ions.some((r) => r.usable !== "Y") ? "* 标为 CHECK 的体系，原因见下方说明。" : ""}</p>
    <div class="grid2" style="margin-top:12px">
      <div>
        <table class="t cmp"><thead><tr><th>${esc(M.label)} 对比</th><th class="num">ΔΔG</th><th>偏向</th></tr></thead><tbody>
          ${(cmp.ddG_vs_others || []).map((d) => `<tr><td>${esc(M.label)} / ${esc(d.vs)}</td><td class="num">${sign(d.ddG)}</td><td>${d.ddG < 0 ? esc(M.label) : esc(d.vs)}</td></tr>`).join("")}
        </tbody></table>
      </div>
      <div>
        <h3 style="font-size:14px;margin:0 0 6px">ΔG 的组装</h3>
        <table class="t"><tbody>
          <tr><td>ΔE（电子能量）</td><td class="num">${fmt(R.dE)}</td></tr>
          <tr><td>ΔH</td><td class="num">${fmt(R.dH)}</td></tr>
          <tr><td>ΔG（1 atm）</td><td class="num">${fmt(R.dG_1atm)}</td></tr>
          <tr><td>ΔG（1 M）</td><td class="num">${fmt(R.dG_1M)}</td></tr>
          <tr><td><b>ΔG_aq</b>（放出的水取纯水）</td><td class="num"><b>${fmt(R.dG_aq)}</b></td></tr>
        </tbody></table>
        <h3 style="font-size:14px;margin:14px 0 6px">各物种（Eh）</h3>
        <div class="table-wrap"><table class="t species"><thead><tr><th>物种</th><th class="num">系数</th><th class="num">E(单点)</th><th class="num">G 校正</th><th class="num">⟨S²⟩</th></tr></thead><tbody>
          ${sp.map(([who, s, c]) => `<tr><td>${who}${s ? `<br><span class="mono muted" style="font-size:11px">${esc(s.job)}</span>` : ""}</td><td class="num">${c > 0 ? "+" : "−"}${Math.abs(c)}</td>
            <td class="num">${fmt(s ? s.E_sp : W?.E_sp, 6)}</td><td class="num">${fmt(s ? s.G_corr : W?.G_corr, 6)}</td>
            <td class="num">${s && who !== "配体" && ideal ? fmt(s.S2_sp, 3) : "—"}</td></tr>`).join("")}
        </tbody></table></div>
        ${ideal ? `<p class="note">⟨S²⟩ 理想值 ${ideal.toFixed(1)}（高自旋 ${M.config}）。</p>` : ""}
      </div>
    </div>
    ${S.usable !== "Y" ? `<div class="flag"><b>需要注意（CHECK）</b><br>${splitFlags(S.flags).map(esc).join("<br>")}</div>` : ""}
    <p class="note">ΔG = ΔE(revDSD-PBEP86-D4/ma-ZORA-def2-TZVPP) + ΔG 校正(PBE0-D4/def2-SVP 频率)。比较的是同一模型、同一级别下的热力学趋势。</p>
  </div>`));
  panel.append(actions(btn("上一步", () => go(5), { ghost: true }), btn("下一步：导出报告", () => advanceStep())));
};
/* ---------- 第 7 步：导出报告 ---------- */
function buildReport() {
  const S = state.system, L = state.ligand, M = state.metal, R = S.reaction;
  const cmp = compareSummary();
  const ions = METALS.filter((m) => L.systems?.[m.key]).map((m) => ({ key: m.key, label: m.label, v: L.systems[m.key].dG_aq, usable: L.systems[m.key].usable }));
  const dev = deviations(S);
  const now = new Date().toLocaleString("zh-CN", { hour12: false });
  // 只取第 7 步自己生成的解读，避免把前面步骤（或未生成完）的讲解串进报告
  const narration = chat.history.filter((m) => m.role === "assistant" && m.step === 7 && m.content && !m.tool_calls).map((m) => m.content).slice(-1)[0] || "";
  return `<h1>配体取代反应自由能计算报告</h1>
    <p>${esc(L.id)}（${esc(L.name)}）与 ${esc(M.label)}　·　生成于 ${esc(now)}　·　<b>演示数据为预计算结果</b></p>
    <h2>1. 反应</h2>
    <p class="mono">${hydrateF(M)} + ${esc(L.id)} → ${complexF(M, L, S.n_water)} + ${S.n_water} H₂O</p>
    <h2>2. 配体</h2>
    <table class="t"><tbody>
      <tr><td>SMILES</td><td class="mono">${esc(L.smiles)}</td></tr><tr><td>分子式</td><td class="mono">${esc(L.formula)}</td></tr>
      <tr><td>配位方式</td><td>${esc(L.kappa)}（${L.denticity} 齿）</td></tr><tr><td>InChIKey</td><td class="mono">${esc(L.inchikey)}</td></tr></tbody></table>
    <h2>3. 计算方法</h2>
    <p>几何优化与频率：PBE0-D4 / def2-SVP，金属 def-SVP + def-ECP，RIJCOSX，SMD(水)${M.mult > 1 ? "，UKS" : ""}。单点能：revDSD-PBEP86-D4/2021 / ZORA / ma-ZORA-def2-TZVPP，金属 SARC-ZORA-TZVPP，SMD(水)。298.15 K，准 RRHO；标准态修正至 1 M，放出的水取纯水 55.34 M。程序 ORCA 6.1.1。</p>
    ${dev.length ? `<p>本体系与标准方案的差别：${dev.map(esc).join("；")}。</p>` : ""}
    <h2>4. 结果（kcal/mol）</h2>
    <table class="t"><thead><tr><th>ΔE</th><th>ΔH</th><th>ΔG(1 atm)</th><th>ΔG(1 M)</th><th>ΔG_aq</th></tr></thead>
      <tbody><tr>${["dE", "dH", "dG_1atm", "dG_1M", "dG_aq"].map((k) => `<td class="num">${fmt(R[k])}</td>`).join("")}</tr></tbody></table>
    <p>配位数 ${S.coordination?.cn ?? "—"}，在 ${esc(M.label)} 的 ${S.n_ranked} 个预计算配体中按 ΔG_aq 排名第 ${S.rank_in_metal}。</p>
    <h2>5. 五种离子对比</h2>
    ${barChart(ions, M.key)}
    <p>与 ${esc(cmp.strongest)} 结合最强，与 ${esc(cmp.weakest)} 最弱。${esc(cmp.ddG_text)}</p>
    ${S.usable !== "Y" ? `<h2>6. 注意事项</h2><p>${splitFlags(S.flags).map(esc).join("；")}</p>` : ""}
    ${narration ? `<h2>${S.usable !== "Y" ? 7 : 6}. 智能体解读</h2><p style="white-space:pre-wrap">${esc(narration)}</p>` : ""}
    <h2>数据来源与说明</h2>
    <p>能量取自预计算 ORCA 输出：单点能为同名输出文件中最后一个 FINAL SINGLE POINT ENERGY；热校正为最后一个 THERMOCHEMISTRY 块中的热力学量减去同一块的 Electronic energy。热校正与电子能量来自不同计算级别，属常规做法。结果为同一模型、同一级别下的热力学趋势比较，不等同于实验分配比。如需对新配体或新离子进行计算，请联系技术支持。</p>`;
}

RENDER[7] = (panel) => {
  panel.append(el(`<div>
    <h2>第 7 步　导出报告</h2>
    <p class="lede">报告汇总配体、计算方法、能量、五种离子对比和数据来源。点击"打印 / 保存为 PDF"，在打印对话框中选择"另存为 PDF"。</p>
    <div class="msg ok">报告不依赖网络，可直接保存。</div>
  </div>`));
  panel.append(actions(btn("上一步", () => go(6), { ghost: true }), btn("预览报告", () => {
    const r = $("#report");
    r.innerHTML = buildReport();
    r.hidden = !r.hidden;
    if (!r.hidden) r.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth" });
  }, { ghost: true }), btn("打印 / 保存为 PDF", () => {
    $("#report").innerHTML = buildReport();
    document.body.classList.add("printing");
    window.print();
  })));
};
window.addEventListener("afterprint", () => document.body.classList.remove("printing"));

/* ---------- 初始化 ---------- */
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  localStorage.setItem("demo-theme", t);
  if (state.step === 3 && state.system) show3D($("#v3d"), state.system.xyz, state.system.coordination);
  if (state.step === 1 && state.ligand) draw2D($("#smi-canvas"), state.ligand.smiles, () => {});
}

function runtimeModelLabel(info) {
  return [...new Set([info.requested_model, info.model].filter(Boolean))].join(" / ") || "型号未提供";
}

function identityText(info) {
  let text = `当前调用的模型是 **${runtimeModelLabel(info)}**。`;
  if (!info.model || info.model === info.requested_model) text += "服务端尚未提供不同于请求名的具体版本名称。";
  if (info.system_fingerprint) text += `\n\n服务端版本指纹：${info.system_fingerprint}`;
  return text;
}

function updateRuntimeLabel(info) {
  const label = runtimeModelLabel(info);
  $("#chat-model").textContent = label;
  $("#chat-model").title = info.system_fingerprint ? `服务端版本指纹：${info.system_fingerprint}` : "服务端未提供版本指纹";
  $("#llm-status").textContent = `讲解：DeepSeek（${label}）`;
}

async function refreshStatus() {
  const pill = $("#llm-status");
  pill.textContent = "讲解：检测中";
  pill.className = "pill";
  try {
    const st = await getJSON("/api/status");
    $("#chat-model").title = st.system_fingerprint ? `服务端版本指纹：${st.system_fingerprint}` : "服务端未提供版本指纹";
    chat.llm = st.llm;                                  // 决定用户提问走工具调用还是离线兜底（modelAvailable）
    pill.textContent = { online: `讲解：DeepSeek（${st.model}）`, mock: "讲解：模拟模型（演示 tool call）",
      unreachable: "讲解：DeepSeek 未连通，使用离线讲解" }[st.llm] || "讲解：离线模式";
    pill.className = "pill " + (st.llm === "online" || st.llm === "mock" ? "on" : "off");
    $("#chat-model").textContent = st.llm === "online" ? runtimeModelLabel(st) : st.llm === "mock" ? "模拟模型（--mock）" : "离线讲解（未连接 DeepSeek）";
    return st.llm;
  } catch { chat.llm = "error"; pill.textContent = "讲解：后端未连接"; return "error"; }
}

/* ---------- 对话框工具：清屏、全屏/还原、拖动改宽、停止 ---------- */
function initChatTools() {
  const root = document.documentElement, chatBox = $(".chat"), maxBtn = $("#chat-max"), grip = $("#chat-resizer");
  const MIN = 300, DEF = 400;
  const maxW = () => Math.max(MIN, window.innerWidth - 480);          // 左栏至少留 ~440px
  const setW = (w) => {
    w = Math.round(Math.min(maxW(), Math.max(MIN, w)));
    root.style.setProperty("--chat-w", w + "px");
    localStorage.setItem("demo-chat-w", w);
    grip.setAttribute("aria-valuenow", w);
  };
  const saved = +localStorage.getItem("demo-chat-w");
  if (saved) setW(saved);

  grip.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    grip.setPointerCapture(e.pointerId);
    document.body.classList.add("resizing");
    const right = chatBox.getBoundingClientRect().right;
    const move = (ev) => setW(right - ev.clientX);
    const up = () => {
      document.body.classList.remove("resizing");
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", up);
      if (viewer) viewer.resize();
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", up);
  });
  grip.ondblclick = () => { setW(DEF); if (viewer) viewer.resize(); };
  grip.onkeydown = (e) => {
    const cur = chatBox.getBoundingClientRect().width;
    if (e.key === "ArrowLeft") { e.preventDefault(); setW(cur + 20); }
    if (e.key === "ArrowRight") { e.preventDefault(); setW(cur - 20); }
  };

  const setMax = (on) => {
    chatBox.classList.toggle("max", on);
    document.body.classList.toggle("chat-max", on);
    maxBtn.setAttribute("aria-pressed", on);
    maxBtn.textContent = on ? "还原" : "全屏";
    maxBtn.title = maxBtn.ariaLabel = on ? "还原" : "全屏";
    if (!on && viewer) viewer.resize();
  };
  maxBtn.onclick = () => setMax(!chatBox.classList.contains("max"));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && chatBox.classList.contains("max") && !$("#settings").open) setMax(false); });

  $("#chat-clear").onclick = clearChat;
  $("#chat-stop").onclick = () => chat.ctrl?.abort();
}

/* ---------- 设置对话框：填接口地址、模型、API Key ---------- */
function initSettings() {
  const dlg = $("#settings"), msg = $("#cfg-msg"), key = $("#cfg-key");
  const say = (text, ok) => { msg.innerHTML = text ? `<div class="msg ${ok ? "ok" : "err"}">${esc(text)}</div>` : ""; };
  const payload = () => ({
    base_url: $("#cfg-url").value.trim(), model: $("#cfg-model").value.trim(),
    api_key: key.value.trim() ? key.value.trim() : (key.dataset.clear ? "" : null),   // null = 不改原密钥
    offline_only: $("#cfg-offline").checked, remember: $("#cfg-remember").checked,
  });
  const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .then(async (r) => ({ status: r.status, ...(await r.json()) }));

  $("#open-settings").onclick = async () => {
    say("");
    key.value = ""; delete key.dataset.clear;
    try {
      const c = await getJSON("/api/config");
      $("#cfg-url").value = c.base_url; $("#cfg-model").value = c.model; $("#cfg-offline").checked = c.offline_only;
      $("#cfg-key-note").textContent = c.has_key ? `当前已设置密钥（${c.key_masked}）。留空表示不修改。` : "当前未设置密钥，讲解为离线模式。";
      for (const b of dlg.querySelectorAll("input, button[type=submit], #cfg-test, #cfg-clear")) b.disabled = !c.editable;
      if (!c.editable) say("只能在运行服务的这台电脑上修改设置。", false);
    } catch (e) { say("读取设置失败：" + e.message, false); }
    dlg.showModal();
    $("#cfg-key").focus();
  };
  $("#cfg-cancel").onclick = () => dlg.close();
  $("#cfg-key-show").onclick = (e) => {
    const show = key.type === "password";
    key.type = show ? "text" : "password";
    e.currentTarget.textContent = show ? "隐藏" : "显示";
    e.currentTarget.setAttribute("aria-pressed", show);
  };
  $("#cfg-clear").onclick = () => {
    key.value = ""; key.dataset.clear = "1";
    $("#cfg-key-note").textContent = "保存后将清除密钥，讲解改为离线模式。";
  };
  $("#cfg-test").onclick = async (e) => {
    const b = e.currentTarget; b.disabled = true; say("正在连接…", true);
    try {
      const r = await post("/api/config/test", payload());
      say(r.ok ? "连接成功，接口和密钥可用。" : (r.error || "连接失败"), r.ok);
    } catch (err) { say("测试失败：" + err.message, false); }
    b.disabled = false;
  };
  $("#settings-form").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await post("/api/config", payload());
      if (!r.ok) return say(r.error || "保存失败", false);
      dlg.close();
      const llm = await refreshStatus();
      addBubble("ai", { online: `设置已保存，已切换到在线讲解（${r.model}）。`,
        unreachable: "设置已保存，但暂时连不上接口，先用离线讲解。可在「设置」里点「测试连接」排查。" }[llm] || "设置已保存，当前为离线讲解模式。");
    } catch (err) { say("保存失败：" + err.message, false); }
  };
}

async function init() {
  if (location.protocol === "file:") return;         // 双击 index.html 时由页面顶部的提示接管
  applyTheme(localStorage.getItem("demo-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  [LIGANDS, METALS, window.WATER] = await Promise.all([getJSON("data/ligands.json"), getJSON("data/metals.json"), getJSON("data/water.json")]);
  LIGAND_BY_ID = Object.fromEntries(LIGANDS.map((l) => [l.id, l]));
  TOOL_SCHEMAS = buildToolSchemas(LIGANDS, METALS);    // 工具说明书里的编号枚举取自真实目录
  await refreshStatus();
  initSettings();
  initChatTools();
  $("#theme").onclick = () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  $("#restart").onclick = () => location.reload();
  $("#chat-form").onsubmit = (e) => {
    e.preventDefault();
    const q = $("#chat-input").value.trim();
    if (!q || chat.busy) return;
    $("#chat-input").value = "";
    askLLM({ question: q });
  };
  $("#chat-input").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); } };
  addBubble("ai", "您好，我是本演示的讲解助手。请在左侧输入一个配体的 SMILES（或点击示例），我会陪您一步步完成从结构到配体取代自由能 ΔG 的计算流程。\n\n说明：演示中的计算结果均为团队预先完成的 ORCA 计算。");
  go(1, { speak: false });
}

init().catch((e) => { $("#panel").innerHTML = `<div class="msg err">初始化失败：${esc(e.message)}。请确认通过 server.py 打开本页面。</div>`; });
