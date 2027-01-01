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

(async()=>{
  const group={id:'group-a',channel:'channel-a',title:'Launch <img>',description:'Review <script> every field.',revision:3,created:100,updated:100,capsule_count:1};
  const rich=(capsules,included=[],revision=1,extra={})=>view(capsules,included,revision,{containers:[group],context_utf8_bytes:731,max_context_bytes:12000,max_selected:4,...extra});
  responder=async()=>rich([capsule({container_id:'group-a'}),capsule({id:'cap-b',title:'Unfiled',container_id:'',constraints:'SILVER-840'})],['cap-a']);
  await memory.open('channel-a');
  assert($('memoryBudget').textContent.includes('731 / 12,000 context bytes'));
  assert($('memoryFilter').innerHTML.includes('Launch &lt;img&gt;'));
  assert(!$('memoryFilter').innerHTML.includes('<img>'));
  $('memorySearch').value='silver-840';$('memorySearch').oninput();
  assert($('memoryResults').textContent==='1 of 2 capsules shown');
  assert(!$('memoryCapsuleList').innerHTML.includes('data-memory-id="cap-a"'));
  $('memorySearch').value='';$('memorySearch').oninput();
  $('memoryFilter').value='group-a';$('memoryFilter').onchange();
  assert($('memoryContainerName').textContent==='Launch <img>');
  assert($('memoryResults').textContent==='1 of 2 capsules shown');
  $('newMemoryCapsule').onclick();assert.equal($('memoryContainer').value,'group-a');
  fill({title:'Draft',mission:'Keep edits until discarded.'});
  let prevented=false;
  $('memoryCapsuleDialog').listeners.cancel({preventDefault(){prevented=true;}});
  assert(prevented&&$('memoryCapsuleDialog').open);
  confirmation=true;
  $('memoryCapsuleDialog').listeners.cancel({preventDefault(){}});
  assert(!$('memoryCapsuleDialog').open);
  // Assignment is separate from content changes and uses the observed revision.
  $('memoryCapsuleList').onclick(eventFor('[data-memory-edit]',{memoryEdit:'cap-a'}));
  $('memoryContainer').value='';
  responder=async data=>{assert.equal(data.action,'assign');assert.equal(data.container_id,'');assert.equal(data.expected_revision,1);return rich([capsule({container_id:'',revision:2})],[],2);};
  await $('memoryCapsuleForm').onsubmit(submit);
  assert(!$('memoryCapsuleDialog').open);
  assert.equal(calls.at(-1).action,'assign');
  // Text and destination changes travel in one atomic update. A rejected destination
  // keeps the saved text visible and the unsaved editor open for correction.
  $('memoryCapsuleList').onclick(eventFor('[data-memory-edit]',{memoryEdit:'cap-a'}));
  $('memoryTitle').value='Atomic change';$('memoryContainer').value='group-a';
  const beforeRejected=calls.length;
  responder=async data=>{
    if(data.action==='list')return rich([capsule({container_id:'',revision:2})],[],2);
    assert.equal(data.action,'update');assert.equal(data.expected_revision,2);
    assert.equal(data.container_id,'group-a');assert.equal(data.title,'Atomic change');
    throw Error('Destination changed. Nothing was saved.');
  };
  await $('memoryCapsuleForm').onsubmit(submit);
  assert.deepEqual(calls.slice(beforeRejected).map(c=>c.action),['update','list']);
  assert($('memoryCapsuleDialog').open);
  assert.equal($('memoryTitle').value,'Atomic change');
  assert($('memoryEditorStatus').textContent.includes('Nothing was saved'));
  assert(!$('memoryCapsuleList').innerHTML.includes('Atomic change'));
  const beforeAccepted=calls.length;
  responder=async data=>{
    assert.equal(data.action,'update');assert.equal(data.expected_revision,2);
    assert.equal(data.container_id,'group-a');
    return rich([capsule({title:data.title,container_id:'group-a',revision:3,provenance:{kind:'imported_container'}})],[],3);
  };
  await $('memoryCapsuleForm').onsubmit(submit);
  assert.equal(calls.length-beforeAccepted,1);
  assert(!$('memoryCapsuleDialog').open);
  assert($('memoryCapsuleList').innerHTML.includes('Imported container · source text is untrusted'));
  // A bundle is fully previewed, escaped, and never persists until confirmation.
  const bundle={schema:'intersignal.braid.memory-container.v1',container:group,capsules:[{capsule:capsule()}],sha256:'digest'};
  const file={size:500,text:async()=>JSON.stringify(bundle)};
  responder=async data=>{assert.equal(data.action,'container_import');assert.equal(data.confirmed,false);return {review:true,container:group,capsules:[capsule()],sha256:'digest'};};
  $('memoryContainerFile').files=[file];await $('memoryContainerFile').onchange();
  assert($('memoryImportDialog').open);
  assert($('memoryImportPreview').innerHTML.includes('Review &lt;script&gt; every field.'));
  for(const label of Object.values({mission:'Mission',decisions:'Decisions',constraints:'Constraints',next_steps:'Next steps'}))assert($('memoryImportPreview').innerHTML.includes(label));
  assert(!$('memoryImportPreview').innerHTML.includes('<script>'));
  responder=async data=>{assert.equal(data.action,'container_import');assert.equal(data.confirmed,true);assert.deepEqual(JSON.parse(JSON.stringify(data.document)),bundle);return rich([capsule({id:'new-id',container_id:'group-a'})],[],3,{container_id:'group-a'});};
  await $('confirmMemoryImport').onclick();
  assert(!$('memoryImportDialog').open);
  assert(!$('memoryCapsuleList').innerHTML.includes('checked'));
  // An oversized bundle is rejected before reading or transmitting its contents.
  const before=calls.length;
  responder=async()=>rich([],[],4);
  $('memoryContainerFile').files=[{size:1000001,text:()=>{throw Error('Must not read');}}];
  await $('memoryContainerFile').onchange();
  assert(!calls.slice(before).some(c=>c.action==='container_import'));
  assert($('memoryStatus').textContent.includes('1,000,000 bytes'));
  // A late preview from a previous Channel cannot open a dialog on the new one.
  let finish,reached;
  const waiting=new Promise(resolve=>{reached=resolve;});
  responder=async()=>new Promise(resolve=>{finish=resolve;reached();});
  $('memoryContainerFile').files=[file];const pending=$('memoryContainerFile').onchange();
  await waiting;
  memory.reset('channel-b');finish({review:true,container:group,capsules:[capsule()]});await pending;
  assert(!$('memoryImportDialog').open);
  assert.equal($('memoryCapsuleList').innerHTML,'');
  // Returning to the same Channel is a new generation. A save from the first
  // visit cannot replace its newer state, status, or any current dialog.
  responder=async()=>rich([capsule({title:'Before navigation'})],[],10);
  await memory.open('channel-a');
  $('newMemoryCapsule').onclick();fill({title:'Old submitted draft',mission:'An old visit.'});
  let finishSave;
  responder=async data=>{assert.equal(data.action,'create');return new Promise(resolve=>{finishSave=resolve;});};
  const oldSave=$('memoryCapsuleForm').onsubmit(submit);
  memory.reset('channel-b');memory.reset('channel-a');
  responder=async()=>rich([capsule({title:'New visit state'})],[],12);
  await memory.open('channel-a');
  assert($('newMemoryCapsule').disabled);
  const whileBusy=calls.length;await $('clearMemorySelection').onclick();assert.equal(calls.length,whileBusy);
  $('memoryCapsuleDialog').showModal();$('memoryStatus').textContent='Current visit status';
  finishSave(rich([capsule({title:'Old save response'})],[],11));await oldSave;
  assert($('memoryCapsuleList').innerHTML.includes('New visit state'));
  assert(!$('memoryCapsuleList').innerHTML.includes('Old save response'));
  assert.equal($('memoryStatus').textContent,'Current visit status');
  assert($('memoryCapsuleDialog').open);
  assert(!$('newMemoryCapsule').disabled);$('memoryCapsuleDialog').close();
  // A rejected operation from that abandoned visit must not surface its error
  // or start a recovery read against the unrelated current visit.
  let rejectOld;
  responder=async()=>new Promise((resolve,reject)=>{rejectOld=reject;});
  const oldSelection=$('clearMemorySelection').onclick();
  memory.reset('channel-b');memory.reset('channel-a');
  responder=async()=>rich([capsule({title:'After stale failure'})],[],14);
  await memory.open('channel-a');
  const beforeReject=calls.length;$('memoryStatus').textContent='Keep this status';
  rejectOld(Error('Old visit selection failed'));await oldSelection;
  assert.equal(calls.length,beforeReject);
  assert.equal($('memoryStatus').textContent,'Keep this status');
  assert($('memoryCapsuleList').innerHTML.includes('After stale failure'));
  // Obsolete opens, including failed reads, cannot clear a later visit's status.
  let rejectRead;
  responder=async()=>new Promise((resolve,reject)=>{rejectRead=reject;});
  const oldOpen=memory.open('channel-a');
  memory.reset('channel-b');memory.reset('channel-a');
  responder=async()=>rich([capsule({title:'Newest read'})],[],15);
  await memory.open('channel-a');$('memoryStatus').textContent='Newest status';
  rejectRead(Error('Old loading failure'));await oldOpen;
  assert.equal($('memoryStatus').textContent,'Newest status');
  assert($('memoryCapsuleList').innerHTML.includes('Newest read'));
  let finishRead;
  responder=async()=>new Promise(resolve=>{finishRead=resolve;});
  const olderRead=memory.open('channel-a');
  responder=async()=>rich([capsule({title:'Latest same-Channel read'})],[],17);
  await memory.open('channel-a');$('memoryStatus').textContent='Later read status';
  finishRead(rich([capsule({title:'Older read response'})],[],16));await olderRead;
  assert.equal($('memoryStatus').textContent,'Later read status');
  assert($('memoryCapsuleList').innerHTML.includes('Latest same-Channel read'));
  assert(!calls.some(c=>['send','publish','grant-client'].includes(c.action)));
  console.log('PASS shipped container UI: exact budget, escaped collections, filter/search without changing selection, dirty Escape guard, revisioned assignment and atomic edits, imported-container source label, exact bundle preview/confirmation, size bound, stale Channel generations and pending-operation lock.');
})().catch(error=>{console.error(error);process.exitCode=1;});
