/* Execute the shipped UI with delayed API responses to catch cross-Channel races. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../braid_client/static/channels.js'),'utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(options={}){
  const nodes=new Map(),events={},deferred=new Map(),requests=[],sent=[],toasts=[];
  class Element{
    constructor(id){Object.assign(this,{id,value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,checked:false,readOnly:false,dataset:{},scrollTop:0,clientHeight:100,open:false});this.classList={add(){},remove(){},toggle(){}};}
    get scrollHeight(){return this.id==='chatTurns'?(this.innerHTML.match(/data-turn-id=/g)||[]).length*120:0;}
    setAttribute(){} removeAttribute(){} focus(){} replaceChildren(){this.innerHTML='';}
    showModal(){this.open=true;} close(){this.open=false;this.closeHandler?.();}

    addEventListener(kind,fn){if(kind==='close')this.closeHandler=fn;else this[kind]=fn;} querySelector(){return null;} querySelectorAll(){return [];}
  }
  const $=id=>{if(!nodes.has(id))nodes.set(id,new Element(id));return nodes.get(id);};
  const channel=id=>({id,revision:1,descriptor:{name:id,description:''},policy:{use_in_chat:false,archived:false,keywords:[],mode:'manual'}});
  const state={channels:[channel('a'),channel('b')],settings:{completion_model:'fixture'},peers:[]};
  const threads={a1:{id:'a1',channel:'a',title:'A conversation',turns:[]},a2:{id:'a2',channel:'a',title:'Other A conversation',turns:[]},b1:{id:'b1',channel:'b',title:'B conversation',turns:[]}};
  const tabs=['chat','notes','memory','conflicts'].map(name=>{const tab=$('tab:'+name);tab.dataset.channelTab=name;return tab;});
  let count=0;
  function response(route,data){
    if(route==='channel'&&data.action==='view')return{channel:state.channels.find(c=>c.id===data.id),threads:Object.values(threads).filter(t=>t.channel===data.id),notes:[{id:data.id+'-note',state:'local',created:1,title:data.id+' note',text:data.id+'-only-note',payload:{}}],objects:[],activity:[]};
    if(route==='inference/status')return{default_backend:'ollama',model:'fixture'};
    if(route.startsWith('inference/models'))return{models:['fixture']};
    if(route==='inference/settings')return{};
    if(route==='chat'&&data.action==='new'){const t={id:'new'+(++count),channel:data.channel,title:'New conversation',turns:[]};threads[t.id]=t;return t;}
    if(route==='chat'&&data.action==='view')return data.before?{...threads[data.thread],turns:options.earlier||[],pagination:{has_more:false,next_before:null,total:4,limit:100}}:threads[data.thread];
    if(route==='chat'&&data.action==='plan')return {plan_id:'plan-'+data.request_id,thread:data.thread,model:data.model,backend:data.backend,status:'prepared',messages:[{role:'user',content:data.question+' <script>unsafe()</script>'}],outgoing_request:{method:'POST',path:'/v1/chat/completions',body:{messages:[{role:'user',content:data.question}],stream:true},body_utf8_bytes:123},context_manifest:{messages_utf8_bytes:55,history:{included_turn_ids:['included-turn'],omitted_turns:options.omissions||[]}}};
    if(route==='chat'&&data.action==='request')return options.record||{available:true,status:'error',model:'fixture',backend:'ollama',messages:[{role:'user',content:'Failed request <script>unsafe()</script>'}],context_manifest:{messages_utf8_bytes:34,history:{included_turn_ids:[],omitted_turns:[]}}};
    throw Error('Unexpected API call '+route+' '+JSON.stringify(data));
  }
  const desktop={getState:()=>state,esc:x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),toast:message=>toasts.push(message),refresh:async()=>{},api:async(route,data={})=>{
    requests.push({route,...data});const key=route+':'+(data.action||'')+':'+(data.thread||data.id||data.channel||'');
    const item=deferred.get(key);if(item){deferred.delete(key);const result=structuredClone(response(route,data));await new Promise(resolve=>item.release=resolve);if(item.error)throw Error(item.error);return result;}
    return structuredClone(response(route,data));
  },stream:async(route,request)=>{sent.push(request);if(options.streamError)throw Error(options.streamError);threads[request.thread].turns.push({id:request.request_id,state:'done',question:request.question,payload:{result:{response:'answer'}}});}};
  const document={getElementById:$,querySelector:$,querySelectorAll:selector=>selector==='[data-channel-tab]'?tabs:[],addEventListener:(kind,fn)=>events['document:'+kind]=fn};
  vm.runInNewContext(source,{TextEncoder,console,crypto:{randomUUID:()=> 'request-'+(++count)},window:{BraidDesktop:desktop,addEventListener:(kind,fn)=>events[kind]=fn},document,confirm:()=>true,requestAnimationFrame:()=>1,cancelAnimationFrame(){}});
  const open=async id=>{$('channelList').onclick({target:{closest:selector=>selector==='[data-channel]'?{dataset:{channel:id}}:null}});await tick();};
  const fill=text=>{$('chatInput').value=text;$('chatInput').input();};
  const send=async text=>{fill(text);$('chatModel').value='fixture';$('chatForm').onsubmit({preventDefault(){}});await tick();};
  const hold=key=>{const item={release:null};deferred.set(key,item);return item;};
  return{$,open,fill,send,hold,sent,toasts,events,tabs,threads,state,requests};
}
(async()=>{
  // A request with omitted history cannot start completion without deliberate review.
  let f=fixture({omissions:[{id:'old-turn',reason:'turn_limit',explanation:'Limit <script>unsafe()</script>'}]});
  await f.open('a');await f.send('Continue my mission');
  assert.equal(f.sent.length,0);assert.equal(f.$('contextReviewDialog').open,true);
  assert(f.$('contextReviewContents').innerHTML.includes('old-turn'));
  assert(f.$('contextReviewContents').innerHTML.includes('&lt;script&gt;'));
  assert(!f.$('contextReviewContents').innerHTML.includes('<script>'));
  assert(f.$('contextReviewContents').innerHTML.includes('/v1/chat/completions'));
  assert(f.$('contextReviewSummary').textContent.includes('Bytes are not tokens'));
  const planned=f.requests.find(r=>r.action==='plan');assert.equal(planned.stream,true);
  f.$('confirmContextRequest').onclick();await tick();
  assert.equal(f.sent.length,1);assert.equal(f.sent[0].plan_id,'plan-'+planned.request_id);
  assert.equal(f.sent[0].request_id,planned.request_id);assert.equal(f.sent[0].acknowledge_omissions,true);

  // Cancelling or escaping review preserves the unsent draft and never starts inference.
  f=fixture({omissions:[{id:'old',reason:'history_byte_budget',explanation:'History limit'}]});
  await f.open('a');await f.send('Keep this draft');f.$('cancelContextRequest').onclick();await tick();
  assert.equal(f.sent.length,0);assert.equal(f.$('chatInput').value,'Keep this draft');
  await f.send('Escape keeps this too');f.$('contextReviewDialog').close();await tick();
  assert.equal(f.sent.length,0);assert.equal(f.$('chatInput').value,'Escape keeps this too');

  // Optional context review works with no omissions. Later composer edits remain unsent.
  f=fixture();await f.open('a');f.fill('Review exactly this');f.$('chatModel').value='fixture';
  f.$('reviewChatContext').onclick();await tick();assert.equal(f.sent.length,0);assert(f.$('contextReviewDialog').open);
  f.fill('My next draft');f.$('confirmContextRequest').onclick();await tick();
  assert.equal(f.sent[0].question,'Review exactly this');assert.equal(f.sent[0].acknowledge_omissions,false);
  assert.equal(f.$('chatInput').value,'My next draft');

  // Failed planning leaves the original draft untouched, including edits made while waiting.
  f=fixture();await f.open('a');let planning=f.hold('chat:plan:a1');planning.error='Context changed; review again';
  await f.send('Original pending draft');f.fill('An updated draft');planning.release();await tick();
  assert.equal(f.sent.length,0);assert.equal(f.$('chatInput').value,'An updated draft');
  assert(f.toasts.includes('Context changed; review again'));

  // A stale reviewed request rejected before a durable turn exists restores its draft.
  f=fixture({streamError:'Context plan expired; review again'});await f.open('a');
  f.fill('Reviewed but never submitted');f.$('chatModel').value='fixture';f.$('reviewChatContext').onclick();await tick();
  f.$('confirmContextRequest').onclick();await tick();
  assert.equal(f.$('chatInput').value,'Reviewed but never submitted');assert.equal(f.threads.a1.turns.length,0);
  assert(f.toasts.includes('Context plan expired; review again'));

  // A full reset due to a byte limit reports that cause, without inventing changed permissions.
  f=fixture();f.threads.a1.turns=[{id:'budget-reset',created:1,state:'done',question:'Continue',payload:{history_reset:true,
    context_manifest:{history:{included_turn_ids:[],omitted_turns:[{id:'large-old',reason:'history_byte_budget',explanation:'Earlier turn exceeds the history byte budget.'}]}},result:{response:'Answer'}}}];
  await f.open('a');assert(f.$('chatTurns').innerHTML.includes('history byte budget'));
  assert(!f.$('chatTurns').innerHTML.includes('under the changed permissions'));
  f.threads.a1.turns[0].payload.context_manifest=undefined;await f.open('b');await f.open('a');
  assert(f.$('chatTurns').innerHTML.includes('under the changed permissions'));

  // Ordinary no-omission Send still completes without an extra confirmation dialog.
  f=fixture();await f.open('a');await f.send('Ordinary message');
  assert.equal(f.sent.length,1);assert.equal(f.$('contextReviewDialog').open,false);
  assert(f.$('chatTurns').innerHTML.includes('Inspect outgoing request'));

  // Durable failed-request inspection is escaped; legacy turns explain unavailable snapshots.
  const clickInspect=(fixture,id)=>fixture.$('chatTurns').onclick({target:{closest:selector=>selector==='[data-inspect-request]'?{dataset:{inspectRequest:id}}:null}});
  await clickInspect(f,'failed');await tick();assert.equal(f.$('contextReviewTitle').textContent,'Outgoing request record');
  assert(f.$('contextReviewContents').innerHTML.includes('&lt;script&gt;'));
  assert.equal(f.$('confirmContextRequest').hidden,true);f.$('contextReviewClose').onclick();
  f=fixture({record:{available:false,explanation:'No exact snapshot exists for this older request.'}});await f.open('a');
  await clickInspect(f,'legacy');await tick();assert(f.$('contextReviewSummary').textContent.includes('older request'));
  assert.equal(f.$('contextReviewContents').innerHTML,'');assert.equal(f.$('confirmContextRequest').hidden,true);

  // Keyset pages merge without duplicates or scrolling to the newest message.
  const turn=(id,created)=>({id,created,question:id,state:'done',payload:{result:{response:'answer'}}});
  f=fixture({earlier:[turn('one',1),turn('two',2),turn('three',3)]});
  f.threads.a1.turns=[turn('three',3),turn('four',4)];f.threads.a1.pagination={has_more:true,next_before:'cursor',total:4,limit:100};
  await f.open('a');f.$('chatTurns').scrollTop=20;f.$('loadEarlierChat').onclick();await tick();
  assert.equal((f.$('chatTurns').innerHTML.match(/data-turn-id=/g)||[]).length,4);
  assert.equal(f.$('chatTurns').scrollTop,260);assert.equal(f.$('loadEarlierChat').hidden,true);
  assert(f.requests.some(r=>r.action==='view'&&r.before==='cursor'&&r.limit===100));

  // A delayed earlier page or inspection cannot replace the newly selected Channel.
  f=fixture({earlier:[turn('private-a',1)]});f.threads.a1.turns=[turn('latest-a',3)];
  f.threads.a1.pagination={has_more:true,next_before:'cursor',total:2};await f.open('a');
  let pending=f.hold('chat:view:a1');f.$('loadEarlierChat').onclick();await tick();await f.open('b');pending.release();await tick();
  assert.equal(f.$('threadSelect').value,'b1');assert(!f.$('chatTurns').innerHTML.includes('private-a'));
  await f.open('a');pending=f.hold('chat:request:');clickInspect(f,'failed');await tick();
  await f.open('b');pending.release();await tick();assert.equal(f.$('contextReviewDialog').open,false);
  console.log('PASS context UI: exact preflight, explicit omission acknowledgement, safe inspection, cancelled-draft preservation, stable paged transcripts and stale-response isolation.');
})().catch(error=>{console.error(error);process.exitCode=1;});
