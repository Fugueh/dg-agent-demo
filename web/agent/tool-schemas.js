/**
 * ═══════════════════════════════════════════════════════════════════════════
 * 文件：agent/tool-schemas.js
 * 角色：【工具说明书】—— 发给模型看的，只有描述，没有任何逻辑
 *
 * 在 tool call 五步流程中的位置：第 ① 步（随请求一起发给模型）
 *   ① 程序把用户消息 + 工具说明书发给模型          ← 本文件提供“说明书”
 *   ② 模型返回 tool_calls（“请求单”，模型自己不执行任何东西）
 *   ③ 程序校验并执行工具（tool-executor.js → app.js 的业务动作）
 *   ④ 程序把结果用 role:"tool" 交回模型
 *   ⑤ 模型根据结果生成最终回复
 *
 * 模型对工具的全部了解就是这里写的东西：
 *   name        → 模型在请求单里写的工具名
 *   description → 模型靠它判断“什么时候该用、什么时候不该用”（最重要，要写清楚）
 *   parameters  → JSON Schema。模型按它填参数；能枚举的一律用 enum，减少模型编造编号
 *
 * 读完本文件你应该理解：
 *   - 模型并不知道工具怎么实现，只看描述；描述写得含糊，模型就会用错
 *   - “推荐”和“选择”为什么要分成两个工具
 * ═══════════════════════════════════════════════════════════════════════════
 */
"use strict";

/** 在 app.js 的 init() 里赋值；agent-loop.js 每次请求时随 messages 一起发出 */
let TOOL_SCHEMAS = [];

function buildToolSchemas(ligands, metals) {
  const ligandIds = ligands.map((l) => l.id);
  const metalKeys = metals.map((m) => m.key);
  const series = [...new Set(ligands.map((l) => l.series))];

  return [
    {
      type: "function",
      function: {
        name: "search_ligands",
        // 💡 tool call 要点：description 里写清“只推荐、不改界面”，模型才不会在用户只想看看时擅自选择
        description:
          "在预置配体目录中按配位信息筛选候选，只返回候选列表，不改变界面上的当前选择。" +
          "用户描述需求时使用（例如“希望多齿、有硫配位”“有没有 N 配位的”）。" +
          "筛选依据是预置模型的实际配位元素和齿数，不是结合性能排名。" +
          "给出 query 时按 SMILES/编号/名称精确匹配，忽略其他条件。",
        parameters: {
          type: "object",
          properties: {
            query: { type: "string", description: "SMILES、配体编号或名称；用户给出具体结构时使用" },
            donor_elements: {
              type: "array", items: { type: "string", enum: ["N", "O", "S"] },
              description: "必须全部包含的实际配位元素。注意：分子里含硫不等于硫配位",
            },
            exclude_elements: {
              type: "array", items: { type: "string", enum: ["N", "O", "S"] },
              description: "不能包含的配位元素（用户说“不要 N 配位”时）",
            },
            min_denticity: { type: "integer", minimum: 1, maximum: 9, description: "最少齿数；“多齿”填 2" },
            denticity: { type: "integer", minimum: 1, maximum: 9, description: "恰好的齿数；“三齿”填 3" },
            series: { type: "string", enum: series, description: "配体系列" },
            client_only: { type: "boolean", description: "只看甲方指定的配体（client=true 不代表性能更好）" },
            limit: { type: "integer", minimum: 1, maximum: 6, description: "最多返回几个，默认 4" },
          },
          required: [],
        },
      },
    },
    {
      type: "function",
      function: {
        name: "select_ligand",
        description:
          "真正选中一个配体：界面回到第 1 步并显示该配体，之前选的离子和计算结果会清空。" +
          "只在用户明确要求选择（“选 L06”“那就第一个”），或授权你代选（“你替我选一个”）时调用；" +
          "用户只是询问或比较配体时不要调用。“第一个”指最近一次 search_ligands 结果里 no=1 的配体。",
        parameters: {
          type: "object",
          properties: {
            // enum 列出全部真实编号：模型只能从中选，编不出 L99
            ligand_id: { type: "string", enum: ligandIds, description: "配体编号，如 L06（编号不连续）" },
          },
          required: ["ligand_id"],
        },
      },
    },
    {
      type: "function",
      function: {
        name: "select_metal",
        description:
          "为当前配体选择金属离子，载入对应的预计算体系，界面切到第 2 步。必须先选好配体。" +
          "只在用户明确要求选择离子时调用。",
        parameters: {
          type: "object",
          properties: {
            metal: {
              type: "string", enum: metalKeys,
              description: "离子：Eu=Eu³⁺，Am=Am³⁺，Pu=Pu⁴⁺，UO2=UO₂²⁺（铀酰），NpO2=NpO₂⁺（镎酰）",
            },
          },
          required: ["metal"],
        },
      },
    },
    {
      type: "function",
      function: {
        name: "advance_step",
        description:
          "进入流程的下一步（共 7 步，不能跳步也不能后退）。程序会先检查条件：" +
          "第 1 步需已选配体，第 2 步需已选离子，第 5 步需计算日志回放完成；不满足时返回原因。" +
          "只在用户要求“下一步”“继续”“开始计算”时调用。",
        parameters: { type: "object", properties: {}, required: [] },
      },
    },
  ];
}
