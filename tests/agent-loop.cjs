const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
let requests=0; const bubbles=[];const c={state:{step:4},STEPS:['a','b','c','d'],chat:{gen:1,history:[],ctrl:new AbortController()},TOOL_SCHEMAS:[],UI_CHANGING_TOOLS:new Set(),beginTurn:()=>1,endTurn(){},narrate(){},$:()=>({}),addBubble:(role,text)=>{if(text)bubbles.push(text);return {classList:{add(){}},remove(){}};},finishBubble(){},stripGuidance:t=>t,stateBrief:()=>({}),executeTool:async()=>({ok:true}),requestModel:async o=>{assert.equal(o.toolChoice,'auto');requests++;return {text:'',toolCalls:[{id:'c'+requests,function:{name:'advance_step',arguments:'{}'}}],reasoning:'r'};}};
vm.createContext(c);vm.runInContext(fs.readFileSync('web/agent/agent-loop.js','utf8'),c);vm.runInContext('showToolCall = () => {};',c);
(async()=>{await c.runAgentTurn('跑完全程');assert.equal(requests,4);assert.ok(bubbles.some(t=>t.startsWith("我会")));assert.equal(c.chat.history.filter(m=>m.role==='tool').length,4);assert.match(c.chat.history.at(-1).content,/已暂停/);assert.equal(c.chat.history.filter(m=>m.tool_calls).length,4);console.log('PASS: four requests, complete receipts, local pause, no fifth request');})().catch(e=>{console.error(e);process.exitCode=1});

assert.equal(c.toolOutcome({function:{name:'advance_step'}},{ok:true,to:3,step_name:'构建模型'}),'已进入第 3 步：构建模型。');
assert.match(c.toolOutcome({function:{name:'select_ligand'}},{ok:true,ligand:{id:'L06',name:'PEPA 核'}}),/已选择配体 L06/);
assert.match(c.toolOutcome({function:{name:'advance_step'}},{ok:false,error:'未选择离子'}),/未完成：未选择离子/);
console.log('PASS: plan fallback and factual per-tool success/failure summaries');
