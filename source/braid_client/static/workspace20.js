/* Review and connection surfaces. Existing chat/stream renderer is retained. */
'use strict';
(() => {
  const $ = id => document.getElementById(id), D = () => window.BraidDesktop;
  const E = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const tools = {discover_authorized:'Discover scoped rigs and Channels',read_permitted_context:'Read explicitly shared context',propose_note:'Propose Channel notes',propose_handoff:'Propose rig handoffs',request_status:'Inspect own request status'};
  const labels = {awaiting_approval:'Awaiting approval',approved:'Approved · ready for your send',approved_draft:'Approved · local draft',cancelled:'Cancelled before sending',rejected:'Rejected by you',delivery_rejected:'Rejected by receiver',outcome_unknown:'Outcome unconfirmed',sending:'Send requested · receipt pending',accepted:'Accepted by receiver',failed:'Preparation failed',draft_failed:'Draft creation failed',preparing_draft:'Preparing local draft',sent:'Sent',received:'Received',draft_discarded:'Local draft discarded',note_local:'Note recorded locally',note_shared:'Note shared · inspect its receipts',note_attention:'Note outcomes need review',note_sending:'Note send in progress'};
  const attentionStates = ['awaiting_approval','approved','outcome_unknown','failed','draft_failed','delivery_rejected','note_attention'];
  const activeStates = ['awaiting_approval','approved','preparing_draft','sending','sent','received','note_sending'];
  const acknowledgeStates = ['outcome_unknown','failed','draft_failed','delivery_rejected','note_attention'];
  let state = null, graph = null, network = false, selectedNode = '', activeProposal = '', permissionsKey = '';
  let history = new Map(), historyLoaded = false, historyCursor = null, historyBusy = false;
  const proposals = s => [...new Map([...history.values(),...(s?.approvals?.proposals||[])].map(p=>[p.id,p])).values()];
  const needsAttention = p => !p.archived && !p.acknowledged && attentionStates.includes(p.state);
  const inInbox = p => !p.archived && !p.acknowledged && (activeStates.includes(p.state) || needsAttention(p));
  const isTerminal = p => !['awaiting_approval','approved','preparing_draft','sending','note_sending'].includes(p.state);
  function proposalItems(s, folder, query='', peerFilter='') {
    const q=query.trim().toLowerCase();
    const all=proposals(s),byId=new Map(all.map(p=>[p.id,p]));
    const candidates=folder==='reviews'&&historyLoaded?[...history.keys()].map(id=>byId.get(id)).filter(Boolean):all;
    return candidates.filter(p => (folder==='attention' ? needsAttention(p) : folder==='reviews' ? !inInbox(p) : folder==='archive' ? p.archived : folder==='inbox' ? inInbox(p) : false)
      && (!peerFilter || (p.kind==='handoff'&&p.target===peerFilter))
      && (!q || (p.title+' '+p.text+' '+p.provenance.client_name).toLowerCase().includes(q)));
  }
  function contextChoices(s, clientId) {
    const client=s?.approvals?.clients.find(c=>c.id===clientId&&!c.revoked&&c.tools.includes('read_permitted_context'));
    return client ? s.channels.filter(c=>client.channels.includes(c.id)&&!c.policy.archived&&!c.policy.paused).map(c=>[c.id,'#'+c.descriptor.name]) : [];
  }
  function roundedRoute(points) {
    const clean=points.filter((p,i)=>!i||p[0]!==points[i-1][0]||p[1]!==points[i-1][1]);
    let d=`M${clean[0].join(',')}`;
    for(let i=1;i<clean.length-1;i++) {
      const before=clean[i-1],at=clean[i],after=clean[i+1];
      const incoming=Math.hypot(at[0]-before[0],at[1]-before[1]),outgoing=Math.hypot(after[0]-at[0],after[1]-at[1]);
      const r=Math.min(7,incoming/2,outgoing/2);
      const entry=[at[0]-(at[0]-before[0])*r/incoming,at[1]-(at[1]-before[1])*r/incoming];
      const exit=[at[0]+(after[0]-at[0])*r/outgoing,at[1]+(after[1]-at[1])*r/outgoing];
      d+=` L${entry.join(',')} Q${at.join(',')} ${exit.join(',')}`;
    }
    return d+` L${clean.at(-1).join(',')}`;
  }
  function graphGeometry(value) {
    const kinds=['rig','model','mcp_client','channel','folio'], rows={};
    const positions=new Map(value.nodes.map(n=>{const col=Math.max(0,kinds.indexOf(n.kind)),row=rows[n.kind]||0;rows[n.kind]=row+1;return[n.id,{x:col*190+110,y:row*96+240,col}];}));
    const paths=value.edges.map((edge,index)=>{
      const a=positions.get(edge.source),b=positions.get(edge.target);if(!a||!b)return null;
      let d,route=null;
      if(a.col===b.col) {
        const side=Math.max(0,a.x-110-(index%3)*8);
        d=`M${a.x-80},${a.y} Q${side},${(a.y+b.y)/2} ${b.x-80},${b.y}`;
      } else if(Math.abs(a.col-b.col)===1&&a.y===b.y) {
        const dir=Math.sign(b.x-a.x);d=`M${a.x+dir*80},${a.y} L${b.x-dir*80},${b.y}`;
      } else {
        // Vertical rails stay in the 30px gaps between columns; the horizontal
        // rail stays above every node. Even lower-row links avoid other boxes.
        const dir=Math.sign(b.x-a.x),left=a.x+dir*95,right=b.x-dir*95,roof=40+(index%6)*20;
        route=left===right?[[a.x+dir*80,a.y],[left,a.y],[right,b.y],[b.x-dir*80,b.y]]
          :[[a.x+dir*80,a.y],[left,a.y],[left,roof],[right,roof],[right,b.y],[b.x-dir*80,b.y]];
        d=roundedRoute(route);
      }
      return {...edge,d,route};
    }).filter(Boolean);
    return {positions,paths,height:Math.max(340,...Object.values(rows).map(n=>n*96+190))};
  }
  const safe = async fn => {try{return await fn();}catch(e){D().toast(e.message || String(e));return null;}};
  async function act(button, data) {
    if(button.disabled)return;
    button.disabled=true;button.setAttribute('aria-busy','true');
    try {const result=await D().api('approval',{...data,confirmed:true});if(result?.id&&result.state&&result.provenance)history.set(result.id,result);await D().refresh();return result;}
    finally {button.disabled=false;button.removeAttribute('aria-busy');}
  }
  function targetName(p) {
    return p.kind==='note' ? '#'+(state?.channels.find(c=>c.id===p.target)?.descriptor.name || 'Channel unavailable')
      : state?.peers.find(c=>c.id===p.target)?.name || 'Rig unavailable';
  }
  async function loadHistory(more=false) {
    if(historyBusy||more&&!historyCursor)return;
    historyBusy=true;
    try {
      const page=await D().api('approval',{action:'history',limit:100,before:more?historyCursor:null});
      if(!more)history=new Map();
      for(const p of page.proposals)history.set(p.id,p);
      historyLoaded=true;historyCursor=page.next_cursor??null;
      await D().refresh();
    } finally {historyBusy=false;}
  }
  window.BraidApprovals = {
    attentionCount: s => proposals(s).filter(needsAttention).length,
    inboxCount: s => proposals(s).filter(inInbox).length,
    proposalItems, contextChoices, graphGeometry, loadHistory,
    prepend(s, folder, query, selected, peerFilter, handoffCount=0) {
      state=s;
      const items=proposalItems(s,folder,query,peerFilter);
      const plural=(count,noun)=>count+' '+noun+(count===1?'':'s');
      $('folderMeta').textContent=plural(items.length,'proposal')+(folder==='reviews'?' · completed or archived': ' · '+plural(handoffCount,'handoff'));
      const list=$('messageList');
      if(folder==='reviews'&&!items.length)list.innerHTML='<div class="empty-list">No completed or archived proposals in this page.</div>';
      if(!items.length&&folder!=='reviews')return;
      if(items.length&&list.querySelector('.empty-list'))list.replaceChildren();
      list.insertAdjacentHTML('afterbegin',items.map(p=>`<button class="message-item proposal-item ${selected==='proposal:'+p.id?'selected':''}" data-message="proposal:${E(p.id)}" aria-current="${selected==='proposal:'+p.id}"><div class="message-top"><span class="message-sender">${E(p.provenance.client_name)} <span class="proposal-source">MCP</span></span><span class="pill">${E(labels[p.state]||p.state)}${p.acknowledged?' · acknowledged':''}</span></div><div class="message-subject">${E(p.title)}</div><div class="message-preview">${E(p.text)}</div><div class="message-bottom">${p.kind==='note'?'Note for':'Handoff to'} ${E(targetName(p))}</div></button>`).join(''));
      if(folder==='reviews')list.insertAdjacentHTML('beforeend',historyCursor?'<div class="history-navigation"><button class="btn" data-review-history="more">Load older review history</button></div>':historyLoaded?'<p class="microcopy history-navigation">All retained review history loaded.</p>':'<p class="microcopy history-navigation">Loading review history…</p>');
    },
    reader(id,s) {
      if(!id?.startsWith('proposal:')){activeProposal='';$('readingPane').dataset.proposalKey='';return false;}
      state=s;activeProposal=id.slice(9);const p=proposals(s).find(x=>x.id===activeProposal);
      document.querySelector('.mail-layout').classList.add('has-selection');
      const pane=$('readingPane'),key=JSON.stringify(p);
      if(pane.dataset.proposalKey===key)return true;
      pane.dataset.proposalKey=key;
      if(!p){pane.innerHTML='<div class="empty-list">This proposal is outside the current history window. Refresh or inspect the local audit record.</div>';return true;}
      let actions=p.state==='awaiting_approval'?`<button class="btn primary" data-review="approve">Approve ${p.kind==='note'?'as local draft':'handoff'}</button><button class="btn" data-review="reject">Reject proposal</button>`
        :p.state==='approved'?'<button class="btn primary" data-review="send">Send this exact handoff</button><button class="btn" data-review="reject">Cancel handoff</button>':'';
      if(p.kind==='note'&&p.note_id)actions+=`<button class="btn" data-review="open-draft">${p.state==='approved_draft'?'Open local draft':'Inspect Channel note'}</button>`;
      if(acknowledgeStates.includes(p.state)&&!p.acknowledged)actions+='<button class="btn" data-review="acknowledge">Acknowledge & move to history</button>';
      if(isTerminal(p)&&(!acknowledgeStates.includes(p.state)||p.acknowledged||p.archived))actions+=`<button class="btn" data-review="${p.archived?'restore':'archive'}">${p.archived?'Restore from archive':'Archive proposal'}</button>`;
      const steps=p.handoff_steps||[];
      const guidance=p.kind==='note'?'Approval creates a local draft. Edit it in Channels, then review the exact text and destinations before sharing. The original proposal and its source remain in this record.':'Approval stages this exact handoff. A separate send action is required. Receiver chat permission remains unobserved here.';
      const uncertainty=p.state==='outcome_unknown'?'<p class="microcopy">A receipt is missing. This handoff may already have arrived. Acknowledging changes only its review status and does not resend or establish non-delivery.</p>':'';
      const acknowledgment=p.acknowledged?'<p class="microcopy">Acknowledged and moved to history. The recorded outcome is unchanged; an unconfirmed handoff may already have arrived. Nothing was retried.</p>':'';
      pane.innerHTML=`<div class="reader-head"><div class="reader-kicker"><span>PROPOSED BY AN EXTERNAL CLIENT</span><button class="icon-button" data-read-action="back" aria-label="Back to Inbox">←</button></div><h2 class="reader-title">${E(p.title)}</h2><p>From ${E(p.provenance.client_name)} · ${E(state.settings.name)}</p><p>${E(labels[p.state]||p.state)}${p.archived?' · archived':''}</p></div><div class="reader-body"><p class="proposal-warning">External output is untrusted. Review the text and destination. The registered client label does not verify an application, model, or agent.</p><p class="microcopy">${p.kind==='note'?'Channel note':'Exact handoff destination'}: <strong>${E(targetName(p))}</strong>${p.provenance.client_revoked?' · Client revoked':''}</p><div class="message-content">${E(p.text)}</div><div class="handoff-progress proposal-progress">${steps.map(x=>`<div class="handoff-step" data-state="${x.observed?'confirmed':'pending'}"><strong>${x.observed?'✓ ':''}${E(x.label)}</strong><small>${x.observed?'Recorded':'Unobserved'}</small></div>`).join('')}</div><p class="microcopy">${guidance}</p>${uncertainty}${acknowledgment}<div class="actions">${actions}</div><p id="proposalActionStatus" role="status"></p><details><summary>Recorded provenance and events</summary><pre>${E(JSON.stringify({provenance:p.provenance,events:p.events,delivery:p.delivery},null,2))}</pre></details></div>`;
      return true;
    }
  };
  document.addEventListener('click',e=>safe(async()=>{
    if(e.target.closest('[data-review-history]'))return loadHistory(true);
    const b=e.target.closest('[data-review]');if(!b)return;
    const p=proposals(state).find(x=>x.id===activeProposal);if(!p)return;
    const action=b.dataset.review;
    if(action==='open-draft')return window.dispatchEvent(new CustomEvent('braid:open-proposal-draft',{detail:{channel:p.target,note:p.note_id}}));
    if(action==='send') {
      b.disabled=true;
      try{await D().job('approval',{action:'send',id:p.id,confirmed:true});await D().refresh();}
      finally{b.disabled=false;}
    } else if(action==='acknowledge')await act(b,{action:'acknowledge',id:p.id});
    else if(action==='archive'||action==='restore')await act(b,{action:'archive',id:p.id,archived:action==='archive'});
    else await act(b,{action:'review',id:p.id,decision:action});
  }));

  const checkbox=(kind,id,name)=>`<label class="check-line"><input type="checkbox" data-grant="${kind}" value="${E(id)}">${E(name)}</label>`;
  function choices(id,items) {
    const old=$(id).value,key=JSON.stringify(items);if($(id).dataset.choiceKey===key)return;
    $(id).dataset.choiceKey=key;
    $(id).innerHTML='<option value="">Choose…</option>'+items.map(([value,name])=>`<option value="${E(value)}">${E(name)}</option>`).join('');
    $(id).value=items.some(([value])=>value===old)?old:'';
  }
  function renderContextChannels() {if(state)choices('contextChannel',contextChoices(state,$('contextClient').value));}
  function renderPermissions() {
    if(!state)return;
    const a=state.approvals||{clients:[],contexts:[]};
    const key=JSON.stringify([a.clients,a.contexts,state.channels.map(c=>[c.id,c.descriptor.name,c.policy.archived,c.policy.paused]),state.peers.map(p=>[p.id,p.name,p.folio_only])]);
    if(key===permissionsKey)return;
    permissionsKey=key;
    $('clientList').innerHTML=a.clients.length?a.clients.map(c=>`<div class="connection-row"><div><strong>${E(c.name)}</strong><small>${c.revoked?'Revoked':c.tools.length+' tools · '+c.channels.length+' Channels · '+c.rigs.length+' rigs'}</small><small>${E(c.tools.map(t=>tools[t]).join(' · '))}</small></div>${c.revoked?'':`<button class="btn small" data-revoke-client="${E(c.id)}">Revoke access</button>`}</div>`).join(''):'<p class="microcopy">No MCP clients authorized.</p>';
    if(!$('mcpTools').querySelector('input'))$('mcpTools').innerHTML='<legend>Allowed operations</legend>'+Object.entries(tools).map(([id,name])=>checkbox('tool',id,name)).join('');
    const update=(id,kind,items)=>{
      const key=JSON.stringify(items);if($(id).dataset.choiceKey===key)return;
      const chosen=new Set([...$(id).querySelectorAll('input:checked')].map(e=>e.value));
      $(id).dataset.choiceKey=key;$(id).querySelectorAll('label').forEach(e=>e.remove());
      $(id).insertAdjacentHTML('beforeend',items.map(([value,name])=>checkbox(kind,value,name)).join(''));
      $(id).querySelectorAll('input').forEach(e=>{e.checked=chosen.has(e.value);});
    };
    update('mcpChannels','channel',state.channels.filter(c=>!c.policy.archived&&!c.policy.paused).map(c=>[c.id,'#'+c.descriptor.name]));
    update('mcpRigs','rig',state.peers.filter(p=>!p.folio_only).map(p=>[p.id,p.name]));
    choices('contextClient',a.clients.filter(c=>!c.revoked&&c.tools.includes('read_permitted_context')).map(c=>[c.id,c.name]));
    renderContextChannels();
    $('contextList').innerHTML=a.contexts.map(c=>{
      const client=a.clients.find(x=>x.id===c.client_id),revoked=c.revoked||!client||client.revoked;
      const channel=state.channels.find(x=>x.id===c.channel_id);
      const availability=revoked?'Revoked':!channel||channel.policy.archived||channel.policy.paused?'Channel unavailable · read blocked':'Explicit context grant';
      return `<div class="connection-row"><div><strong>${E(c.title)}</strong><small>${E(client?.name||'Client')} · #${E(channel?.descriptor.name||'Channel unavailable')} · ${availability}</small></div>${revoked?'':`<button class="btn small" data-revoke-context="${E(c.id)}">Revoke context</button>`}</div>`;
    }).join('');
  }
  function renderConnections() {
    $('connectionsListButton').setAttribute('aria-pressed',String(!network));
    $('connectionsGraphButton').setAttribute('aria-pressed',String(network));
    if(!graph)return;
    $('connectionsStatus').textContent=graph.notice;
    if(!network) {
      $('connectionsContent').innerHTML=graph.nodes.map(n=>`<div class="connection-row"><div><span class="eyebrow">${E(n.kind.replace('_',' '))}</span><strong>${E(n.name)}</strong><small>${E(n.status)}${n.checked_at?' · '+E(new Date(n.checked_at*1000).toLocaleString()):''}</small></div><button class="btn small" data-node="${E(n.id)}">Inspect</button></div>`).join('')+'<div id="nodeDetail" role="status"></div>';
    } else {
      const {positions,paths,height}=graphGeometry(graph);
      $('connectionsContent').innerHTML=`<p class="microcopy">Select a node or use Tab and Enter to inspect its saved relationships.</p><div class="connection-graph"><svg viewBox="0 0 980 ${height}" aria-label="Saved Braid relationships" role="group">${paths.map(e=>`<path class="graph-edge" data-source="${E(e.source)}" data-target="${E(e.target)}" d="${e.d}"><title>${E(e.relation)}</title></path>`).join('')}${graph.nodes.map(n=>{const p=positions.get(n.id);return `<g role="button" tabindex="0" data-node="${E(n.id)}" aria-label="${E(n.name+': '+n.status)}" transform="translate(${p.x-80},${p.y-28})"><rect width="160" height="56" rx="8"/><text x="12" y="23">${E(n.name.length>20?n.name.slice(0,19)+'…':n.name)}</text><text class="graph-kind" x="12" y="43">${E(n.kind.replace('_',' '))}</text></g>`;}).join('')}</svg></div><div id="nodeDetail" role="status"></div>`;
    }
    if(selectedNode)inspectNode(selectedNode);
  }
  function inspectNode(id) {
    selectedNode=id;const n=graph?.nodes.find(x=>x.id===id);if(!n)return;
    const links=graph.edges.filter(e=>e.source===id||e.target===id);
    $('nodeDetail').innerHTML=`<div class="node-detail"><h3>${E(n.name)}</h3><p>${E(n.status)}</p>${n.application_identity?`<p class="microcopy">${E(n.application_identity)}</p>`:''}${links.map(e=>`<p>${E(graph.nodes.find(x=>x.id===e.source)?.name)} → ${E(graph.nodes.find(x=>x.id===e.target)?.name)}<small>${E(e.relation)}</small></p>`).join('')||'<p>No active relationship grants.</p>'}</div>`;
    $('connectionsContent').querySelectorAll('[data-node]').forEach(e=>e.classList.toggle('node-selected',e.dataset.node===id));
    $('connectionsContent').querySelectorAll('.graph-edge').forEach(e=>e.classList.toggle('edge-selected',e.dataset.source===id||e.dataset.target===id));
  }
  async function loadConnections() {
    $('connectionsStatus').textContent='Loading saved connections…';
    try{graph=await D().api('connections');renderConnections();}
    catch(e){$('connectionsStatus').textContent='Could not refresh connections. '+e.message;}
  }
  window.addEventListener('braid:state',e=>{state=e.detail;if($('connectionsDialog').open)renderPermissions();});
  window.addEventListener('braid:ready',()=>{
    $('connectionsButton').onclick=()=>safe(async()=>{network=false;selectedNode='';$('connectionsDialog').showModal();renderPermissions();await loadConnections();});
    $('connectionsClose').onclick=()=>$('connectionsDialog').close();
    $('connectionsDialog').addEventListener('close',()=>{$('mcpToken').value='';$('mcpCredential').hidden=true;});
    $('connectionsListButton').onclick=()=>{network=false;renderConnections();};
    $('connectionsGraphButton').onclick=()=>{network=true;renderConnections();};
    $('connectionsRefresh').onclick=()=>safe(async()=>{await D().refresh();await loadConnections();});
    $('clearMcpToken').onclick=()=>{$('mcpToken').value='';$('mcpCredential').hidden=true;};
    $('contextClient').onchange=renderContextChannels;
    $('grantMcpClient').onclick=()=>safe(async()=>{
      const values=kind=>[...document.querySelectorAll(`[data-grant="${kind}"]:checked`)].map(e=>e.value);
      const r=await act($('grantMcpClient'),{action:'grant-client',name:$('mcpClientName').value,tools:values('tool'),channels:values('channel'),rigs:values('rig')});
      if(r){$('mcpToken').value=r.token;$('mcpUrl').value=location.origin;$('mcpCredential').hidden=false;$('mcpClientName').value='';document.querySelectorAll('[data-grant]').forEach(e=>{e.checked=false;});await loadConnections();}
    });
    $('grantMcpContext').onclick=()=>safe(async()=>{
      await act($('grantMcpContext'),{action:'grant-context',client_id:$('contextClient').value,channel:$('contextChannel').value,title:$('contextTitle').value,text:$('contextText').value});
      $('contextText').value='';$('contextTitle').value='';
    });
    $('connectionsDialog').addEventListener('click',e=>safe(async()=>{
      const c=e.target.closest('[data-revoke-client]'),t=e.target.closest('[data-revoke-context]'),n=e.target.closest('[data-node]');
      if(c){await act(c,{action:'revoke-client',id:c.dataset.revokeClient});await loadConnections();}
      if(t)await act(t,{action:'revoke-context',id:t.dataset.revokeContext});
      if(n)inspectNode(n.dataset.node);
    }));
    $('connectionsDialog').addEventListener('keydown',e=>{const n=e.target.closest('[data-node]');if(n&&['Enter',' '].includes(e.key)){e.preventDefault();inspectNode(n.dataset.node);}});
  });
})();
