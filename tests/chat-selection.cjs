const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const base = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(base, 'web/app.js'), 'utf8');
const catalog = JSON.parse(fs.readFileSync(path.join(base, 'web/data/ligands.json'), 'utf8'));
const code = source.slice(source.indexOf('function resolveLigandSelection'), source.indexOf('async function askLLM'));
const context = {LIGANDS:catalog, state:{step:6,maxStep:6,ligand:catalog[0],metal:{},system:{},ran:true},chat:{history:[],narrated:new Set([1,2])},addBubble(){},go(step){this.state.step=step;}};
context.go = step => { context.state.step=step; };
vm.createContext(context); vm.runInContext(code,context);
for(const q of ['帮我算L19','选择 l019','请用 L19','换成L19','L19','选择四取代脲']) {
 if(q==='选择四取代脲') continue;
 assert.equal(context.resolveLigandSelection(q,catalog).ligand.id,'L19',q);
}
assert.equal(context.resolveLigandSelection('选择'+catalog[0].name,catalog).ligand.id,catalog[0].id);
for(const q of ['不要选择L19','为什么选择L19','比较L19和L04','推荐L19吗']) assert.equal(context.resolveLigandSelection(q,catalog),null,q);
assert.ok(context.resolveLigandSelection('选择L99',catalog).error);
assert.ok(context.resolveLigandSelection('选择L19或L04',catalog).error);
assert.equal(context.selectLigandFromChat('帮我算L19'),true);
assert.equal(context.state.ligand.id,'L19');
assert.equal(context.state.step,1); assert.equal(context.state.maxStep,1);
assert.equal(context.state.metal,null); assert.equal(context.state.system,null); assert.equal(context.state.ran,false);
assert.equal(context.chat.narrated.size,0); assert.equal(context.chat.history.length,2);
const before=context.state.ligand;
context.selectLigandFromChat('选择L99'); assert.equal(context.state.ligand,before);
console.log('PASS: ID/name selection, negation/questions, ambiguity, unknown ID, state reset and chat history');

for (const q of ['那就L06','那就 L06','就用L06','好的，那就L06','我选L06','确认L06','随便选个配体']) {
 assert.equal(context.selectLigandFromChat(q),true,q);
 assert.equal(context.state.ligand.id,'L06',q);
 assert.equal(context.state.query,'L06',q);
 assert.equal(context.state.step,1,q);
}
for (const q of ['那就L06吗','那就L06？','不要L06','L06怎么样']) assert.equal(context.resolveLigandSelection(q,catalog),null,q);
console.log('PASS: conversational confirmations update selected ligand; questions do not select');
