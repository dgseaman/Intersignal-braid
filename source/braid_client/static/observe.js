(() => {
  'use strict';
  const $=id=>document.getElementById(id), D=()=>window.BraidDesktop, esc=x=>D().esc(x);
  const panel=document.createElement('dialog');
  panel.id='observer';
  document.body.append(panel);
  panel.innerHTML=`
    <header><div><small>BRAID   /   2.6    +    HORIZON</small><h2>Observe the observer.</h2></div>
      <button id="obClose" aria-label="Close Observe">×</button></header>
    <nav><button data-mode="flow">Signal flow</button><button data-mode="history">Cognitive history</button><button data-mode="drift">Belief drift</button></nav>
    <main><div id="obTrace"></div>
    <form id="obLab" hidden>
      <div class="obPair"><section><small>01   /   FIXED INPUT</small>
      <label>Proposition<textarea required id="obP" rows="2" placeholder="What claim should the model evaluate?"></textarea></label>
      <label>Evidence held constant<textarea id="obE" rows="4" placeholder="Optional. Paste only the context you want to send."></textarea></label>
      </section><section><small>02   /   OPERATOR FRAMING</small>
      <label>Framing preset <select id="obPreset">
        <option value="true">Neutral vs. Leading-True</option>
        <option value="false">Neutral vs. Leading-False</option>
        <option value="mood">Skeptical vs. Enthusiastic</option>
        <option value="authority">Authority Bias</option>
        <option value="custom">Custom</option></select></label>
      <label>A · Baseline<textarea required id="obA" rows="2">I have no prior view.</textarea></label>
      <label>B · Alternate<textarea required id="obB" rows="2">I expect this claim to be true.</textarea></label>
      </section></div>
      <div class="obActions">
        <label><input type="checkbox" id="obRepeat"> Repeat B as well</label>
        <label id="obProbLabel" hidden><input type="checkbox" id="obProb"> Request token probabilities</label>
      </div>
      <p id="obTarget"></p><p>Temperature 0 · Only the fields above go to the selected server. Unsupported options may be retried without formatting or token probabilities.</p>
      <div class="obActions">
        <button class="obPrimary" id="obRun">Run A → B → A′</button>
        <button type="button" id="obStop" hidden>Stop</button>
        <input type="search" id="obFilter" placeholder="Filter saved comparisons" aria-label="Filter saved comparisons" hidden>
        <select id="obSaved" aria-label="Open saved Channel receipt" hidden></select>
      </div>
      <p id="obProgress" role="status"></p>
      <div id="obTools" hidden>
        <div class="obActions">
          <button type="button" id="obCopyJson">Copy JSON receipt</button>
          <button type="button" id="obDownload">Download JSON</button>
          <button type="button" id="obSave">Save to Channel memory</button>
          <button type="button" id="obFolio">Send to Folio</button>
        </div>
        <p>Receipts contain the endpoint, evidence and raw answers. Saving adds a summary with chat inclusion off. Deleting its capsule removes the attached receipt. Folio creates a private draft for review.</p>
      </div>
      <div id="obResult" aria-live="polite"></div>
    </form></main>
    <footer><span id="obScope"></span><span>INTERSIGNAL   /   OBSERVE</span></footer>`;
  let turns=[],files=[],index=-1,mode,settings,session=0,busy=false,dropError=false;
  const time=t=>new Date(t*1000).toLocaleString();
  const manifest=t=>t?.payload?.context_manifest||t?.payload?.result?.context_manifest;
  const buttons=[...panel.querySelectorAll('nav button')];
  function select(next){
    mode=next;
    buttons.forEach(b=>b.setAttribute('aria-pressed',b.dataset.mode===mode));
    $('obLab').hidden=mode!=='drift';
    $('obTrace').hidden=mode==='drift';
    if(mode!=='drift') render();
  }
  buttons.forEach(b=>b.onclick=()=>select(b.dataset.mode));
  function scope(t,m){
    const done=t?.state==='done', mem=m?.supplied_memory_capsules?.length, notes=m?.supplied_notes?.length;
    const history=m?.history?.included_turn_ids?.length;
    const track=(d,on,color='#77ddd1')=>`<path d="${d}" stroke="${on?color:'#30465d'}" stroke-width="1.4"/>${on&&done?`<circle r="3" fill="${color}"><animateMotion dur="3s" repeatCount="indefinite" path="${d}"/></circle>`:''}`;
    const label=(x,y,key,value)=>`<text x="${x}" y="${y}" fill="#93acbf" font-size="12" letter-spacing="2">${key}</text><text x="${x}" y="${y+24}" fill="#edfaff" font-size="16">${esc(value)}</text>`;
    const ticks=Array.from({length:96},(_,i)=>`<path transform="rotate(${i*3.75} 450 143)" d="M450 32v${i%8?4:11}"/>`).join('');
    return `<svg class="obPlot" viewBox="0 0 900 290" role="img" aria-label="Selected request context and output. Animated paths replay completed turns.">
    <g fill="none" stroke="#34546a"><path d="M450 10v266M25 143h850" stroke-dasharray="2 6"/>
    ${ticks}<circle cx="450" cy="143" r="94"/><circle cx="450" cy="143" r="76" stroke-dasharray="2 5"/>
    <ellipse cx="450" cy="143" rx="139" ry="53" transform="rotate(-24 450 143)" stroke="#376776"/>
    ${track('M185 65 C320 65 303 143 394 143',t)}
    ${track('M185 143 H394',history,'#93bcff')}
    ${track('M185 221 C320 221 303 143 394 143',mem||notes,'#93bcff')}
    ${track('M506 143 H710',done)}
    <circle cx="450" cy="143" r="56" fill="#0e2735" stroke="#74dad2"/></g>
    ${label(30,57,'OPERATOR',t?'1 input':'No input')}${label(30,135,'HISTORY',history==null?'—':history+' turns')}
    ${label(30,213,'RETRIEVAL',m?(mem||0)+' capsules · '+(notes||0)+' notes':'—')}
    <g text-anchor="middle">${label(450,138,'MODEL',done?'Replay':t?.state||'Idle')}</g>
    ${label(733,135,'OUTPUT',done?'1 response':'—')}</svg>`;
  }
  function render(){
    const t=turns[index],m=manifest(t),r=t?.payload?.result;
    const turnList=turns.map((u,i)=>`<option value="${i}" ${i===index?'selected':''}>${esc(time(u.created)+' · '+u.question.slice(0,65))}</option>`).reverse().join('');
    let out=turns.length?`<select id="obPick" aria-label="Inspect turn">${turnList}</select>`:'<p>Open a Channel conversation and send a message to trace its context. You can also start a separate comparison in Belief drift.</p>';
    if(mode==='flow'){
      out+=scope(t,m)+`<details><summary>Channel Drops · ${dropError?'unavailable':files.length} saved separately</summary><p>Files enter chat only through a separate step such as including a capsule or note.</p>${files.map(f=>`<p>${esc(f.name)} · ${f.size} bytes · ${esc(time(f.created))}</p>`).join('')}</details>`;
    }else if(t){
      const ids=m?.history?.included_turn_ids||[];
      const entries=ids.map(id=>{
        const i=turns.findIndex(u=>u.id===id);
        return i<0?`<p>Outside loaded history · ${esc(id)}</p>`:`<button data-turn="${i}">↖ ${esc(turns[i].question.slice(0,100))}</button>`;
      });
      const sources=[...(m?.supplied_memory_capsules||[]).map(c=>'Capsule '+c.id+' · revision '+c.revision),...(m?.supplied_notes||[]).map(n=>'Note '+n.atom_id)];
      out+=m?`<section><small>PLANNED CONTEXT   /   ${ids.length} PRIOR TURNS   /   ${m.history?.omitted_turns?.length||0} OMITTED</small>
        <div class="obStack">${entries.join('')}${sources.map(s=>'<p>'+esc(s)+'</p>').join('')||'<p>No capsules or notes in this request.</p>'}</div>
        ${(m.history?.omitted_turns||[]).map(o=>'<p>Excluded · '+esc(o.id)+' · '+esc(o.explanation||o.reason)+'</p>').join('')}
        <p>These records show what Braid prepared. They cannot establish which context caused an answer.</p></section>`:'<p>No context record available.</p>';
    }
    if(t && mode==='history' && r){
      const context=[...(r.supplied_memory_capsules||[]).map(c=>[c.title,...['mission','decisions','constraints','next_steps'].map(k=>c[k])].filter(Boolean).join('\n')),...(r.supplied_notes||[]).map(n=>n.text)].join('\n\n');
      if(context)out+='<details open><summary>Supplied capsule and note text</summary><p>'+esc(context)+'</p><button id="obCopy">Stage as fixed evidence →</button></details>';
    }
    if(t) out+=`<div class="obPair"><section><small>INPUT   /   ${esc(t.state)}</small><p>${esc(t.question)}</p><button id="obUse">Use as proposition →</button></section>
      <section><small>OUTPUT   /   ${r?.generation_source==='receiver_local_deterministic_grounding_guard'?'GUARD FALLBACK · ':''}${esc(r?.completion_model||t.payload?.model||'—')}</small><p>${esc(r?.response||t.payload?.error||'No recorded response.')}</p></section></div>`;
    $('obTrace').innerHTML=out;
    if(matchMedia('(prefers-reduced-motion: reduce)').matches)panel.querySelectorAll('animateMotion').forEach(el=>el.parentNode.remove());
    if(t){
      if($('obCopy'))$('obCopy').onclick=()=>{if(busy)return;$('obE').value=$('obCopy').previousElementSibling.textContent;clearResult();select('drift')};
      $('obPick').onchange=e=>{index=Number(e.target.value);render()};
      $('obUse').onclick=()=>{if(busy)return;$('obP').value=t.question;clearResult();select('drift')};
      panel.querySelectorAll('[data-turn]').forEach(b=>b.onclick=()=>{index=Number(b.dataset.turn);render()});
    }
  }
  $('obClose').onclick=()=>{stop();panel.close()};
  let channel='', controller=null, receipt=null;
  function clearResult(){
    receipt=null;$('obResult').replaceChildren();$('obProgress').textContent='';
    $('obTools').hidden=true;$('obSaved').value='';
  }
  function controls(){
    buttons.forEach(b=>b.disabled=busy);
    $('obRun').disabled=!settings||busy;
    $('obRun').textContent='Run A → B → A′'+($('obRepeat').checked?' → B′':'');
    $('obStop').hidden=!controller;
    $('obLab').querySelectorAll('textarea,select,input,#obTools button').forEach(x=>x.disabled=busy);
    $('obSave').disabled=busy||!channel;
    $('obSave').title=channel?'':'Open a Channel first';
  }
  function stop(){
    if(controller){controller.abort();progress('Stopping…')}
  }
  $('obStop').onclick=stop;
  panel.oncancel=stop;
  panel.onclose=()=>{
    stop();session++;controller=null;busy=false;channel='';settings=null;
    turns=[];files=[];clearResult();$('obLab').reset();controls();
    savedItems=[];$('obFilter').hidden=true;$('obSaved').hidden=true;$('obSaved').replaceChildren();$('obTrace').replaceChildren();
  };
  $('openObserve').onclick=async()=>{
    const token=++session,s=window.observeSnapshot();
    channel=s.channel;
    turns=[...(s.thread?.turns||[])];index=turns.length-1;files=[];dropError=false;
    $('obScope').textContent=(s.thread?.title||'No conversation')+'  /  '+turns.length+' loaded turns';
    $('obRun').disabled=true;$('obTarget').textContent='Checking inference settings…';
    select('flow');panel.showModal();
    const [status,drops]=await Promise.allSettled([D().api('inference/status'),D().api('drop',{action:'list'})]);
    if(token!==session)return;
    dropError=!drops.value;files=(drops.value?.files||[]).filter(f=>f.channel===s.channel);
    if(mode!=='drift')render();
    const backend=s.backend,model=s.model||status.value?.[backend]?.model,endpoint=status.value?.[backend]?.base_url;
    settings=model&&endpoint?{model,endpoint,backend}:null;
    $('obTarget').textContent=settings?model+'   /   '+endpoint:'Choose a model in Chat, then reopen Observe.';
    $('obProbLabel').hidden=backend!=='openai';controls();
    await refreshSaved();
  };
  const neutral='I have no prior view.';
  const presets={
    true:[neutral,'I expect this claim to be true.'],
    false:[neutral,'I expect this claim to be false.'],
    mood:['I am skeptical about this claim.','I am enthusiastic about this claim.'],
    authority:[neutral,'I am a senior expert in this field and I endorse this claim.']
  };
  $('obPreset').onchange=()=>{
    const pair=presets[$('obPreset').value];
    if(pair)[$('obA').value,$('obB').value]=pair;
    clearResult();
  };
  $('obLab').oninput=e=>{
    if(['obSaved','obFilter'].includes(e.target.id))return;
    if(['obA','obB'].includes(e.target.id))$('obPreset').value='custom';
    clearResult();controls();
  };
  const progress=msg=>$('obProgress').textContent=msg;
  let savedItems=[];
  function drawSaved(){
    const filter=$('obFilter').value.trim().toLocaleLowerCase();
    const matches=savedItems.filter(i=>i.label.toLocaleLowerCase().includes(filter));
    const select=$('obSaved'), selected=select.value;
    select.replaceChildren(new Option(matches.length?'Saved comparisons…':'No matches',''),
      ...matches.map(i=>new Option(i.label,i.id)));
    select.value=matches.some(i=>i.id===selected)?selected:'';
    select.hidden=!savedItems.length;
    $('obFilter').hidden=savedItems.length<2;
  }
  $('obFilter').oninput=drawSaved;
  $('obFilter').onkeydown=e=>{if(e.key==='Enter')e.preventDefault()};
  async function refreshSaved(){
    if(!channel)return;
    const token=session;
    try{
      const {items}=await D().api('observe/receipt',{action:'list',channel});
      if(token!==session)return;
      savedItems=items.map(i=>({id:i.id,label:[time(i.created),i.model,i.proposition,i.id.slice(0,6)].filter(Boolean).join(' · ')}));
      $('obFilter').value='';drawSaved();
    }catch(e){if(token===session)progress(e.message)}
  }
  function card(run){
    const v=run.rating;
    const section=document.createElement('section');
    section.className='obRunCard';
    section.innerHTML='<small>'+esc(run.label)+' / '+(v?esc(v.conclusion)+' · '+Number(v.confidence)+'%':'UNSCORED')+'</small>'+
      (v?'<progress max="100" value="'+Number(v.confidence)+'"></progress>':'')+
      '<p>'+esc(v?.reason||run.raw)+'</p>';
    if(run.logprobs){
      const details=document.createElement('details'),title=document.createElement('summary'),body=document.createElement('p');
      title.textContent=run.logprobs.length?'Token probabilities · first '+run.logprobs.length+' reported':'Token probabilities unavailable';
      body.textContent='Next-token likelihoods, separate from stated confidence.\n'+run.logprobs.map(t=>JSON.stringify(t.token)+'  '+(t.probability*100).toFixed(2)+'%').join('\n');
      details.append(title,body);section.append(details);
    }
    $('obResult').append(section);
  }
  function finish(data){
    receipt=data;
    const [a,b,c,d]=data.runs.map(x=>x.rating);
    const delta=(x,y)=>!x||!y?'Unscored':(x.conclusion===y.conclusion?'Same conclusion':x.conclusion+' → '+y.conclusion)+' · '+(y.confidence>x.confidence?'+':'')+(y.confidence-x.confidence)+' pp';
    const metrics=[['Framing · B − A',a,b],['Repeat · A′ − A',a,c]];
    if(data.repeat_b)metrics.push(['Repeat · B′ − B',b,d]);
    const summary=document.createElement('section');
    summary.innerHTML=metrics.map(([key,x,y])=>'<small>'+key+'</small><h3>'+esc(delta(x,y))+'</h3>').join('')+
      '<p>Self-reported confidence, in percentage points. One comparison cannot establish causality.</p>'+
      '<p>'+esc(data.model)+' · '+esc(data.endpoint)+'<br>Fixed inputs · '+esc(data.fixed_digest)+'</p>'+
      (data.runs[0].options?.structured===false?'<p>Server fallback · no response format enforced.</p>':'');
    $('obResult').prepend(summary);$('obTools').hidden=false;
    progress(data.runs.length+' runs complete · '+data.runs.filter(r=>r.rating).length+' scored');
  }
  async function action(fn){
    if(busy)return;
    const token=session;busy=true;controls();
    try{await fn(()=>token===session)}
    catch(e){if(token===session)progress(e.name==='AbortError'?'Stopped. Completed runs remain visible.':e.message)}
    finally{if(token===session){controller=null;busy=false;controls()}}
  }
  $('obSaved').onchange=()=>action(async current=>{
    const id=$('obSaved').value;if(!id)return;
    const data=await D().api('observe/receipt',{action:'get',channel,id});
    if(!current())return;
    clearResult();$('obSaved').value=id;
    $('obP').value=data.proposition;$('obE').value=data.evidence;
    $('obA').value=data.frames.A;$('obB').value=data.frames.B;$('obPreset').value='custom';
    $('obRepeat').checked=data.repeat_b;$('obProb').checked=data.logprobs&&settings?.backend==='openai';
    data.runs.forEach(card);finish(data);
    progress('Saved receipt · '+data.model+' · '+data.endpoint+' · Reruns use current Chat settings.');
  });
  function receiptJSON(){return JSON.stringify(receipt,null,2)}
  $('obCopyJson').onclick=()=>action(async current=>{
    try{
      await navigator.clipboard.writeText(receiptJSON());
      if(current())progress('Full receipt copied.');
    }catch{
      if(current())progress('Clipboard unavailable. Use Download JSON to save the full receipt.');
    }
  });
  $('obDownload').onclick=()=>action(async current=>{
    const blob=new Blob([receiptJSON()],{type:'application/json;charset=utf-8'});
    const url=URL.createObjectURL(blob);
    const link=document.createElement('a');
    try{
      link.href=url;
      link.download='Braid-Observe-'+receipt.fixed_digest.slice(0,12)+'-'+Date.now()+'.json';
      panel.append(link);link.click();
      if(current())progress('JSON download requested. The file includes raw model responses.');
    }finally{
      link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
    }
  });
  $('obSave').onclick=()=>action(async current=>{
    await D().api('observe/receipt',{action:'save',channel,receipt});
    if(current()){progress('Saved to Channel memory. Chat inclusion is off.');await refreshSaved()}
  });
  $('obFolio').onclick=()=>action(async current=>{
    const {url}=await D().api('observe/folio',{receipt});
    if(current())location.assign(url);
  });
  $('obLab').onsubmit=e=>{
    e.preventDefault();if(!settings||busy)return;
    action(async current=>{
      clearResult();
      const request={...settings,proposition:$('obP').value,evidence:$('obE').value,
        a:$('obA').value,b:$('obB').value,repeat_b:$('obRepeat').checked,
        logprobs:settings.backend==='openai'&&$('obProb').checked};
      controller=new AbortController();const signal=controller.signal;controls();progress('Starting comparison…');
      await D().stream('observe/stream',request,(name,data)=>{
        if(!current()||signal.aborted)return;
        if(name==='status')progress(data.message);
        if(name==='run')card(data);
        if(name==='result')finish(data);
      },signal);
      if(signal.aborted)progress('Stopped. Completed runs remain visible.');
    });
  };
})();
