/* Archangel channels: explicit local policy, exact evidence, no hidden forwarding. */
'use strict';
(() => {
  const $=id=>document.getElementById(id), D=()=>window.BraidDesktop;
  const E=x=>D().esc(x), uid=()=>crypto.randomUUID().replace(/-/g,''), size=x=>new TextEncoder().encode(x).length;
  let state=null,active='',view=null,thread=null,tab='chat',policyRevision=0,noteId='',sending=false,channelEpoch=0,createForChat=false;
  let noteRevision=1,noteReviewToken='',threadRequest=0,viewRequest=0,policyChannel='',policyEpoch=0;
  let inference=null,modelLists={},discoveryEpoch=0,streamText='',streamFrame=0,loadingEarlier=false,contextDecision=null,inspectionRequest=0;
  // Unsent text belongs to its Channel and lasts only in this open window.
  const chatDrafts=new Map();
  function rememberChatDraft(){
    if(!active)return;
    const text=$('chatInput').value;
    if(text)chatDrafts.set(active,text);else chatDrafts.delete(active);
  }
  const api=(action,data={})=>D().api('channel',{action,...data});
  const job=(action,data={})=>D().job('channel',{action,...data});
  const chat=(action,data={})=>D().api('chat',{...data,action});
  const notify=msg=>D().toast(msg);
  async function safe(fn){try{return await fn();}catch(e){notify(e.message||String(e));return null;}}
  async function work(button,text,fn){if(button.disabled)return;const old=button.textContent;button.disabled=true;button.textContent=text;button.setAttribute('aria-busy','true');try{return await fn();}catch(e){notify(e.message||String(e));return null;}finally{button.textContent=old;button.disabled=false;button.removeAttribute('aria-busy');}}
  const peer=id=>state?.peers.find(p=>p.id===id)?.name||id.slice(0,12);
  const current=()=>state?.channels?.find(c=>c.id===active)||view?.channel;
  const inChannel=(id,epoch)=>id===active&&epoch===channelEpoch;
  const when=t=>new Date(t*1000).toLocaleString();
  function modal(id){if(!$(id).open)$(id).showModal();}
  function save(name,data,mime='application/json'){const blob=new Blob([data],{type:mime}),u=URL.createObjectURL(blob),a=document.createElement('a');a.href=u;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(u),1500);}
  // Model output is always escaped. Only a small, safe Markdown vocabulary becomes HTML.
  function inlineMarkdown(text){
    const tokens=[];const hold=html=>'\u0000'+(tokens.push(html)-1)+'\u0000';
    let out=E(text).replace(/`([^`\n]+)`/g,(_,code)=>hold('<code>'+code+'</code>'));
    out=out.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s<]+)\)/g,(_,label,url)=>hold('<a href="'+url+'" target="_blank" rel="noopener noreferrer">'+label+'</a>'));
    out=out.replace(/\*\*([^*\n]+)\*\*/g,'<strong>$1</strong>').replace(/__([^_\n]+)__/g,'<strong>$1</strong>').replace(/\*([^*\n]+)\*/g,'<em>$1</em>').replace(/~~([^~\n]+)~~/g,'<del>$1</del>');
    return out.replace(/\u0000(\d+)\u0000/g,(_,n)=>tokens[Number(n)]||'');
  }
  function markdown(text){
    const lines=String(text||'').replace(/\r\n?/g,'\n').split('\n'),out=[];let paragraph=[],list='',quote=[];
    const flushParagraph=()=>{if(paragraph.length){out.push('<p>'+paragraph.map(inlineMarkdown).join('<br>')+'</p>');paragraph=[];}};
    const flushList=()=>{if(list){out.push('</'+list+'>');list='';}};
    const flushQuote=()=>{if(quote.length){out.push('<blockquote>'+quote.map(inlineMarkdown).join('<br>')+'</blockquote>');quote=[];}};
    const flush=()=>{flushParagraph();flushList();flushQuote();};
    const cells=line=>line.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(c=>c.trim());
    for(let i=0;i<lines.length;i++){
      const line=lines[i],fence=line.match(/^\s*(`{3,}|~{3,})([^\s`]*)\s*$/);
      if(fence){flush();const code=[],marker=fence[1][0],length=fence[1].length;while(++i<lines.length){if(new RegExp('^\\s*'+marker+'{'+length+',}\\s*$').test(lines[i]))break;code.push(lines[i]);}out.push('<div class="chat-code"><div class="chat-code-head"><span>'+E(fence[2]||'code')+'</span><button class="text-button" data-copy-code type="button">Copy code</button></div><pre><code>'+E(code.join('\n'))+'</code></pre></div>');continue;}
      if(!line.trim()){flush();continue;}
      const heading=line.match(/^(#{1,6})\s+(.+?)(?:\s+#+)?$/);
      if(heading){flush();const n=Math.min(heading[1].length+1,6);out.push('<h'+n+'>'+inlineMarkdown(heading[2])+'</h'+n+'>');continue;}
      if(/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)){flush();out.push('<hr>');continue;}
      if(line.includes('|')&&i+1<lines.length&&/^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[i+1])){flush();const heads=cells(line);i++;let rows='';while(i+1<lines.length&&lines[i+1].includes('|')&&lines[i+1].trim()){rows+='<tr>'+cells(lines[++i]).map(c=>'<td>'+inlineMarkdown(c)+'</td>').join('')+'</tr>';}out.push('<div class="chat-table"><table><thead><tr>'+heads.map(c=>'<th>'+inlineMarkdown(c)+'</th>').join('')+'</tr></thead><tbody>'+rows+'</tbody></table></div>');continue;}
      const item=line.match(/^\s*(?:([-+*])|(\d+)\.)\s+(.+)$/);
      if(item){flushParagraph();flushQuote();const kind=item[2]?'ol':'ul';if(list!==kind){flushList();list=kind;out.push('<'+kind+(item[2]?' start="'+Number(item[2])+'"':'')+'>');}out.push('<li>'+inlineMarkdown(item[3])+'</li>');continue;}
      if(/^>\s?/.test(line)){flushParagraph();flushList();quote.push(line.replace(/^>\s?/,''));continue;}
      flushList();flushQuote();paragraph.push(line);
    }
    flush();return out.join('');
  }
  function backendLabel(id){return id==='openai'?'OpenAI-compatible':'Ollama';}
  window.observeSnapshot=()=>({channel:active,thread:thread?.channel===active?thread:null,backend:activeBackend(),model:$('chatModel').value.trim()});
  function activeBackend(){return $('chatBackend').value||'ollama';}
  async function loadInference(updateChat=true){
    inference=await D().api('inference/status');
    const backend=inference.default_backend||'ollama';if(updateChat){$('chatBackend').value=backend;
    $('chatModel').value=inference.model||inference[backend]?.model||state?.settings.completion_model||'';}
    return inference;
  }
  async function discoverModels(backend=activeBackend(),target='chat'){
    const epoch=++discoveryEpoch,status=target==='chat'?$('chatConnection'):$('inferenceStatus');status.textContent='Connecting to '+backendLabel(backend)+'…';
    const r=await D().api('inference/models?backend='+encodeURIComponent(backend));
    if(epoch!==discoveryEpoch)return;
    const models=(r.models||[]).filter(m=>typeof m==='string'||m.local_eligible!==false).map(m=>typeof m==='string'?m:m.name||m.id).filter(Boolean).map(m=>m.replace(/^(ollama|openai)::/,''));modelLists[backend]=models;
    const id=target==='chat'?'chatModelOptions':'inferenceModelOptions';$(id).innerHTML=models.map(m=>'<option value="'+E(m)+'"></option>').join('');
    const input=target==='chat'?$('chatModel'):$('inferenceModel');if(!input.value&&models.length)input.value=models[0];
    status.textContent=r.error||(!models.length?'No models returned by '+backendLabel(backend)+'. Check the server address, then refresh.':models.length+' '+backendLabel(backend)+' model'+(models.length===1?'':'s')+' available. Chat stays on your chosen inference server.');
    return r;
  }
  function inferenceFields(){const backend=$('inferenceBackend').value;$('ollamaInference').hidden=backend!=='ollama';$('openaiInference').hidden=backend!=='openai';$('inferenceModel').value=inference?.[backend]?.model||'';$('inferenceModelOptions').innerHTML=(modelLists[backend]||[]).map(m=>'<option value="'+E(m)+'"></option>').join('');}
  async function openInference(){
    const backend=activeBackend(),model=$('chatModel').value;await loadInference(false);$('inferenceBackend').value=backend;$('ollamaBaseUrl').value=inference.ollama?.base_url||'http://127.0.0.1:11434';$('openaiBaseUrl').value=inference.openai?.base_url||'http://127.0.0.1:8000/v1';$('openaiApiKey').value='';$('clearInferenceKey').checked=false;$('clearKeyLabel').hidden=!inference.openai?.api_key_set;$('inferenceKeyStatus').textContent=inference.openai?.api_key_set?'An API key is saved. Leave the field empty to keep it, or choose Remove above.':'No API key is required unless your server asks for one.';inferenceFields();$('inferenceModel').value=model||inference?.[backend]?.model||'';$('inferenceStatus').textContent='';modal('inferenceDialog');
  }
  async function saveInference(){
    const backend=$('inferenceBackend').value,data={default_backend:backend,ollama_base_url:$('ollamaBaseUrl').value.trim(),openai_base_url:$('openaiBaseUrl').value.trim(),model:$('inferenceModel').value.trim()};
    if($('clearInferenceKey').checked)data.openai_api_key='';else if($('openaiApiKey').value)data.openai_api_key=$('openaiApiKey').value;
    await D().api('inference/settings',data);await loadInference();$('openaiApiKey').value='';await D().refresh();
  }
  $('inferenceSettings').onclick=()=>safe(openInference);$('settingsInference').onclick=()=>safe(openInference);$('inferenceBackend').onchange=inferenceFields;
  $('saveInference').onclick=()=>work($('saveInference'),'Saving…',async()=>{await saveInference();$('inferenceDialog').close();notify('Chat server and preferred model saved.');safe(()=>discoverModels());});
  $('testInference').onclick=()=>work($('testInference'),'Connecting…',async()=>{await saveInference();await discoverModels($('inferenceBackend').value,'settings');});
  $('chatBackend').onchange=()=>safe(async()=>{const backend=activeBackend();$('chatModel').value=inference?.[backend]?.model||'';await discoverModels(backend);});
  function sidebar(){
    const channels=state?.channels||[];
    $('channelList').innerHTML=channels.length?channels.map(c=>`<button class="channel-item ${c.id===active&&!$('channelMain').hidden?'active':''}" data-channel="${E(c.id)}" title="#${E(c.descriptor.name)}${c.policy.archived?' (archived)':''}"><span class="hash-sign">#</span><strong>${E(c.descriptor.name)}</strong><small>${c.policy.archived?'archived':c.draft_count?c.draft_count+' draft'+(c.draft_count===1?'':'s'):c.object_count}</small></button>`).join(''):'<div class="channel-onboarding"><strong>Your AI has a home.</strong><span>Create a Channel to chat with local models. Connect rigs whenever you are ready.</span><button class="text-button" data-start-channel>Start a chat →</button></div>';
    const c=current();if(c&&!$('channelMain').hidden){
      window.BraidMemory?.policy(c.id,c.policy);
      document.querySelectorAll('[data-folder]').forEach(b=>b.classList.remove('active'));
      $('channelTitle').textContent='#'+c.descriptor.name;
      $('channelSubtitle').textContent=c.policy.archived?'Archived locally. History preserved.':c.policy.paused?'Outgoing sharing paused. Received history is retained.':c.descriptor.description||'AI conversations and shared notes. One Channel.';
      $('autoChatLabel').hidden=c.policy.mode!=='automatic_marked';
      if(c.policy.mode!=='automatic_marked')$('autoChat').checked=false;
      $('useShared').disabled=!c.policy.use_in_chat||c.policy.archived;
      $('chatInput').readOnly=c.policy.archived;
      $('sendChat').disabled=sending||c.policy.archived;
      $('reviewChatContext').disabled=sending||c.policy.archived;
      $('newThread').disabled=sending||c.policy.archived;
      $('chatScope').textContent=c.policy.archived?'Archived Channel · restore it in Channel settings to continue. Unsent text stays in this window.':!c.policy.use_in_chat?'AI chat · Channel context is off. Channel settings controls access to notes and selected capsules.':'AI chat · permitted notes and selected memory capsules are inspectable context. Chat answers are never sent to rigs.';
      $('writeChannelNote').disabled=c.policy.archived;
    }
  }
  window.addEventListener('braid:state',e=>{state=e.detail;sidebar();});
  window.addEventListener('braid:mail',()=>{$('channelMain').hidden=true;$('mailMain').hidden=false;sidebar();});
  $('channelList').onclick=e=>{const b=e.target.closest('[data-channel]');if(b)safe(()=>openChannel(b.dataset.channel));else if(e.target.closest('[data-start-channel]'))startChat();};
  function startChat(){safe(async()=>{const available=(state?.channels||[]).filter(c=>!c.policy.archived);if(available.length)await openChannel(active&&available.some(c=>c.id===active)?active:available[0].id);else openCreate(true);});}
  $('startLocalChat').onclick=startChat;window.addEventListener('braid:start-chat',startChat);
  window.addEventListener('braid:open-proposal-draft',e=>safe(async()=>{if(sending){notify('Wait for this conversation response before opening the draft.');return;}const target=e.detail.channel;await openChannel(target);if(active===target)await openNote(e.detail.note);}));
  document.querySelectorAll('[data-channel-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
  async function openChannel(id){
    if(sending){if(id!==active)notify('Wait for this conversation response before changing channels.');else{$('channelMain').hidden=false;$('mailMain').hidden=true;setTab('chat');sidebar();}return;}
    if(id===active&&view?.channel.id===id){$('channelMain').hidden=false;$('mailMain').hidden=true;setTab('chat');sidebar();$('chatInput').focus();return;}
    rememberChatDraft();
    active=id;window.BraidMemory?.reset(id);const epoch=++channelEpoch,request=++threadRequest,requestedView=++viewRequest;thread=null;view=null;
    $('autoChat').checked=false;$('suggestNotes').checked=false;$('useShared').checked=true;
    $('channelMain').hidden=false;$('mailMain').hidden=true;
    document.querySelectorAll('[data-folder]').forEach(b=>b.classList.remove('active'));
    $('chatInput').value=chatDrafts.get(id)||'';$('chatModel').value=state.settings.completion_model||'';sidebar();
    $('threadSelect').innerHTML='<option value="">Loading conversations…</option>';renderChat();$('channelNotes').replaceChildren();
    const result=await api('view',{id});if(!inChannel(id,epoch)||requestedView!==viewRequest)return;view=result;
    updateThreads();const loaded=result.threads.length?await chat('view',{thread:result.threads[0].id}):null;
    if(!inChannel(id,epoch)||request!==threadRequest)return;thread=loaded;setTab('chat');renderChat();renderNotes();
    safe(async()=>{await loadInference();if(epoch===channelEpoch)await discoverModels();});$('chatInput').focus();
  }
  function updateThreads(){ $('threadSelect').innerHTML='<option value="">New conversation</option>'+view.threads.map(t=>`<option value="${E(t.id)}">${E(t.title)}</option>`).join(''); if(thread)$('threadSelect').value=thread.id; }
  async function reloadView(){
    if(!active)return false;
    const target=active,epoch=channelEpoch,request=++viewRequest,result=await api('view',{id:target});
    if(!inChannel(target,epoch)||request!==viewRequest)return false;
    view=result;updateThreads();renderNotes();await D().refresh();return inChannel(target,epoch);
  }
  function setTab(name){tab=name;['chat','notes','memory','conflicts'].forEach(n=>{$('channel'+n[0].toUpperCase()+n.slice(1)).hidden=name!==n;document.querySelector(`[data-channel-tab="${n}"]`).classList.toggle('active',name===n);});}
  document.querySelectorAll('[data-channel-tab]').forEach(b=>b.onclick=()=>safe(async()=>{setTab(b.dataset.channelTab);if(b.dataset.channelTab==='notes')await reloadView();if(b.dataset.channelTab==='memory')await window.BraidMemory?.open(active);}));
  function memoryEvidence(result){
    const capsules=result.supplied_memory_capsules||[],count=result.memory_capsule_count||0;
    if(!count)return '';
    const fields={mission:'Mission',decisions:'Decisions',constraints:'Constraints',next_steps:'Next steps'};
    return `<details class="shared-notes memory-receipt"><summary><strong>${E(count)} memory capsule${count===1?'':'s'} supplied</strong></summary><div class="evidence-body"><p>These exact capsule fields were supplied as selected mission context. This records context, not internal model attention.</p>${capsules.map(c=>`<article class="memory-capsule-evidence"><strong>${E(c.title)} · revision ${E(c.revision)}</strong><dl class="memory-body">${Object.entries(fields).filter(([key])=>c[key]).map(([key,label])=>`<dt>${label}</dt><dd>${E(c[key])}</dd>`).join('')}</dl><p class="memory-meta">Capsule ${E(c.id)} · content ${E(c.sha256)}</p><details><summary>Recorded source</summary><pre>${E(JSON.stringify(c.provenance||{},null,2))}</pre></details></article>`).join('')}<p class="memory-meta">Context digest: ${E(result.memory_context_sha256)}</p></div></details>`;
  }
  function evidence(result){
    const notes=result.supplied_notes||[], count=result.shared_note_count||0;
    const rigs=[...new Set(notes.flatMap(n=>(n.sources||[]).map(s=>s.rig)).filter(Boolean))];
    const channels=[...new Set(notes.flatMap(n=>(n.sources||[]).map(s=>s.channel)).filter(Boolean))];
    const conflicts=result.unresolved_conflict_count||0;
    const generation=result.generation_source==='receiver_local_deterministic_grounding_guard'?'source-preserving grounding guard fallback':count?backendLabel(result.completion_backend)+' model draft passed the bounded guard':result.memory_capsule_count?backendLabel(result.completion_backend)+' response with selected mission memory':backendLabel(result.completion_backend)+' response; no shared evidence supplied';
    return `<details class="shared-notes"><summary><strong>${count?'Using '+count+' shared note'+(count===1?'':'s'):'No shared notes used'}</strong>${channels.length?'<span>· '+E(channels.map(c=>'#'+c).join(', '))+'</span>':''}${rigs.length?'<span>· '+E(rigs.join(', '))+'</span>':''}${conflicts?'<span class="pill amber">'+conflicts+' unresolved conflict'+(conflicts===1?'':'s')+'</span>':''}</summary><div class="evidence-body"><p>${E(result.count_meaning)}</p>${notes.map((n,i)=>`<article class="evidence-note"><strong>Note ${i+1}${n.reconciliation_supplemental?' · conflict context':''}</strong><blockquote>${E(n.text)}</blockquote>${(n.sources||[]).map(s=>`<div class="evidence-source">${E(s.rig)} · #${E(s.channel)} · ${E(when(s.received_at))}<br>Object <code>${E(s.object_digest)}</code></div>`).join('')}</article>`).join('')}<p class="microcopy">Completion: ${E(result.completion_model)} · ${E(generation)}. ${E(result.history_message_count||0)} prior conversation messages supplied. No measure of internal model attention.</p><details><summary>Exact answer record</summary><pre>${E(JSON.stringify(result,null,2))}</pre></details></div></details>`;
  }
  function omittedTurns(record){return record?.context_manifest?.history?.omitted_turns||[];}
  function omissionNotice(manifest){
    const omitted=manifest?.history?.omitted_turns||[];
    return omitted.length?`<details class="chat-notice context-omissions"><summary>${E(omitted.length)} earlier turn${omitted.length===1?' was':'s were'} excluded from this request</summary><p>Original records remain saved. They were not supplied to the model in this request.</p><ul>${omitted.map(t=>`<li><code>${E(t.id)}</code>: ${E(t.explanation||t.reason)}</li>`).join('')}</ul></details>`:'';
  }
  function showContextRecord(record,review=false){
    const manifest=record.context_manifest||{},history=manifest.history||{},messages=record.messages||[];
    $('contextReviewTitle').textContent=review?'Review this request':'Outgoing request record';
    $('contextReviewSummary').textContent=record.available===false?(record.explanation||'This older request has no exact outgoing snapshot.'):
      `${backendLabel(record.backend)} · ${record.model||'selected model'} · ${messages.length} messages · ${Number(manifest.messages_utf8_bytes||0).toLocaleString()} UTF-8 bytes. Bytes are not tokens.`;
    $('contextReviewWarning').textContent=review?(omittedTurns(record).length?'Earlier turns are excluded. Review the reasons and exact messages before continuing. Nothing has been sent for completion.':'This is the exact prepared message sequence. Nothing has been sent for completion.'):
      'This records the exact request Braid prepared and its status. A prepared or failed record alone does not prove submission. It does not prove what the inference server retained or what the model used.';
    $('contextReviewContents').innerHTML=record.available===false?'':omissionNotice(manifest)+
      `<p class="microcopy">${E((history.included_turn_ids||[]).length)} earlier turns included · status: ${E(record.status||'prepared')}.</p>`+
      (record.outgoing_request?`<details open><summary>Exact outgoing endpoint request</summary><p class="microcopy">${E(record.outgoing_request.method||'POST')} ${E(record.outgoing_request.url||record.outgoing_request.path||'')} · ${E(record.outgoing_request.body_utf8_bytes||0)} body UTF-8 bytes. Credentials and headers are not displayed.</p><pre>${E(record.outgoing_request.body_json??JSON.stringify(record.outgoing_request.body,null,2))}</pre></details>`:'')+
      messages.map((m,i)=>`<section class="context-message"><h3>${E(i+1)} · ${E(m.role)}</h3><pre>${E(m.content)}</pre></section>`).join('')+
      `<details><summary>Request manifest</summary><pre>${E(JSON.stringify(manifest,null,2))}</pre></details>`;
    $('confirmContextRequest').hidden=!review;$('cancelContextRequest').textContent=review?'Keep editing':'Close';
    modal('contextReviewDialog');
    return review?new Promise(resolve=>{contextDecision=resolve;}):Promise.resolve(false);
  }
  function finishContextReview(accepted){const resolve=contextDecision;contextDecision=null;$('contextReviewDialog').close();if(resolve)resolve(accepted);}
  $('confirmContextRequest').onclick=()=>finishContextReview(true);
  $('cancelContextRequest').onclick=()=>finishContextReview(false);
  $('contextReviewClose').onclick=()=>finishContextReview(false);
  $('contextReviewDialog').addEventListener('close',()=>{const resolve=contextDecision;contextDecision=null;if(resolve)resolve(false);});
  function renderChat(scroll=true){
    $('publishConversation').disabled=!thread?.turns?.some(t=>t.state==='done');
    $('threadSelect').value=thread?.id||'';
    $('loadEarlierChat').hidden=!thread?.pagination?.has_more;
    $('loadEarlierChat').disabled=loadingEarlier||sending;
    $('chatHistoryStatus').textContent=thread?.pagination?`${thread.turns.length.toLocaleString()} of ${Number(thread.pagination.total||thread.turns.length).toLocaleString()} saved turns shown`:'';
    $('chatTurns').innerHTML=thread?.turns.length?thread.turns.map(t=>{
      const r=t.payload?.result,s=t.payload?.suggestion,manifest=t.payload?.context_manifest||r?.context_manifest;
      return `<article class="chat-turn ${t.state==='running'?'streaming':''}" data-turn-id="${E(t.id)}"><div class="chat-role">YOU · ${E(when(t.created))}</div><div class="chat-question">${E(t.question)}</div><div class="chat-role">AI · ${E(backendLabel(r?.completion_backend||t.payload?.backend||'ollama'))} · ${E(r?.completion_model||t.payload?.model||'LOCAL MODEL')}</div>${r?`<div class="chat-answer">${markdown(r.response)}</div><button class="text-button copy-answer" data-copy-answer="${E(t.id)}">Copy answer</button>${memoryEvidence(r)}${evidence(r)}`:`<div class="chat-answer"></div><p class="chat-notice stream-notice">${E(t.state==='running'?'Connecting to your model…':t.payload?.error||'Interrupted. Nothing is automatically replayed.')}</p>`}${omissionNotice(manifest)}<button class="text-button inspect-request" data-inspect-request="${E(t.id)}" type="button">Inspect outgoing request</button>${t.payload?.history_reset&&!manifest?'<p class="chat-notice">A new context window was started. Earlier turns remain visible but were not supplied under the changed permissions.</p>':''}${s?`<div class="chat-notice">${s.automatic_attempted?'Marked note: '+E(s.state):'A topic note is ready for your review.'} ${E(s.error||'')} <button class="text-button" data-open-note="${E(s.note_id)}">Inspect note &amp; receipt</button></div>`:''}</article>`;
    }).join(''):'<div class="chat-empty"><span class="eyebrow">CHAT WITH YOUR LOCAL AI</span><h2>Your AI. Your Channel.</h2><p>Choose Ollama or an OpenAI-compatible server above, select a model, and send your first message. No connected rig is needed.<br><br>Notes &amp; rigs lets you review shared context and communicate with approved machines when you are ready.</p></div>';
    if(scroll)scrollLatest();
  }
  function nearBottom(){const box=$('chatTurns');return box.scrollHeight-box.scrollTop-box.clientHeight<90;}
  function scrollLatest(){const box=$('chatTurns');box.scrollTop=box.scrollHeight;$('chatLatest').hidden=true;}
  $('loadEarlierChat').onclick=()=>safe(async()=>{
    if(sending||loadingEarlier||!thread?.pagination?.has_more)return;
    const target=active,epoch=channelEpoch,selected=thread.id,request=threadRequest,cursor=thread.pagination.next_before;
    loadingEarlier=true;$('loadEarlierChat').disabled=true;
    try{
      const earlier=await chat('view',{thread:selected,before:cursor,limit:100});
      if(!inChannel(target,epoch)||request!==threadRequest||thread?.id!==selected)return;
      const box=$('chatTurns'),height=box.scrollHeight,position=box.scrollTop;
      const turns=[...new Map([...earlier.turns,...thread.turns].map(t=>[t.id,t])).values()].sort((a,b)=>a.created-b.created||a.id.localeCompare(b.id));
      thread={...thread,turns,pagination:earlier.pagination};renderChat(false);
      box.scrollTop=position+box.scrollHeight-height;$('chatLatest').hidden=nearBottom();
    }finally{loadingEarlier=false;$('loadEarlierChat').disabled=sending;}
  });
  $('chatLatest').onclick=scrollLatest;$('chatTurns').onscroll=()=>{$('chatLatest').hidden=nearBottom();};
  function paintStream(){
    streamFrame=0;const turn=$('chatTurns').querySelector('.streaming'),answer=turn?.querySelector('.chat-answer');if(!answer)return;
    const pinned=nearBottom();answer.innerHTML=markdown(streamText);let tail=answer.lastElementChild;
    while(tail?.lastElementChild&&!tail.lastElementChild.matches('button'))tail=tail.lastElementChild;
    const marker=document.createElement('span');marker.className='stream-cursor';marker.setAttribute('aria-hidden','true');(tail||answer).appendChild(marker);
    const notice=turn.querySelector('.stream-notice');if(streamText&&notice)notice.textContent='Receiving response…';
    if(pinned)scrollLatest();else $('chatLatest').hidden=false;
  }
  async function publishWithFolio(kind,id,channel=''){
    const result=await D().api('folio/draft',{kind,id,channel});
    location.assign(result.url);
  }
  $('publishConversation').onclick=()=>safe(()=>publishWithFolio('conversation',thread.id));
  $('newThread').onclick=()=>safe(async()=>{
    if(sending||current()?.policy.archived)return;
    const target=active,epoch=channelEpoch,request=++threadRequest,loaded=await chat('new',{channel:target});
    if(!inChannel(target,epoch)||request!==threadRequest)return;
    thread=loaded;if(!await reloadView()||request!==threadRequest)return;renderChat();$('chatInput').focus();
  });
  $('threadSelect').onchange=()=>safe(async()=>{
    if(sending)return;
    const target=active,epoch=channelEpoch,request=++threadRequest,selected=$('threadSelect').value;
    const loaded=selected?await chat('view',{thread:selected}):null;
    if(!inChannel(target,epoch)||request!==threadRequest)return;
    thread=loaded;renderChat();
  });
  async function submitChat(review=false){return safe(async()=>{
    if(sending)return;
    if(current()?.policy.archived)throw new Error('Restore this Channel before sending a message. Your draft is kept in this window.');
    const question=$('chatInput').value.trim();if(!question)return;
    if(size(question)>6000)throw new Error('Keep this message within 6,000 UTF-8 bytes.');
    const model=$('chatModel').value.trim(),backend=activeBackend();if(!model)throw new Error('Choose a model above, or use Find models to connect to your server.');
    const target=active,epoch=channelEpoch,conversationRequest=++threadRequest;
    const controls=['sendChat','reviewChatContext','loadEarlierChat','newThread','threadSelect','chatBackend','chatModel','chatModels','inferenceSettings'];
    sending=true;controls.forEach(id=>$(id).disabled=true);$('sendChat').textContent='Planning…';$('chatStreamStatus').textContent='Planning the exact request. No completion started.';
    try{
      await D().api('inference/settings',{default_backend:backend,model});
      if(!inChannel(target,epoch))return;
      if(!thread){const loaded=await chat('new',{channel:target});if(!inChannel(target,epoch)||conversationRequest!==threadRequest)return;thread=loaded;}
      if(thread.channel!==target)throw new Error('This conversation belongs to another Channel. Reopen the intended Channel before sending; your draft is kept.');
      const submittedThread=thread.id,request={action:'turn',thread:submittedThread,request_id:uid(),question,model,backend,stream:true,use_shared:!$('useShared').disabled&&$('useShared').checked,allow_suggestions:$('suggestNotes').checked,allow_automatic:$('autoChat').checked};
      const plan=await chat('plan',request);
      if(!plan?.plan_id)throw new Error('The context plan could not be prepared. Your draft is kept.');
      if(!inChannel(target,epoch)||conversationRequest!==threadRequest||thread?.id!==submittedThread)return;
      if(review||omittedTurns(plan).length){
        $('chatStreamStatus').textContent='Request prepared. Waiting for your review.';
        if(!await showContextRecord(plan,true)){$('chatStreamStatus').textContent='Request kept unsent. Your draft is preserved.';return;}
      }
      request.plan_id=plan.plan_id;
      request.acknowledge_omissions=omittedTurns(plan).length>0;
      if($('chatInput').value.trim()===question)$('chatInput').value='';rememberChatDraft();
      $('sendChat').textContent='Generating…';
      thread.turns.push({id:request.request_id,question,state:'running',created:Date.now()/1000,payload:{model,backend,plan_id:plan.plan_id,context_manifest:plan.context_manifest}});renderChat();
      streamText='';
      try{
        await D().stream('chat/stream',request,(event,data)=>{
          if(event==='token'){streamText+=data.text||'';if(!streamFrame)streamFrame=requestAnimationFrame(paintStream);}
          if(event==='status'){const notice=$('chatTurns').querySelector('.streaming .stream-notice');if(notice)notice.textContent=data.message||'Preparing response…';$('chatStreamStatus').textContent=data.message||'Preparing response…';}
        });$('chatStreamStatus').textContent='Response complete.';
      }catch(error){$('chatStreamStatus').textContent='Response interrupted. '+error.message;throw error;}
      finally{if(streamFrame)cancelAnimationFrame(streamFrame);streamFrame=0;const loaded=await chat('view',{thread:submittedThread});if(inChannel(target,epoch)&&conversationRequest===threadRequest){thread=loaded;if(!thread.turns.some(t=>t.id===request.request_id)&&!$('chatInput').value)$('chatInput').value=question;rememberChatDraft();const pinned=nearBottom(),position=$('chatTurns').scrollTop;if(await reloadView()){renderChat();if(!pinned){$('chatTurns').scrollTop=position;$('chatLatest').hidden=false;}}}}
    }finally{sending=false;controls.forEach(id=>$(id).disabled=false);sidebar();$('sendChat').textContent='Send';$('chatInput').focus();}
  });}
  $('chatForm').onsubmit=e=>{e.preventDefault();submitChat();};
  $('reviewChatContext').onclick=()=>submitChat(true);
  $('chatInput').onkeydown=e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();$('chatForm').requestSubmit();}};
  $('chatInput').addEventListener('input',rememberChatDraft);
  $('chatModels').onclick=()=>work($('chatModels'),'Finding…',()=>discoverModels());
  $('chatTurns').onclick=e=>safe(async()=>{
    const inspection=e.target.closest('[data-inspect-request]');
    if(inspection){
      const target=active,epoch=channelEpoch,selected=thread?.id,request=++inspectionRequest;
      const record=await chat('request',{request_id:inspection.dataset.inspectRequest});
      if(inChannel(target,epoch)&&selected===thread?.id&&request===inspectionRequest)showContextRecord(record);
      return;
    }
    const code=e.target.closest('[data-copy-code]');if(code){await navigator.clipboard.writeText(code.closest('.chat-code').querySelector('code').textContent);notify('Code copied.');return;}const answer=e.target.closest('[data-copy-answer]');if(answer){const value=thread?.turns.find(t=>t.id===answer.dataset.copyAnswer)?.payload?.result?.response;if(value){await navigator.clipboard.writeText(value);notify('Answer copied as Markdown.');}}});
  ['useShared','suggestNotes','autoChat'].forEach(id=>$(id).onchange=()=>{if(id==='autoChat'&&$(id).checked&&!confirm('Allow this chat to automatically send newly typed /note messages to this channel\'s configured destinations? Ordinary chat, model answers, and received notes will not be sent.'))$(id).checked=false;if(id==='useShared')notify('The next answer will use a fresh context window when permissions differ. Earlier turns remain visible.');});
  function renderNotes(){
    if(!view)return;
    const local=view.notes.map(n=>`<article class="channel-note-card"><span class="channel-note-state">${E(n.state.toUpperCase())} · ${E(when(n.created))}</span><h3>${E(n.title)}</h3><p>${E(n.text)}</p><div class="actions"><button class="btn small" data-folio-note="${E(n.id)}">Publish with Folio</button><button class="btn small" data-open-note="${E(n.id)}">${n.state==='draft'?'Review note':'Inspect outcome'}</button>${!['draft','discarded'].includes(n.state)?`<button class="btn small" data-export-note="${E(n.id)}">Export signed note</button><button class="btn small" data-export-reel="${E(n.id)}">Save QR reel</button>`:''}${n.state==='draft'?`<button class="text-button" data-discard-note="${E(n.id)}">Discard draft</button>`:''}</div></article>`).join('');
    const incoming=view.objects.filter(o=>!o.local).map(o=>`<article class="channel-note-card"><span class="channel-note-state">${o.indexed?'ACCEPTED · INDEX CONFIRMED':'ACCEPTED · INDEX NOT CONFIRMED'} · ${E(peer(o.publisher))}</span>${D().handoffProgress(o.handoff_status)}<p>${E(o.text||o.index_error||'Exact text is available in the original inbox handoff.')}</p><details><summary>Source record</summary><pre>${E(JSON.stringify(o,null,2))}</pre></details></article>`).join('');
    $('channelNotes').innerHTML=`<h3>Your notes &amp; drafts</h3>${local||'<p class="microcopy">No notes written on this rig yet.</p>'}<h3>Received channel notes</h3>${incoming||'<p class="microcopy">No received channel notes yet. Import the same channel card and approve publishers on this rig.</p>'}<h3>Activity</h3>${view.activity.slice(0,30).map(a=>`<details class="channel-activity"><summary>${E(a.kind.replaceAll('_',' '))} · ${E(when(a.created))}</summary><pre>${E(JSON.stringify(a.detail,null,2))}</pre></details>`).join('')}`;
  }
  async function openNote(id=''){
    const target=active,epoch=channelEpoch;
    noteId=id;
    let n=id?view?.notes.find(n=>n.id===id):null;
    if(id&&!n){if(!await reloadView()||!inChannel(target,epoch))return;n=view.notes.find(n=>n.id===id);}
    if(id&&!n)throw new Error('Note not found on this rig.');
    noteRevision=n?.draft_revision||1;noteReviewToken=n?.review_token||'';
    const editable=!id||(n.state==='draft'&&!noteReviewToken);
    const policyChanged=!!noteReviewToken&&n.review_channel_revision!==current().revision;
    $('noteChannelLabel').textContent='#'+current().descriptor.name+' · WRITE / REVIEW / SHARE';
    const destinations=noteReviewToken?n.review_destinations:current().policy.send_to;
    const dest=(destinations||[]).map(peer);
    $('noteDestinations').textContent=dest.length?(noteReviewToken?'Reviewed destinations: ':'Destinations: ')+dest.join(', ')+'. Their receipt is separate from local indexing.':'No outgoing destinations selected. This note will be recorded locally only.';
    if(policyChanged)$('noteDestinations').textContent+=' Channel permissions changed; review the updated destinations before sharing.';
    $('channelNoteTitle').value=n?.title||'Channel note';$('channelNoteText').value=n?.text||'';
    $('channelNoteText').readOnly=!editable;$('channelNoteTitle').readOnly=!editable;
    $('channelNoteResult').hidden=!id;
    if(id){const outcomes=(n.payload.outcomes||[]).map(o=>{const status=(view.notes.find(x=>x.id===id)?.handoff_outcomes||[]).find(x=>x.peer===o.peer)?.status;return `<div class="handoff-outcome"><strong>To ${E(peer(o.peer))}</strong>${D().handoffProgress(status)}<p>${E(status?.message||o.stage)} ${E(status?.guidance||'')}</p>${o.error?`<p>${E(o.error)}</p>`:''}</div>`;}).join('');$('channelNoteResult').innerHTML=(outcomes||'<p>'+E(n.state==='draft'?(noteReviewToken?'Exact text is fixed for this review. Confirm the destinations above before sharing.':'Saved privately. Edit this draft, then review the text and destinations.'):n.state==='local'?'Recorded on this rig. No remote destinations were selected.':n.state==='discarded'?'This private draft was discarded. Nothing was sent.':'No receiver outcomes are recorded yet.')+'</p>')+`<details><summary>Exact receipt data</summary><pre>${E(JSON.stringify(n.payload,null,2))}</pre></details>`;}
    $('channelNoteBytes').textContent=size($('channelNoteText').value)+' / 6,000 bytes';
    $('reviewChannelNote').hidden=!(editable||n?.state==='draft'&&policyChanged);
    $('reviewChannelNote').textContent=policyChanged?'Review updated destinations':'Review destinations';
    $('saveChannelDraft').hidden=!editable;
    $('publishChannelNote').hidden=!id||n.state==='draft'&&(!noteReviewToken||policyChanged)||!['draft','attention'].includes(n.state);
    if(n?.state==='attention')$('noteDestinations').textContent='Inspect outcomes below before retrying. Accepted and unconfirmed destinations remain locked; no automatic resend.';
    modal('channelNoteDialog');
  }
  $('writeChannelNote').onclick=()=>safe(()=>openNote());
  $('channelNoteText').oninput=()=>{$('channelNoteBytes').textContent=size($('channelNoteText').value)+' / 6,000 bytes';};
  async function saveNote(){
    if(noteId&&noteReviewToken)return view.notes.find(n=>n.id===noteId);
    const target=active,epoch=channelEpoch;
    const data={text:$('channelNoteText').value,title:$('channelNoteTitle').value};
    const n=noteId?await api('update-draft',{...data,note_id:noteId,expected_revision:noteRevision}):await api('note',{...data,channel:target,note_id:uid()});
    if(!inChannel(target,epoch))return null;
    noteId=n.id;noteRevision=n.draft_revision||1;noteReviewToken=n.review_token||'';return await reloadView()?n:null;
  }
  $('saveChannelDraft').onclick=()=>work($('saveChannelDraft'),'Saving…',async()=>{if(!await saveNote())return;$('channelNoteDialog').close();setTab('notes');notify('Draft saved locally. Nothing was sent.');});
  $('reviewChannelNote').onclick=()=>work($('reviewChannelNote'),'Preparing review…',async()=>{
    const target=active,epoch=channelEpoch,revision=current().revision;
    const n=await saveNote();
    if(!n||!inChannel(target,epoch))return;
    await api('review-draft',{note_id:n.id,expected_revision:n.draft_revision,expected_channel_revision:revision});
    if(inChannel(target,epoch)&&await reloadView())await openNote(n.id);
  });
  $('publishChannelNote').onclick=()=>work($('publishChannelNote'),'Sharing…',async()=>{
    const target=active,epoch=channelEpoch,publishedNote=noteId;
    try{const result=await job('publish',{note_id:publishedNote,confirmed:true,review_token:noteReviewToken});if(inChannel(target,epoch)){$('channelNoteResult').textContent=JSON.stringify(result.payload,null,2);$('channelNoteResult').hidden=false;notify(result.state==='shared'?'Channel handoff completed. Inspect each receipt.':result.state==='local'?'Recorded locally; no remote destinations.':'Some outcomes need inspection. No blind resend.');}}
    finally{if(inChannel(target,epoch)&&await reloadView())await openNote(publishedNote);}
  });
  document.addEventListener('click',e=>safe(async()=>{
    let b=e.target.closest('[data-folio-note]');if(b)return publishWithFolio('note',b.dataset.folioNote,active);
    b=e.target.closest('[data-open-note]');if(b){if(await reloadView())return openNote(b.dataset.openNote);return;}
    b=e.target.closest('[data-discard-note]');if(b){const target=active,epoch=channelEpoch;await api('discard',{note_id:b.dataset.discardNote});if(inChannel(target,epoch))return reloadView();return;}
    b=e.target.closest('[data-export-reel]');if(b){b.disabled=true;try{const r=await job('export-reel',{note_id:b.dataset.exportReel});save(r.name,r.html,'text/html');notify(r.warning);}finally{b.disabled=false;}return;}
    b=e.target.closest('[data-export-note]');if(b){const r=await api('export-frame',{note_id:b.dataset.exportNote});save(r.name,Uint8Array.from(atob(r.frame_base64),c=>c.charCodeAt(0)),'application/octet-stream');notify(r.warning);}
  }));
  function openCreate(forChat=false){createForChat=forChat;$('channelDialogTitle').textContent=forChat?'Start a chat in a Channel':'Create a Channel';$('createChannelButton').textContent=forChat?'Create & start chatting':'Create Channel';$('channelCreate').hidden=false;$('channelPolicy').hidden=true;$('channelName').value=forChat?'My AI':'';$('channelDescription').value='';modal('channelDialog');$('channelName').focus();}
  $('newChannel').onclick=()=>openCreate();
  $('createChannelButton').onclick=()=>work($('createChannelButton'),'Creating…',async()=>{const ch=await api('create',{name:$('channelName').value,description:$('channelDescription').value});await D().refresh();await openChannel(ch.id);if(createForChat){$('channelDialog').close();$('chatInput').focus();notify('Choose your model above and start chatting. Channel settings has optional rig permissions.');}else{openPolicy();notify('Channel created locally. Choose permissions, then save its card for the other rig.');}});
  function openPolicy(){
    const c=current();if(!c)return;policyRevision=c.revision;policyChannel=active;policyEpoch=channelEpoch;
    $('channelDialogTitle').textContent='#'+c.descriptor.name;$('channelCreate').hidden=true;$('channelPolicy').hidden=false;$('channelId').textContent=c.id;
    $('channelMembers').innerHTML=state.peers.length?state.peers.map(p=>`<div class="channel-member"><span>${E(p.name)}${p.capabilities.includes('channels.v1')?'':' · refresh a6 card'}</span><label><input type="checkbox" data-send-peer="${E(p.id)}" aria-label="Send to ${E(p.name)}" ${c.policy.send_to.includes(p.id)?'checked':''}></label><label><input type="checkbox" data-receive-peer="${E(p.id)}" aria-label="Receive from ${E(p.name)}" ${c.policy.receive_from.includes(p.id)?'checked':''}></label></div>`).join(''):'<p class="microcopy">Add an approved rig first. A local-only channel can still retain your notes.</p>';
    $('channelUse').checked=c.policy.use_in_chat;$('channelMode').value=c.policy.mode;$('channelKeywords').value=c.policy.keywords.join(', ');$('channelRate').value=c.policy.hourly_limit;$('channelPause').checked=c.policy.paused;$('channelArchive').checked=c.policy.archived;$('authorizeAuto').checked=false;modeUI();modal('channelDialog');
  }
  $('channelSettings').onclick=openPolicy;
  function modeUI(){ $('automaticPolicy').hidden=$('channelMode').value!=='automatic_marked'; }
  $('channelMode').onchange=modeUI;
  $('saveChannelPolicy').onclick=()=>work($('saveChannelPolicy'),'Saving…',async()=>{
    const target=policyChannel,epoch=policyEpoch;
    if(!inChannel(target,epoch))throw new Error('The selected Channel changed. Reopen its settings before saving permissions.');
    const policy={send_to:[...document.querySelectorAll('[data-send-peer]:checked')].map(x=>x.dataset.sendPeer),receive_from:[...document.querySelectorAll('[data-receive-peer]:checked')].map(x=>x.dataset.receivePeer),use_in_chat:$('channelUse').checked,mode:$('channelMode').value,keywords:$('channelKeywords').value.split(',').map(x=>x.trim()).filter(Boolean),hourly_limit:Number($('channelRate').value),paused:$('channelPause').checked,archived:$('channelArchive').checked};
    await api('update',{id:target,revision:policyRevision,policy,authorize_automatic:$('authorizeAuto').checked});if(!inChannel(target,epoch)||!await reloadView())return;$('channelDialog').close();sidebar();notify('Local channel permissions saved. Other rigs keep their own settings.');
  });
  $('exportChannelCard').onclick=()=>work($('exportChannelCard'),'Saving…',async()=>{const d=await api('export',{id:active});save(d.name.replace(/[^a-z0-9_-]/gi,'-')+'.braidchannel',JSON.stringify(d,null,2));notify('Signed channel card saved. Import the same card on the other rig.');});
  $('importChannelButton').onclick=()=>$('channelCardFile').click();
  $('channelCardFile').onchange=()=>safe(async()=>{const f=$('channelCardFile').files[0];try{if(!f)return;if(f.size>10000)throw new Error('Channel card too large.');const d=JSON.parse(await f.text()),r=await api('import',{descriptor:d});if(!confirm('Import #'+r.descriptor.name+'?\n\nChannel ID: '+r.descriptor.id+'\nCreator fingerprint: '+r.creator_fingerprint+'\n\nCompare this identity through a trusted channel. All local permissions start OFF.'))return;const c=await api('import',{descriptor:d,confirmed:true});await D().refresh();await openChannel(c.id);openPolicy();}finally{$('channelCardFile').value='';}});
  $('importSignedNote').onclick=()=>$('channelFrameFile').click();
  $('channelFrameFile').onchange=()=>safe(async()=>{const f=$('channelFrameFile').files[0];try{if(!f)return;if(f.size>130000)throw new Error('Signed note too large.');const raw=new Uint8Array(await f.arrayBuffer());let binary='';raw.forEach(b=>{binary+=String.fromCharCode(b);});const r=await job('import-frame',{frame_base64:btoa(binary)});notify(r.phase_b_committed?'Signed note accepted; inspect its indexing receipt.':'Not accepted: '+(r.reason||r.error||'inspect receipt'));await reloadView();}finally{$('channelFrameFile').value='';}});
  $('refreshChannelConflicts').onclick=()=>work($('refreshChannelConflicts'),'Reconciling…',async()=>{const r=await job('reconcile',{id:active});$('channelConflictResult').innerHTML=`<p class="microcopy">${E(r.possible_conflict_count)} possible conflict signal(s). Nothing is silently resolved or erased.</p>`+(r.clusters||[]).map(c=>`<article class="channel-note-card"><span class="channel-note-state">${E(c.status.replaceAll('_',' '))}</span>${c.members.map(n=>`<blockquote>${E(n.text)}</blockquote>`).join('')}</article>`).join('')+`<details><summary>Exact reconciliation</summary><pre>${E(JSON.stringify(r,null,2))}</pre></details>`;});
  if(D()?.getState()){state=D().getState();sidebar();}
document.addEventListener('folio-open-channel',e=>{if(typeof e.detail==='string')safe(async()=>{await D().refresh();await openChannel(e.detail);});});
})();
