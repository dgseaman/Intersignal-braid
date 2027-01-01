/* Runs the shipped capsule UI against controllable local API boundaries. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
class Node {
  constructor(id=''){this.id=id;this.value='';this.disabled=false;this.hidden=false;this.open=false;this.dataset={};this.attrs={};this.listeners={};this.innerHTML='';this.files=[];}
  setAttribute(key,value){this.attrs[key]=value;}
  removeAttribute(key){delete this.attrs[key];}
  addEventListener(kind,fn){this.listeners[kind]=fn;}
  replaceChildren(){this.innerHTML='';}
  showModal(){this.open=true;}
  close(){const wasOpen=this.open;this.open=false;if(wasOpen)this.listeners.close?.();}
  focus(){}
  click(){this.clicked=true;}
}
const nodes=new Map(),calls=[],downloads=[];
const $=id=>{if(!nodes.has(id))nodes.set(id,new Node(id));return nodes.get(id);};
const esc=value=>String(value??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
let responder=async()=>{throw Error('Unexpected API request');},confirmation=false;
const document={getElementById:$,querySelectorAll:()=>[],createElement:kind=>{assert.equal(kind,'a');const a=new Node();downloads.push(a);return a;}};
const context={TextEncoder,Blob,Set,Object,String,Date,JSON,Error,console,confirm:()=>confirmation,setTimeout:fn=>fn(),URL:{createObjectURL:()=> 'blob:fixture',revokeObjectURL:()=>{}},document,window:{document,BraidDesktop:{esc,api:async(route,data)=>{assert.equal(route,'memory');calls.push(JSON.parse(JSON.stringify(data)));return responder(data);}}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../braid_client/static/memory-capsules.js'),'utf8'),context);
const memory=context.window.BraidMemory;
const capsule=(extra={})=>({id:'cap-a',channel:'channel-a',title:'<img src=x onerror=bad()>',mission:'Carry <script>untrusted</script> text.',decisions:'Keep decisions visible.',constraints:'No network action.',next_steps:'Resume locally.',revision:1,created:100,updated:100,provenance:{kind:'local'},...extra});
const view=(capsules,included=[],revision=1,extra={})=>({channel_id:'channel-a',selection_revision:revision,capsules,included_ids:included,use_in_chat:false,archived:false,...extra});
const eventFor=(selector,data,extra={})=>({target:{closest:s=>s===selector?{dataset:data,...extra}:null}});
const submit={preventDefault(){}};
const fields={title:'memoryTitle',mission:'memoryMission',decisions:'memoryDecisions',constraints:'memoryConstraints',next_steps:'memoryNextSteps'};
const fill=data=>{for(const [key,id] of Object.entries(fields))$(id).value=data[key]||'';};
const channelsSource=fs.readFileSync(path.join(__dirname,'../braid_client/static/channels.js'),'utf8');
const receiptSource=channelsSource.slice(channelsSource.indexOf('  function memoryEvidence('),channelsSource.indexOf('  function evidence('));
const receiptContext={E:esc,JSON,Object};vm.createContext(receiptContext);
vm.runInContext(receiptSource+'\nthis.receipt=memoryEvidence;',receiptContext);
assert.equal(receiptContext.receipt({memory_capsule_count:0}), '');
const receipt=receiptContext.receipt({memory_capsule_count:1,shared_note_count:7,memory_context_sha256:'context-digest',supplied_memory_capsules:[{...capsule(),sha256:'content-digest'}]});
assert(receipt.includes('1 memory capsule supplied'));assert(!receipt.includes('7 memory'));
assert(receipt.includes('&lt;script&gt;'));assert(!receipt.includes('<script>'));
assert(receipt.includes('content-digest'));assert(receipt.includes('context-digest'));
assert(receipt.includes('not internal model attention'));

(async()=>{
  memory.reset('channel-a');
  assert($('newMemoryCapsule').disabled);
  responder=async data=>{assert.equal(data.action,'list');return view([capsule()]);};
  await memory.open('channel-a');
  assert(!$('newMemoryCapsule').disabled);
  assert($('memoryScope').textContent.includes('Channel context is off'));
  assert($('memoryCapsuleList').innerHTML.includes('&lt;img'));
  assert(!$('memoryCapsuleList').innerHTML.includes('<script>'));
  assert(!$('memoryCapsuleList').innerHTML.includes('checked'));
  $('newMemoryCapsule').onclick();assert($('memoryCapsuleDialog').open);
  fill({title:'New mission',mission:'Be useful.',decisions:'Human authored.'});
  responder=async data=>{assert.equal(data.action,'create');assert.equal(data.channel,'channel-a');assert.equal(data.title,'New mission');assert(!('included' in data));return view([capsule({title:data.title,mission:data.mission})],[],2);};
  await $('memoryCapsuleForm').onsubmit(submit);
  assert(!$('memoryCapsuleDialog').open);
  assert($('memoryStatus').textContent.includes('saved locally'));
  // UTF-8 bytes, rather than code-unit length, bound operator-written content.
  $('newMemoryCapsule').onclick();fill({title:'Bytes',mission:'🧵'.repeat(1500)});
  const count=calls.length;
  await $('memoryCapsuleForm').onsubmit(submit);
  assert.equal(calls.length,count);
  assert($('memoryEditorStatus').textContent.includes('6,000 UTF-8 bytes'));
  $('memoryCapsuleDialog').close();
  // Local selection always uses the latest observed selection revision.
  responder=async data=>{assert.equal(data.action,'select');assert.equal(data.selection_revision,2);assert.deepEqual(Array.from(data.capsule_ids),['cap-a']);return view([capsule()],['cap-a'],3);};
  await $('memoryCapsuleList').onchange(eventFor('[data-memory-include]',{memoryInclude:'cap-a'},{checked:true}));
  assert($('memoryCapsuleList').innerHTML.includes('checked'));
  // Edits carry the observed content revision, and the returned inclusion-off state wins.
  $('memoryCapsuleList').onclick(eventFor('[data-memory-edit]',{memoryEdit:'cap-a'}));
  assert($('memoryEditorStatus').textContent.includes('turns inclusion off'));
  fill({title:'Edited',mission:'Human reviewed revision.'});
  responder=async data=>{assert.equal(data.action,'update');assert.equal(data.id,'cap-a');assert.equal(data.expected_revision,1);return view([capsule({title:data.title,revision:2})],[],4);};
  await $('memoryCapsuleForm').onsubmit(submit);
  assert(!$('memoryCapsuleList').innerHTML.includes('checked'));
  // A stale selection error never leaves the attempted checkbox presented as saved.
  responder=async data=>{if(data.action==='select')throw Error('Capsule selection changed. Refresh before saving.');assert.equal(data.action,'list');return view([capsule({revision:2})],[],5);};
  await $('memoryCapsuleList').onchange(eventFor('[data-memory-include]',{memoryInclude:'cap-a'},{checked:true}));
  assert($('memoryStatus').textContent.includes('selection changed'));
  assert(!$('memoryCapsuleList').innerHTML.includes('checked'));
  // Import first previews exact untrusted text. Cancel cannot save anything.
  const portable={format:'braid-memory-capsule',capsule:{title:'Imported <img>',mission:'Untrusted <script> text.',decisions:'Review me.',constraints:'Stay local.',next_steps:'Check source.'}};
  const file={size:JSON.stringify(portable).length,text:async()=>JSON.stringify(portable)};
  responder=async data=>{assert.equal(data.action,'import');assert.equal(data.confirmed,false);return {review:true,capsule:portable.capsule,warning:'Inclusion starts off.',sha256:'f'.repeat(64)};};
  $('memoryCapsuleFile').files=[file];await $('memoryCapsuleFile').onchange();
  assert($('memoryImportDialog').open);
  assert($('memoryImportPreview').innerHTML.includes('&lt;script&gt;'));
  assert(!$('memoryImportPreview').innerHTML.includes('<img>'));
  $('memoryImportDialog').close();
  const beforeCancel=calls.length;await $('confirmMemoryImport').onclick();assert.equal(calls.length,beforeCancel);
  // Confirmation imports the identical reviewed document, without inclusion.
  $('memoryCapsuleFile').files=[file];await $('memoryCapsuleFile').onchange();
  responder=async data=>{assert.equal(data.action,'import');assert.equal(data.confirmed,true);assert.deepEqual(JSON.parse(JSON.stringify(data.document)),portable);return view([capsule({id:'imported',provenance:{kind:'imported_file'}})],[],6);};
  await $('confirmMemoryImport').onclick();
  assert(!$('memoryImportDialog').open);
  assert(!$('memoryCapsuleList').innerHTML.includes('checked'));
  assert($('memoryStatus').textContent.includes('inclusion off'));
  const beforeHuge=calls.length;$('memoryCapsuleFile').files=[{size:20001}];await $('memoryCapsuleFile').onchange();
  // Recovery may read, but a large file is never sent to the import API.
  assert(!calls.slice(beforeHuge).some(data=>data.action==='import'));
  assert($('memoryStatus').textContent.includes('20,000 bytes'));
  // Export is an explicit file action; deletion needs a separate confirmation.
  responder=async data=>{if(data.action==='list')return view([capsule()],[],7);assert.equal(data.action,'export');return portable;};
  await memory.open('channel-a');
  await $('memoryCapsuleList').onclick(eventFor('[data-memory-export]',{memoryExport:'cap-a'}));
  assert.equal(downloads[0].href,'blob:fixture');assert(downloads[0].download.endsWith('.braidmemory'));assert(downloads[0].clicked);
  const beforeDelete=calls.length;
  await $('memoryCapsuleList').onclick(eventFor('[data-memory-delete]',{memoryDelete:'cap-a'}));assert.equal(calls.length,beforeDelete);
  confirmation=true;responder=async data=>{assert.equal(data.action,'delete');assert.equal(data.confirmed,true);assert.equal(data.expected_revision,1);return view([],[],8);};
  await $('memoryCapsuleList').onclick(eventFor('[data-memory-delete]',{memoryDelete:'cap-a'}));
  assert($('memoryCapsuleList').innerHTML.includes('Start with what matters'));
  assert(!calls.some(data=>['publish','send','grant-client'].includes(data.action)));
  // Late results from a different Channel cannot overwrite the active surface.
  let finish;responder=async()=>new Promise(resolve=>{finish=resolve;});
  const pending=memory.open('channel-a');memory.reset('channel-b');finish(view([capsule()]));await pending;
  assert.equal($('memoryCapsuleList').innerHTML,'');assert($('newMemoryCapsule').disabled);
  console.log('PASS shipped capsule UI: safe rendering, UTF-8 bounds, explicit inclusion and revision checks, edit resets, preview/cancel/confirmed import, explicit export/delete, stale-channel isolation.');
})().catch(error=>{console.error(error);process.exitCode=1;});
