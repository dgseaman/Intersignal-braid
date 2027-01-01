/* Run the shipped recovery UI against durable-history API boundaries. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const shipped=fs.readFileSync(path.join(__dirname,'../braid_client/static/memory-capsules.js'),'utf8');
const plain=x=>JSON.parse(JSON.stringify(x));
class Element{
  constructor(id){Object.assign(this,{id,value:'',textContent:'',innerHTML:'',disabled:false,hidden:false,open:false,files:[],listeners:{},attrs:{}});}
  setAttribute(k,v){this.attrs[k]=v;} removeAttribute(k){delete this.attrs[k];}
  addEventListener(k,f){this.listeners[k]=f;} replaceChildren(){this.innerHTML='';}
  showModal(){this.open=true;} close(){const opened=this.open;this.open=false;if(opened)this.listeners.close?.();}
  focus(){this.focused=true;} click(){}
}
const cap=(overrides={})=>({id:'cap-a',channel:'channel-a',revision:3,title:'Current capsule',mission:'Current mission',decisions:'A new decision',constraints:'Keep source records',next_steps:'Continue',provenance:{kind:'local'},container_id:'',created:100,updated:300,...overrides});
const entry=(revision,overrides={})=>({revision,operation:'edit',recorded_at:100*revision,sha256:'digest-'+revision,capsule:cap({revision,...overrides})});
const old=()=>entry(2,{title:'Older <img src=x>',mission:'Source <script>literal</script>',decisions:'Earlier choice',container_id:'missing-container',provenance:{kind:'imported_file',source_id:'unverified <img>'}});
const history=(extra={})=>({capsule_id:'cap-a',channel_id:'channel-a',current_revision:3,deleted:false,history_start_revision:2,revisions:[entry(3),old()],pagination:{has_more:false,next_before:null,total:2,limit:30},...extra});
const state=(extra={})=>({channel_id:'channel-a',capsules:[cap()],included_ids:['cap-a'],selection_revision:4,containers:[{id:'existing-group',title:'Existing group',description:'',capsule_count:0}],use_in_chat:true,archived:false,...extra});
const event=(selector,data)=>({target:{closest:s=>s===selector?{dataset:data}:null}});
function fixture(){
  const nodes=new Map(),calls=[];
  const $=id=>{if(!nodes.has(id))nodes.set(id,new Element(id));return nodes.get(id);};
  let responder=async data=>{if(data.action==='list')return state();throw Error('Unexpected API '+JSON.stringify(data));},confirmed=false;
  const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const document={getElementById:$,querySelectorAll:()=>[],createElement:()=>new Element('a')};
  const context={TextEncoder,Blob,console,confirm:()=>confirmed,setTimeout:f=>f(),URL:{createObjectURL:()=>'',revokeObjectURL(){}},document,window:{document,BraidDesktop:{esc,api:async(route,data)=>{assert.equal(route,'memory');calls.push(plain(data));return responder(plain(data));}}}};
  vm.createContext(context);vm.runInContext(shipped,context);
  return{$,calls,memory:context.window.BraidMemory,respond:f=>{responder=f;},confirm:value=>{confirmed=value;},openHistory:()=> $('memoryCapsuleList').onclick(event('[data-memory-history]',{memoryHistory:'cap-a'})),choose:revision=>$('memoryRevisionList').onclick(event('[data-memory-revision]',{memoryRevision:String(revision)}))};
}
(async()=>{
  // Existing views stay local and do not automatically read or include history.
  let f=fixture();await f.memory.open('channel-a');
  assert.deepEqual(f.calls.map(c=>c.action),['list']);
  assert(f.$('memoryCapsuleList').innerHTML.includes('History &amp; restore'));
  assert(f.$('memoryCapsuleList').innerHTML.includes('Move to Trash'));

  // Full exact text/provenance and the migration boundary are escaped and explicit.
  f.respond(async data=>{assert.equal(data.action,'history');return history();});
  await f.openHistory();assert(f.$('memoryHistoryDialog').open);
  assert(f.$('memoryHistorySummary').textContent.includes('begins at revision 2'));
  assert(f.$('restoreMemoryRevision').disabled);
  f.respond(async data=>{assert.deepEqual(data,{action:'revision',id:'cap-a',revision:2});return {...old(),current_revision:3,deleted:false};});
  await f.choose(2);
  assert(f.$('memoryRevisionDetail').innerHTML.includes('&lt;script&gt;literal&lt;/script&gt;'));
  assert(f.$('memoryRevisionDetail').innerHTML.includes('unverified &lt;img&gt;'));
  assert(!f.$('memoryRevisionDetail').innerHTML.includes('<script>'));
  assert(f.$('memoryRevisionChanges').innerHTML.includes('Mission changed'));
  assert(f.$('memoryRevisionChanges').innerHTML.includes('Current mission'));
  assert(f.$('memoryRevisionChanges').innerHTML.includes('Earlier choice'));
  assert(f.$('memoryRestoreNotice').textContent.includes('container is unavailable'));
  assert(f.$('memoryRestoreNotice').textContent.includes('does not restore inclusion'));
  assert.equal(f.$('memoryRestoreContainer').value,'');assert(!f.$('restoreMemoryRevision').disabled);

  // Restoring requires a separate deliberate confirmation and sends only source/head identities.
  let count=f.calls.length;await f.$('restoreMemoryRevision').onclick();assert.equal(f.calls.length,count);
  f.confirm(true);f.respond(async data=>{
    assert.deepEqual(data,{action:'restore',id:'cap-a',revision:2,expected_revision:3,confirmed:true});
    assert(!('included' in data)&&!('provenance' in data));
    return state({capsules:[cap({revision:4,title:'Older <img src=x>'})],included_ids:[],restored_revision:4,container_fallback:true,warning:'Original container missing; restored as Unfiled.'});
  });
  await f.$('restoreMemoryRevision').onclick();
  assert(!f.$('memoryHistoryDialog').open);
  assert(f.$('memoryStatus').textContent.includes('revision 4'));
  assert(f.$('memoryStatus').textContent.includes('Inclusion is off'));
  assert(!f.$('memoryCapsuleList').innerHTML.includes(' checked'));
  assert(f.$('memoryStatus').textContent.includes('Original container missing'));

  // Restore provenance is displayed only when the backend records the source revision.
  f.respond(async()=>history({current_revision:4,revisions:[{...entry(4),operation:'restore',source_revision:2},old()]}));
  await f.openHistory();
  assert(f.$('memoryRevisionList').innerHTML.includes('restored from saved revision 2'));
  assert(f.$('memoryRevisionDetail').innerHTML.includes('restored from saved revision 2'));
  f.$('memoryHistoryDialog').close();
  f.respond(async()=>history({current_revision:4,revisions:[{...entry(4),operation:'restore'},old()]}));
  await f.openHistory();
  assert(!f.$('memoryRevisionDetail').innerHTML.includes('restored from saved revision'));
  f.$('memoryHistoryDialog').close();

  // A concurrent newer head cannot be silently replaced from an old review.
  f=fixture();await f.memory.open('channel-a');f.respond(async()=>history());await f.openHistory();
  f.respond(async()=>({...old(),current_revision:4,deleted:false}));await f.choose(2);
  assert(f.$('restoreMemoryRevision').disabled);
  assert(f.$('memoryHistoryStatus').textContent.includes('Refresh versions'));
  f.confirm(true);count=f.calls.length;await f.$('restoreMemoryRevision').onclick();assert.equal(f.calls.length,count);

  // Trash never exposes inclusion controls; a deleted head can be restored after inspecting exact text.
  f=fixture();await f.memory.open('channel-a');
  const deleted=cap({revision:5,current_revision:5,deleted:true,deleted_at:500,title:'Deleted <img>'});
  f.respond(async data=>{assert.equal(data.action,'trash');return {channel_id:'channel-a',capsules:[deleted],pagination:{has_more:false,total:1,next_before:null}};});
  await f.$('openMemoryTrash').onclick();assert(f.$('memoryTrashDialog').open);
  assert(f.$('memoryTrashList').innerHTML.includes('Deleted &lt;img&gt;'));
  assert(!f.$('memoryTrashList').innerHTML.includes('data-memory-include'));
  f.respond(async data=>{assert.equal(data.action,'history');return history({current_revision:5,deleted:true,revisions:[{...entry(5),operation:'delete',capsule:deleted},old()]});});
  await f.$('memoryTrashList').onclick(event('[data-memory-trash-history]',{memoryTrashHistory:'cap-a'}));
  assert(!f.$('restoreMemoryRevision').disabled);
  assert(f.$('memoryRevisionChanges').innerHTML.includes('returns this capsule to the active list'));
  f.$('memoryRestoreContainer').value='existing-group';f.confirm(true);
  f.respond(async data=>{assert.equal(data.container_id,'existing-group');assert.equal(data.expected_revision,5);return state({capsules:[cap({revision:6})],included_ids:[],restored_revision:6});});
  await f.$('restoreMemoryRevision').onclick();
  assert(!f.$('memoryTrashDialog').open&&!f.$('memoryHistoryDialog').open);

  // Capacity/permission failures preserve the review; no changed text or inclusion is invented.
  f=fixture();await f.memory.open('channel-a');f.respond(async()=>history());await f.openHistory();
  f.respond(async()=>({...old(),current_revision:3,deleted:false}));await f.choose(2);
  f.$('memoryRestoreContainer').value='existing-group';f.confirm(true);
  f.respond(async data=>{if(data.action==='restore')throw Error('Container is full. Nothing was saved.');assert.equal(data.action,'list');return state();});
  await f.$('restoreMemoryRevision').onclick();
  assert(f.$('memoryHistoryDialog').open);
  assert(f.$('memoryHistoryStatus').textContent.includes('Nothing was saved'));
  assert(f.$('memoryRevisionDetail').innerHTML.includes('Source &lt;script&gt;literal'));
  assert(f.$('memoryCapsuleList').innerHTML.includes(' checked'));

  // Older pages merge without duplicate revisions; a changed head forces a new review.
  f=fixture();await f.memory.open('channel-a');f.respond(async()=>history({pagination:{has_more:true,next_before:2,total:4}}));await f.openHistory();
  f.respond(async data=>{assert.equal(data.before,2);return history({revisions:[old(),entry(1)],pagination:{has_more:false,total:4,next_before:null}});});
  await f.$('moreMemoryHistory').onclick();
  assert.equal((f.$('memoryRevisionList').innerHTML.match(/data-memory-revision=/g)||[]).length,3);
  assert(f.$('moreMemoryHistory').hidden);

  // Archived Channels retain inspectable records while restore remains unavailable.
  f=fixture();f.respond(async()=>state({archived:true}));await f.memory.open('channel-a');
  f.respond(async()=>history({deleted:true}));await f.openHistory();
  assert(f.$('memoryHistoryDialog').open&&f.$('restoreMemoryRevision').disabled);
  f.confirm(true);count=f.calls.length;await f.$('restoreMemoryRevision').onclick();assert.equal(f.calls.length,count);

  // Delayed history/trash responses cannot disclose an abandoned Channel's record.
  f=fixture();await f.memory.open('channel-a');let finish;
  f.respond(async()=>new Promise(resolve=>{finish=resolve;}));const pending=f.openHistory();
  f.memory.reset('channel-b');finish(history());await pending;
  assert(!f.$('memoryHistoryDialog').open&&f.$('memoryRevisionDetail').innerHTML==='');
  f.respond(async()=>state());await f.memory.open('channel-a');
  f.respond(async()=>new Promise(resolve=>{finish=resolve;}));const trash=f.$('openMemoryTrash').onclick();
  f.memory.reset('channel-b');finish({channel_id:'channel-a',capsules:[deleted],pagination:{total:1}});await trash;
  assert(!f.$('memoryTrashDialog').open&&f.$('memoryTrashList').innerHTML==='');
  assert(!f.calls.some(c=>['purge','send','publish','grant-client','select'].includes(c.action)));
  console.log('PASS recoverable memory UI: exact escaped revisions, honest migration boundary, changed-field comparison, explicit revision-bound restore, inclusion off, Trash recovery, capacity failure preservation, archived read-only inspection, pagination and stale-Channel isolation.');
})().catch(error=>{console.error(error);process.exitCode=1;});
