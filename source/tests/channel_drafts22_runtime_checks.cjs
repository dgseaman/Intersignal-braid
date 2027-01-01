/* Execute the shipped UI with delayed API responses to catch cross-Channel races. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../braid_client/static/channels.js'),'utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(){
  const nodes=new Map(),events={},deferred=new Map(),requests=[],sent=[],toasts=[];
  class Element{
    constructor(id){Object.assign(this,{id,value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,checked:false,readOnly:false,dataset:{},scrollHeight:0,scrollTop:0,clientHeight:0});this.classList={add(){},remove(){},toggle(){}};}
    setAttribute(){} removeAttribute(){} focus(){} replaceChildren(){this.innerHTML='';}
    addEventListener(kind,fn){this[kind]=fn;} querySelector(){return null;} querySelectorAll(){return [];}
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
    if(route==='chat'&&data.action==='view')return threads[data.thread];
    if(route==='chat'&&data.action==='plan')return {plan_id:'plan-'+data.request_id,thread:data.thread,model:data.model,backend:data.backend,status:'prepared',messages:[],context_manifest:{history:{included_turn_ids:[],omitted_turns:[]}}};
    throw Error('Unexpected API call '+route+' '+JSON.stringify(data));
  }
  const desktop={getState:()=>state,esc:x=>String(x??''),toast:message=>toasts.push(message),refresh:async()=>{},api:async(route,data={})=>{
    requests.push({route,...data});const key=route+':'+(data.action||'')+':'+(data.thread||data.id||data.channel||'');
    const item=deferred.get(key);if(item){deferred.delete(key);const result=structuredClone(response(route,data));await new Promise(resolve=>item.release=resolve);if(item.error)throw Error(item.error);return result;}
    return structuredClone(response(route,data));
  },stream:async(route,request)=>{sent.push(request);threads[request.thread].turns.push({id:request.request_id,state:'done',question:request.question,payload:{result:{response:'answer'}}});}};
  const document={getElementById:$,querySelector:$,querySelectorAll:selector=>selector==='[data-channel-tab]'?tabs:[],addEventListener:(kind,fn)=>events['document:'+kind]=fn};
  vm.runInNewContext(source,{TextEncoder,console,crypto:{randomUUID:()=> 'request-'+(++count)},window:{BraidDesktop:desktop,addEventListener:(kind,fn)=>events[kind]=fn},document,confirm:()=>true,requestAnimationFrame:()=>1,cancelAnimationFrame(){}});
  const open=async id=>{$('channelList').onclick({target:{closest:selector=>selector==='[data-channel]'?{dataset:{channel:id}}:null}});await tick();};
  const fill=text=>{$('chatInput').value=text;$('chatInput').input();};
  const send=async text=>{fill(text);$('chatModel').value='fixture';$('chatForm').onsubmit({preventDefault(){}});await tick();};
  const hold=key=>{const item={release:null};deferred.set(key,item);return item;};
  return{$,open,fill,send,hold,sent,toasts,events,tabs,threads,state};
}
(async()=>{
  // Slow initial conversation lookup must never replace the destination's thread.
  let f=fixture(),pending=f.hold('chat:view:a1');
  await f.open('a');f.fill('A unsent draft');await f.open('b');pending.release();await tick();
  assert.equal(f.$('threadSelect').value,'b1');await f.send('B message');assert.equal(f.sent[0].thread,'b1');
  await f.open('a');assert.equal(f.$('chatInput').value,'A unsent draft');

  // Creating a conversation in A may finish after the user has opened B.
  f=fixture();await f.open('a');pending=f.hold('chat:new:a');f.$('newThread').onclick();await tick();
  await f.open('b');pending.release();await tick();await f.send('B after slow new chat');assert.equal(f.sent[0].thread,'b1');

  // A delayed dropdown selection and a delayed Channel reload stay in their scope.
  f=fixture();await f.open('a');pending=f.hold('chat:view:a2');f.$('threadSelect').value='a2';f.$('threadSelect').onchange();await tick();
  await f.open('b');pending.release();await tick();await f.send('B after A selection');assert.equal(f.sent[0].thread,'b1');
  await f.open('a');pending=f.hold('channel:view:a');f.tabs.find(t=>t.dataset.channelTab==='notes').onclick();await tick();
  await f.open('b');pending.release();await tick();assert(f.$('channelNotes').innerHTML.includes('b-only-note'));assert(!f.$('channelNotes').innerHTML.includes('a-only-note'));

  // Responses for the same Channel also respect the most recent thread choice.
  f=fixture();await f.open('a');pending=f.hold('chat:view:a1');f.$('threadSelect').value='a1';f.$('threadSelect').onchange();await tick();
  f.$('threadSelect').value='a2';f.$('threadSelect').onchange();await tick();pending.release();await tick();await f.send('Use my last selected thread');assert.equal(f.sent[0].thread,'a2');

  // A pre-send failure keeps the original draft and never begins inference.
  f=fixture();await f.open('a');pending=f.hold('inference/settings::');pending.error='Settings unavailable';
  await f.send('Keep this unsent text');pending.release();await tick();assert.equal(f.sent.length,0);
  await f.open('b');await f.open('a');assert.equal(f.$('chatInput').value,'Keep this unsent text');assert(f.toasts.includes('Settings unavailable'));
  console.log('PASS shipped Channel UI: delayed initial/new/selected thread and view replies stay scoped; last choice wins; pre-send failures retain drafts.');
})().catch(error=>{console.error(error);process.exitCode=1;});
