/* Execute the shipped UI boundary logic without a browser or network. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
class Node {
  constructor(id=''){this.id=id;this.dataset={};this.value='';this.disabled=false;this.hidden=false;this.open=false;this.attrs={};this.classes=new Set();this.listeners={};this._html='';this.classList={add:x=>this.classes.add(x),toggle:(x,on)=>on?this.classes.add(x):this.classes.delete(x)};}
  set innerHTML(s){this._html=s;}
  get innerHTML(){return this._html;}
  setAttribute(k,v){this.attrs[k]=v;}
  removeAttribute(k){delete this.attrs[k];}
  insertAdjacentHTML(where,s){this._html=where==='afterbegin'?s+this._html:this._html+s;}
  replaceChildren(){this._html='';}
  addEventListener(k,fn){this.listeners[k]=fn;}
  querySelector(s){if(s==='.empty-list')return this._html.includes('empty-list')?{}:null;if(s==='input')return this._html.includes('<input')?{}:null;return null;}
  querySelectorAll(selector){return this.selection?.[selector]||[];}
  showModal(){this.open=true;}
  close(){this.open=false;this.listeners.close?.();}
}
const nodes=new Map(),events={},documentEvents={};
const $=id=>{if(!nodes.has(id))nodes.set(id,new Node(id));return nodes.get(id);};
const requests=[];
let responder=async()=>({});
const context={console,Map,Set,JSON,Date,String,Math,Promise,location:{origin:'http://127.0.0.1:54321'},CustomEvent:function(type,options){this.type=type;this.detail=options.detail;},document:{getElementById:$,querySelector:()=>$('.mail-layout'),querySelectorAll:()=>[],addEventListener:(k,fn)=>{(documentEvents[k]??=[]).push(fn);}},window:{addEventListener:(k,fn)=>{(events[k]??=[]).push(fn);},dispatchEvent:e=>{for(const fn of events[e.type]||[])fn(e);},BraidDesktop:{api:async(...args)=>{requests.push(args);return responder(...args);},refresh:async()=>{},toast:message=>{throw Error(message);},job:async()=>{throw Error('Unexpected send');}}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../braid_client/static/workspace20.js'),'utf8'),context);
const api=context.window.BraidApprovals;
const ids=items=>Array.from(items,p=>p.id);
const proposal=(id,state,extra={})=>({id,state,kind:'handoff',target:'rig-a',title:id,text:'<img src=x onerror=bad()>',provenance:{client_name:'#1 Client'},handoff_steps:[],...extra});
const draft=proposal('draft','approved_draft',{kind:'note',target:'allowed',note_id:'draft-note',handoff_steps:[{label:'Proposed',observed:true},{label:'Awaiting approval',observed:true},{label:'Local draft',observed:true}]});
const state={settings:{name:'This rig'},peers:[{id:'rig-a',name:'Approved rig'}],channels:[{id:'allowed',descriptor:{name:'Allowed'},policy:{}},{id:'hidden',descriptor:{name:'Hidden'},policy:{}},{id:'paused',descriptor:{name:'Paused'},policy:{paused:true}}],approvals:{clients:[{id:'client',name:'Client',tools:['read_permitted_context'],channels:['allowed','paused'],rigs:[]},{id:'revoked',name:'Revoked',revoked:true,tools:['read_permitted_context'],channels:['hidden'],rigs:[]}],contexts:[{id:'excerpt',client_id:'client',channel_id:'allowed',title:'#1 Excerpt'}],proposals:[proposal('pending','awaiting_approval'),proposal('approved','approved'),proposal('done','accepted'),draft,proposal('unknown','outcome_unknown'),proposal('ack','outcome_unknown',{acknowledged:true,archived:true}),proposal('rejected','rejected',{archived:true})]}};
assert.deepEqual(ids(api.proposalItems(state,'inbox')),['pending','approved','unknown']);
assert.deepEqual(ids(api.proposalItems(state,'reviews')),['done','draft','ack','rejected']);
assert.deepEqual(ids(api.proposalItems(state,'archive')),['ack','rejected']);
assert.equal(api.inboxCount(state),3);assert.equal(api.attentionCount(state),3);
assert.deepEqual(ids(api.proposalItems(state,'inbox','','another-rig')),[]);
assert.deepEqual(Array.from(api.contextChoices(state,'client'),r=>Array.from(r)),[['allowed','#Allowed']]);
assert.equal(api.contextChoices(state,'revoked').length,0);
api.prepend(state,'inbox','','','',3);
assert.equal($('folderMeta').textContent,'3 proposals · 3 handoffs');
assert(!$('messageList').innerHTML.includes('proposal:done'));
assert($('messageList').innerHTML.includes('&lt;img'));
api.reader('proposal:draft',state);
assert($('readingPane').innerHTML.includes('Open local draft'));
assert(!$('readingPane').innerHTML.includes('>Sent<'));
assert(!$('readingPane').innerHTML.includes('Available to chat'));
api.reader('proposal:approved',state);
assert($('readingPane').innerHTML.includes('Cancel handoff'));
api.reader('proposal:ack',state);
assert($('readingPane').innerHTML.includes('Outcome unconfirmed'));
assert($('readingPane').innerHTML.includes('may already have arrived'));
assert(!$('readingPane').innerHTML.includes('data-review="send"'));
const graph={notice:'Saved facts',nodes:[{id:'rig',kind:'rig',name:'Rig',status:'Local'},{id:'rig2',kind:'rig',name:'Rig 2',status:'Approved'},{id:'model',kind:'model',name:'Model',status:'Configured'},{id:'client',kind:'mcp_client',name:'Client',status:'Authorized'},{id:'channel',kind:'channel',name:'Channel',status:'Local'},{id:'folio',kind:'folio',name:'Folio',status:'Reviewed'}],edges:[{source:'rig',target:'channel',relation:'Saved scope'},{source:'rig',target:'folio',relation:'Local output'},{source:'rig',target:'rig2',relation:'Approved trust'},{source:'rig',target:'model',relation:'Configured backend'}]};
const geometry=api.graphGeometry(graph);
assert(geometry.paths[0].d.includes(' Q'));
assert(geometry.paths[1].d.includes(' Q'));
assert(geometry.paths[2].d.includes(' Q'));
assert(geometry.paths[3].d.includes(' L'));
assert(geometry.height>=340);
const crowded={nodes:[...graph.nodes,...[2,3,4].map(i=>({id:'rig'+(i+1),kind:'rig',name:'Rig '+i,status:'Approved'}))],edges:[{source:'rig5',target:'folio',relation:'Long lower-row link'}]};
const routed=api.graphGeometry(crowded),route=routed.paths[0].route;
assert(route&&route.length===6,'Long row-spanning edges must use side-gap rails');
for(let i=1;i<route.length;i++) {
  const a=route[i-1],b=route[i];
  for(const [id,n] of routed.positions) {
    if(id==='rig5'||id==='folio')continue;
    const minX=n.x-80,maxX=n.x+80,minY=n.y-28,maxY=n.y+28;
    const crosses=a[0]===b[0]?a[0]>minX&&a[0]<maxX&&Math.max(a[1],b[1])>minY&&Math.min(a[1],b[1])<maxY
      :a[1]>minY&&a[1]<maxY&&Math.max(a[0],b[0])>minX&&Math.min(a[0],b[0])<maxX;
    assert(!crosses,'A routed edge must not cross another node box: '+id);
  }
}
const eventFor=(selector,button)=>({target:{closest:s=>s===selector?button:null}});
(async()=>{
  const click=documentEvents.click[0];
  api.reader('proposal:approved',state);
  const cancel=new Node();cancel.dataset.review='reject';
  await click(eventFor('[data-review]',cancel));
  assert.deepEqual(JSON.parse(JSON.stringify(requests.at(-1))),['approval',{action:'review',id:'approved',decision:'reject',confirmed:true}]);
  api.reader('proposal:unknown',state);
  const acknowledge=new Node();acknowledge.dataset.review='acknowledge';
  await click(eventFor('[data-review]',acknowledge));
  assert.equal(requests.at(-1)[1].action,'acknowledge');
  assert.equal(requests.at(-1)[1].id,'unknown');
  // Paging records remain selectable even when absent from the bounded snapshot.
  let pages=0;
  responder=async(route,data)=>{assert.equal(route,'approval');assert.equal(data.action,'history');return ++pages===1?{proposals:[proposal('old-1','rejected')],next_cursor:25}:{proposals:[proposal('old-2','accepted')],next_cursor:null};};
  await api.loadHistory();
  assert.deepEqual(ids(api.proposalItems(state,'reviews')),['old-1']);
  await api.loadHistory(true);
  assert.equal(requests.at(-1)[1].before,25);
  assert.deepEqual(ids(api.proposalItems(state,'reviews')),['old-1','old-2']);
  assert(api.reader('proposal:old-2',state));
  assert($('readingPane').innerHTML.includes('Accepted by receiver'));
  responder=async(route,data)=>{assert.equal(data.action,'archive');return proposal('old-2','accepted',{archived:data.archived});};
  const archive=new Node();archive.dataset.review='archive';
  await click(eventFor('[data-review]',archive));
  api.reader('proposal:old-2',state);
  assert($('readingPane').innerHTML.includes('Restore from archive'));
  assert($('readingPane').innerHTML.includes('Accepted by receiver · archived'));
  const restore=new Node();restore.dataset.review='restore';
  await click(eventFor('[data-review]',restore));
  api.reader('proposal:old-2',state);
  assert($('readingPane').innerHTML.includes('Archive proposal'));
  responder=async()=>({proposals:[],next_cursor:null});
  await api.loadHistory();
  api.prepend(state,'reviews','','','',0);
  assert($('messageList').innerHTML.includes('No completed or archived proposals'));
  assert.equal($('folderMeta').textContent,'0 proposals · completed or archived');
  // Real registered UI handlers filter context options and include exact origin.
  for(const ready of events['braid:ready'])ready();
  for(const changed of events['braid:state'])changed({detail:state});
  $('contextClient').value='client';$('contextClient').onchange();
  assert($('contextChannel').innerHTML.includes('#Allowed'));
  assert(!$('contextChannel').innerHTML.includes('#Hidden'));
  $('contextClient').value='revoked';$('contextClient').onchange();
  assert(!$('contextChannel').innerHTML.includes('#Hidden'));
  responder=async(route)=>route==='connections'?graph:{token:'test-only-credential'};
  await $('grantMcpClient').onclick();
  assert.equal($('mcpUrl').value,'http://127.0.0.1:54321');
  assert.equal($('mcpToken').value,'test-only-credential');
  $('connectionsDialog').close();assert.equal($('mcpToken').value,'');
  // Graph paths carry identity attributes; selection highlights only incident edges.
  $('connectionsGraphButton').onclick();
  assert($('connectionsContent').innerHTML.includes('data-source="rig" data-target="channel"'));
  const incident=new Node();incident.dataset={source:'rig',target:'channel'};
  const other=new Node();other.dataset={source:'model',target:'client'};
  $('connectionsContent').selection={'.graph-edge':[incident,other],'[data-node]':[]};
  const node=new Node();node.dataset.node='rig';
  await $('connectionsDialog').listeners.click(eventFor('[data-node]',node));
  assert(incident.classes.has('edge-selected'));assert(!other.classes.has('edge-selected'));
  console.log('PASS shipped review lifecycle controls, history paging, Inbox counts/filtering, scoped context choices, credential origin, safe rendering, curved graph and edge highlighting');
})().catch(error=>{console.error(error);process.exitCode=1;});
