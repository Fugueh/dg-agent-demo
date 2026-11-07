const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const app = fs.readFileSync('web/app.js','utf8');
const ligands = JSON.parse(fs.readFileSync('web/data/ligands.json','utf8'));
const metals = JSON.parse(fs.readFileSync('web/data/metals.json','utf8'));
const c = {LIGANDS:ligands,LIGAND_BY_ID:Object.fromEntries(ligands.map(l=>[l.id,l])),METALS:metals,STEPS:Array(7).fill('步骤'),state:{step:1,maxStep:1,ligand:null,metal:null,system:null,ran:false},chat:{gen:1,narrated:new Set()},metalOf:k=>metals.find(m=>m.key===k)};
c.go = n => c.state.step=n;
c.getJSON = async p => JSON.parse(fs.readFileSync('web/'+p,'utf8'));
vm.createContext(c);
vm.runInContext(app.slice(app.indexOf('function stateBrief'),app.indexOf('function resolveLigandSelection')),c);
vm.runInContext(fs.readFileSync('web/agent/tool-schemas.js','utf8')+'\nTOOL_SCHEMAS=buildToolSchemas(LIGANDS,METALS);',c);
vm.runInContext(fs.readFileSync('web/agent/tool-executor.js','utf8'),c);
const call=(name,args)=>c.executeTool({id:'test',function:{name,arguments:JSON.stringify(args)}});
(async()=>{
 assert.equal((await call('advance_step',{})).ok,false);
 const r=await call('search_ligands',{donor_elements:['S'],min_denticity:2});
 assert.equal(r.ok,true);assert.ok(r.candidates.length>0);assert.ok(r.candidates.every(l=>l.donor_elements.includes('S')&&l.denticity>=2));assert.equal(c.state.ligand,null);
 console.log('PASS: sulfur search is read-only:',r.candidates.map(l=>l.id).join(','));
 assert.equal((await call('select_ligand',{ligand_id:'L06'})).ok,true);assert.equal(c.state.ligand.id,'L06');
 assert.equal((await call('advance_step',{})).ok,true);assert.equal(c.state.step,2);
 assert.equal((await call('advance_step',{})).ok,false);
 assert.equal((await call('select_metal',{metal:'Eu'})).ok,true);assert.ok(c.state.system);
 for(const n of [3,4,5]){assert.equal((await call('advance_step',{})).ok,true);assert.equal(c.state.step,n);}
 assert.equal((await call('advance_step',{})).ok,false);c.state.ran=true;
 for(const n of [6,7]){assert.equal((await call('advance_step',{})).ok,true);assert.equal(c.state.step,n);}
 assert.equal((await call('advance_step',{})).ok,false);
 console.log('PASS: selection, metal loading, all step prerequisites');
 for(const [name,args] of [['select_ligand',{ligand_id:'L99'}],['unknown',{}],['select_metal',{metal:'Eu',extra:1}],['search_ligands',{limit:0}]])assert.equal((await call(name,args)).ok,false);
 assert.equal((await c.executeTool({function:{name:'select_ligand',arguments:'{'}})).ok,false);
 console.log('PASS: unknown tools, IDs, invalid JSON and schema rejected');
 let release;c.getJSON=()=>new Promise(r=>release=r);
 const pending=call('select_metal',{metal:'Am'});await call('select_ligand',{ligand_id:'L19'});release({});assert.equal((await pending).ok,false);assert.equal(c.state.metal,null);
 console.log('PASS: switching ligand invalidates pending metal load');
 const g=c.chat.gen;
 const pendingStop=c.executeTool({id:'t',function:{name:'select_metal',arguments:'{"metal":"Eu"}'}},{isCancelled:()=>c.chat.gen!==g});
 c.chat.gen++;release({});const stopped=await pendingStop;
 assert.equal(stopped.ok,false);assert.equal(c.state.metal,null);
 console.log('PASS: pending metal load is dropped after the chat turn is cleared');
})().catch(e=>{console.error(e);process.exitCode=1;});
