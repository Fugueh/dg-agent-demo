/**
 * ═══════════════════════════════════════════════════════════════════════════
 * 文件：agent/tool-executor.js
 * 角色：【执行工具】—— “模型的愿望”和“真实界面”之间的唯一关卡
 *
 * 在 tool call 五步流程中的位置：第 ③ 步
 *   ① 程序把用户消息 + 工具说明书发给模型
 *   ② 模型返回 tool_calls（“请求单”，模型自己不执行任何东西）
 *   ③ 程序校验并执行工具            ← 本文件
 *   ④ 程序把结果用 role:"tool" 交回模型
 *   ⑤ 模型根据结果生成最终回复
 *
 * 为什么需要它：
 *   模型可能请求不存在的工具、传错参数、编造编号。这里依次检查：
 *     白名单（只认四个工具）→ 参数是不是合法 JSON → 参数是否符合说明书 → 执行业务动作
 *   任何一步失败，都返回 { ok:false, error:"具体原因" }，交给模型去纠正或如实告诉用户。
 *
 * 读完本文件你应该理解：
 *   - 为什么要有白名单：模型只能做这里列出的事，不能执行任意代码
 *   - 为什么失败也要返回结构化结果，而不是抛异常：异常会打断循环，模型也不知道发生了什么
 * ═══════════════════════════════════════════════════════════════════════════
 */
"use strict";

/**
 * 白名单：工具名 → 业务动作（定义在 app.js，和按钮、下拉菜单共用）。
 * 模型请求的工具名不在这里，就不会执行。
 */
const TOOL_IMPLS = {
  search_ligands: (args) => searchLigands(args),
  select_ligand: (args) => selectLigandById(args.ligand_id, "对话中选择"),
  // 选离子要异步加载体系数据；加载期间用户清屏或停止，结果就不再落到界面上
  select_metal: (args, ctx) => selectMetal(args.metal, { isCancelled: ctx.isCancelled }),
  // speak:false —— 先别自动讲解；等整轮工具调用结束、模型确认之后再讲（见 agent-loop.js）
  advance_step: () => advanceStep({ speak: false }),
};

/** 这些工具会改变界面；成功后需要触发该步骤的自动讲解 */
const UI_CHANGING_TOOLS = new Set(["select_ligand", "select_metal", "advance_step"]);

/**
 * 执行一张请求单。
 * @param {{id: string, function: {name: string, arguments: string}}} call  模型给的 tool_call
 * @param {object} [ctx]
 * @param {() => boolean} [ctx.isCancelled]  本回合是否已被清屏或停止（异步工具在落地前检查）
 * @returns {Promise<object>}  一定返回对象，不抛异常。形如 { ok, ...数据或 error, state }
 */
async function executeTool(call, ctx = {}) {
  const name = call?.function?.name;
  const result = await runChecked(name, call?.function?.arguments, { isCancelled: () => false, ...ctx });
  // 每个结果都附上执行后的界面状态，模型据此确认“界面现在到底是什么样”
  return { ...result, state: stateBrief() };
}

async function runChecked(name, argsText, ctx) {
  // 检查 1：白名单
  if (!Object.hasOwn(TOOL_IMPLS, name)) {
    return { ok: false, error: `没有名为 ${name} 的工具。可用：${Object.keys(TOOL_IMPLS).join("、")}。` };
  }
  // 检查 2：参数是 JSON 字符串，要先解析
  // ⚠️ 坑：arguments 是字符串 '{"ligand_id":"L06"}'，不是对象；模型偶尔会给出残缺的 JSON
  let args;
  try {
    args = JSON.parse(argsText || "{}");
  } catch {
    return { ok: false, error: `参数不是合法 JSON：${String(argsText).slice(0, 100)}` };
  }
  // 检查 3：参数是否符合说明书（必填、类型、枚举）。不要相信模型给的参数。
  const schema = TOOL_SCHEMAS.find((t) => t.function.name === name)?.function.parameters;
  const problem = validateArgs(args, schema);
  if (problem) return { ok: false, error: `参数错误：${problem}` };
  // 执行：业务动作内部还会做业务层面的检查（例如“没选配体不能选离子”）
  try {
    return await TOOL_IMPLS[name](args, ctx);
  } catch (e) {
    return { ok: false, error: `执行出错：${e.message}` };
  }
}

/** 按 JSON Schema 的一个小子集检查参数。返回问题描述；没问题返回 null。 */
function validateArgs(args, schema) {
  if (typeof args !== "object" || args === null || Array.isArray(args)) return "参数应当是一个对象";
  if (!schema) return null;
  for (const key of schema.required || []) {
    if (args[key] === undefined) return `缺少必填参数 ${key}`;
  }
  for (const [key, value] of Object.entries(args)) {
    if (value === null && !(schema.required || []).includes(key)) { delete args[key]; continue; }  // 模型常把可选参数填成 null，当作没填
    const spec = schema.properties?.[key];
    if (!spec) return `未知参数 ${key}`;
    const problem = checkValue(value, spec, key);
    if (problem) return problem;
  }
  return null;
}

function checkValue(value, spec, key) {
  const typeOk = {
    string: typeof value === "string",
    integer: Number.isInteger(value),
    boolean: typeof value === "boolean",
    array: Array.isArray(value),
  }[spec.type];
  if (typeOk === false) return `${key} 应为 ${spec.type}`;
  if (spec.enum && !spec.enum.includes(value)) {
    const shown = spec.enum.length > 12 ? spec.enum.slice(0, 12).join("、") + "…" : spec.enum.join("、");
    return `${key}=${JSON.stringify(value)} 不在可选范围内（${shown}）`;
  }
  if (spec.minimum != null && value < spec.minimum) return `${key} 不能小于 ${spec.minimum}`;
  if (spec.maximum != null && value > spec.maximum) return `${key} 不能大于 ${spec.maximum}`;
  if (spec.type === "array" && spec.items) {
    for (const item of value) {
      const problem = checkValue(item, spec.items, `${key} 的元素`);
      if (problem) return problem;
    }
  }
  return null;
}
