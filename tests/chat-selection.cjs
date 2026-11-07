// 单元测试：业务动作层 + 离线指令识别 + 工具执行器（不需要浏览器和后端）
//   node tests/chat-selection.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const base = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(base, 'web/app.js'), 'utf8');
const catalog = JSON.parse(fs.readFileSync(path.join(base, 'web/data/ligands.json'), 'utf8'));
const metals = JSON.parse(fs.readFileSync(path.join(base, 'web/data/metals.json'), 'utf8'));

// 取出 app.js 里“业务动作层”到“对话入口”之间的代码（动作 + 离线兜底），再加载工具说明书和执行器
const start = source.lastIndexOf('/* ═', source.indexOf(' * 业务动作层'));
const end = source.lastIndexOf('/* ═', source.indexOf(' * 对话入口'));
const code = source.slice(start, end)
  + fs.readFileSync(path.join(base, 'web/agent/tool-schemas.js'), 'utf8')
  + fs.readFileSync(path.join(base, 'web/agent/tool-executor.js'), 'utf8')
  + '\nTOOL_SCHEMAS = buildToolSchemas(LIGANDS, METALS);';

const STEPS = ['输入配体', '选择离子', '构建模型', '计算方案', '执行计算', '结果解析', '导出报告'];
const context = {
  STEPS, LIGANDS: catalog, METALS: metals,
  LIGAND_BY_ID: Object.fromEntries(catalog.map((l) => [l.id, l])),
  state: { step: 6, maxStep: 6, query: '', ligand: catalog[0], metal: metals[0], system: {}, ran: true },
  chat: { history: [], narrated: new Set([1, 2]) },
  metalOf: (k) => metals.find((m) => m.key === k),
  getJSON: async (url) => ({ url }),               // 假装加载体系 JSON
  console,
};
context.go = (step) => { context.state.step = step; context.state.maxStep = Math.max(context.state.maxStep, step); };
vm.createContext(context);
vm.runInContext(code, context);
const S = () => context.state;

(async () => {
  // ── 离线正则：识别哪些话算“选择指令” ──
  for (const q of ['帮我算L19', '选择 l019', '请用 L19', '换成L19', 'L19']) {
    assert.equal(context.resolveLigandSelection(q, catalog).ligand.id, 'L19', q);
  }
  assert.equal(context.resolveLigandSelection('选择' + catalog[0].name, catalog).ligand.id, catalog[0].id);
  for (const q of ['不要选择L19', '为什么选择L19', '比较L19和L04', '推荐L19吗']) assert.equal(context.resolveLigandSelection(q, catalog), null, q);
  assert.ok(context.resolveLigandSelection('选择L99', catalog).error);
  assert.ok(context.resolveLigandSelection('选择L19或L04', catalog).error);
  for (const q of ['那就L06吗', '那就L06？', '不要L06', 'L06怎么样']) assert.equal(context.resolveLigandSelection(q, catalog), null, q);
  console.log('PASS: 离线正则只把明确指令当作选择，提问和否定不选');

  // ── 离线指令执行：走同一套动作 ──
  assert.match(await context.offlineCommand('帮我算L19'), /已选择 L19/);
  assert.equal(S().ligand.id, 'L19'); assert.equal(S().step, 1); assert.equal(S().maxStep, 1);
  assert.equal(S().metal, null); assert.equal(S().system, null); assert.equal(S().ran, false);
  assert.equal(context.chat.narrated.size, 0);
  const before = S().ligand;
  assert.match(await context.offlineCommand('选择L99'), /没有 L99/);
  assert.equal(S().ligand, before);
  for (const q of ['那就L06', '好的，那就L06', '我选L06', '随便选个配体']) {
    await context.offlineCommand(q);
    assert.equal(S().ligand.id, 'L06', q); assert.equal(S().query, 'L06', q);
  }
  assert.match(await context.offlineCommand('希望多齿、有硫配位'), /L41|L43|L11/);
  assert.equal(await context.offlineCommand('ΔG 和 ΔE 差在哪'), null);
  console.log('PASS: 离线指令调用同一套动作，状态正确重置');

  // ── 步骤条件只写一份 ──
  Object.assign(S(), { step: 2, metal: null, system: null });
  assert.equal(context.canAdvance().ok, false);
  assert.match((await context.offlineCommand('下一步')), /尚未选择金属离子/);
  assert.equal(S().step, 2);
  console.log('PASS: canAdvance 拦住了条件不满足的“下一步”');

  // ── 工具执行器：白名单、JSON、schema 校验、业务校验 ──
  const call = (name, args) => context.executeTool({ id: 'c1', function: { name, arguments: typeof args === 'string' ? args : JSON.stringify(args) } });
  let r = await call('run_js', {});
  assert.equal(r.ok, false); assert.match(r.error, /没有名为 run_js/);
  r = await call('select_ligand', '{"ligand_id": "L0');               // 残缺 JSON
  assert.equal(r.ok, false); assert.match(r.error, /合法 JSON/);
  r = await call('select_ligand', { ligand_id: 'L99' });               // 不在 enum 里
  assert.equal(r.ok, false); assert.match(r.error, /不在可选范围/);
  r = await call('select_ligand', {});
  assert.equal(r.ok, false); assert.match(r.error, /缺少必填参数/);
  r = await call('search_ligands', { donor_elements: ['S'], min_denticity: 2, query: null });   // null 当作没填
  assert.equal(r.ok, true);
  assert.ok(r.candidates.every((c) => c.donor_elements.includes('S') && c.denticity >= 2));
  assert.equal(r.candidates[0].no, 1);
  r = await call('search_ligands', { donor_elements: ['Cl'] });
  assert.equal(r.ok, false);
  r = await call('select_ligand', { ligand_id: 'L41' });
  assert.equal(r.ok, true); assert.equal(r.state.ligand, 'L41'); assert.equal(r.state.step, 1);
  r = await call('select_metal', { metal: 'Eu' });
  assert.equal(r.ok, true); assert.equal(r.state.metal, 'Eu'); assert.equal(r.state.step, 2);
  r = await call('select_metal', { metal: 'Eu' });
  assert.equal(r.unchanged, true);
  r = await call('advance_step', {});
  assert.equal(r.ok, true); assert.equal(r.to, 3);
  Object.assign(S(), { step: 5, ran: false });
  r = await call('advance_step', {});
  assert.equal(r.ok, false); assert.match(r.error, /回放尚未完成/);
  console.log('PASS: 工具执行器的白名单、参数校验和业务校验');

  // ── 竞态：快速连点两个离子，只保留最后一个 ──
  Object.assign(S(), { step: 2, metal: null, system: null, ligand: context.LIGAND_BY_ID.L41 });
  let release;
  context.getJSON = (url) => new Promise((res) => { if (url.includes('Am_')) release = () => res({ url }); else res({ url }); });
  const slow = context.selectMetal('Am');                             // 先点 Am（加载慢）
  const fast = await context.selectMetal('Pu');                       // 再点 Pu（加载快）
  release();
  const slowResult = await slow;
  assert.equal(fast.ok, true); assert.equal(slowResult.ok, false);
  assert.equal(S().metal.key, 'Pu'); assert.match(S().system.url, /Pu_L41/);
  console.log('PASS: 先发后到的旧体系数据被丢弃');
})().catch((e) => { console.error(e); process.exit(1); });
