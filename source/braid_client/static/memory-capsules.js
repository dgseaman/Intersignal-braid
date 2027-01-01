/* Operator-written mission memory. Files and inclusion never grant permissions. */
'use strict';
(() => {
  const $=id=>document.getElementById(id), D=()=>window.BraidDesktop;
  const E=x=>D().esc(String(x??''));
  const fields={title:'memoryTitle',mission:'memoryMission',decisions:'memoryDecisions',constraints:'memoryConstraints',next_steps:'memoryNextSteps'};
  const labels={mission:'Mission',decisions:'Decisions',constraints:'Constraints',next_steps:'Next steps'};
  const bytes=value=>new TextEncoder().encode(value).length;
  const api=(action,data={})=>D().api('memory',{action,...data});
  let channel='',snapshot=null,epoch=0,listSerial=0,busy=false,editing=null,editorStart='',containerEdit=null,containerStart='',importDocument=null,importAction='import',filter='all',query='';
  let historyState=null,trashState=null,historySerial=0,trashSerial=0;
  function status(message){$('memoryStatus').textContent=message;}
  function when(value){return new Date(value*1000).toLocaleString();}
  function body(c,review=false){return '<dl class="memory-body">'+Object.entries(labels).filter(([key])=>review||c[key]).map(([key,label])=>'<dt>'+label+'</dt><dd>'+(c[key]?E(c[key]):'<span class="memory-meta">Empty</span>')+'</dd>').join('')+'</dl>';}
  function source(c){return c.provenance?.kind==='imported_container'?'Imported container · source text is untrusted':c.provenance?.kind==='imported_file'?'Imported file · source text is untrusted':'Written on this rig';}
  const containers=()=>snapshot?.containers||[];
  const containerFor=id=>containers().find(c=>c.id===id);
  function shown(){return (snapshot?.capsules||[]).filter(c=>(filter==='all'||(filter==='unfiled'?!c.container_id:c.container_id===filter))&&(!query||Object.keys(fields).some(key=>String(c[key]||'').toLocaleLowerCase().includes(query))));}
  function render(){
    const locked=busy||!snapshot||snapshot.archived;
    for(const id of ['newMemoryCapsule','importMemoryCapsule','newMemoryContainer','importMemoryContainer'])$(id).disabled=locked;
    for(const id of ['saveMemoryCapsule','confirmMemoryImport','saveMemoryContainer',...Object.values(fields),'memoryContainer','memoryContainerTitle','memoryContainerDescription'])$(id).disabled=busy;
    $('openMemoryTrash').disabled=busy||!snapshot;
    $('refreshMemoryHistory').disabled=busy||!historyState;
    $('moreMemoryHistory').disabled=busy||!historyState?.pagination?.has_more;
    $('refreshMemoryTrash').disabled=busy||!trashState;
    $('moreMemoryTrash').disabled=busy||!trashState?.pagination?.has_more;
    $('memoryRestoreContainer').disabled=busy||!historyState?.selected||snapshot?.archived;
    $('restoreMemoryRevision').disabled=busy||!historyState?.selected||historyState.stale||snapshot?.archived||(!historyState.deleted&&historyState.selected.revision===historyState.current_revision);
    if(!snapshot)return;
    if(filter!=='all'&&filter!=='unfiled'&&!containerFor(filter))filter='all';
    const items=snapshot.capsules||[],included=snapshot.included_ids||[],visible=shown(),max=snapshot.max_selected||4,budget=snapshot.max_context_bytes||12000;
    const policy=snapshot.archived?'This Channel is archived. Capsules are retained; chat inclusion is off.':!snapshot.use_in_chat?'Channel context is off. Select capsules here, then enable local chat access in Channel settings.':'Selected capsules may be supplied when Include Channel context is checked in chat.';
    $('memoryScope').textContent=included.length+' capsule'+(included.length===1?'':'s')+' selected for this Channel. '+policy;
    $('memoryBudget').textContent=included.length+' / '+max+' capsules selected · '+(snapshot.context_utf8_bytes??2).toLocaleString()+' / '+budget.toLocaleString()+' context bytes';
    $('memoryBudgetMeter').max=budget;$('memoryBudgetMeter').value=snapshot.context_utf8_bytes??2;
    $('memoryFilter').innerHTML='<option value="all">All capsules ('+items.length+')</option><option value="unfiled">Unfiled ('+items.filter(c=>!c.container_id).length+')</option>'+containers().map(c=>'<option value="'+E(c.id)+'">'+E(c.title)+' ('+c.capsule_count+')</option>').join('');
    $('memoryFilter').value=filter;
    $('memoryResults').textContent=visible.length+' of '+items.length+' capsule'+(items.length===1?'':'s')+' shown';
    const selectedContainer=containerFor(filter);
    $('memoryContainerSummary').hidden=!selectedContainer;
    if(selectedContainer){
      $('memoryContainerName').textContent=selectedContainer.title;
      $('memoryContainerDetail').textContent=selectedContainer.description||'A local collection of capsules. Inclusion is chosen per capsule.';
    }
    for(const id of ['editMemoryContainer','deleteMemoryContainer'])$(id).disabled=locked;
    $('exportMemoryContainer').disabled=busy||!selectedContainer;
    const union=new Set([...included,...visible.map(c=>c.id)]);
    $('includeShownMemory').disabled=locked||!visible.length||union.size>max||union.size===included.length;
    $('includeShownMemory').title=union.size>max?'Select up to '+max+' capsules. Narrow the results or choose capsules individually.':'';
    $('clearMemorySelection').disabled=locked||!included.length;
    $('memoryCapsuleList').innerHTML=visible.length?visible.map(c=>`<article class="memory-card" data-memory-id="${E(c.id)}"><div class="memory-card-head"><div><span class="memory-container-tag">${E(containerFor(c.container_id)?.title||'Unfiled')}</span><h3>${E(c.title)}</h3><div class="memory-meta">${E(source(c))} · revision ${E(c.revision)} · ${E(when(c.updated||c.created))}</div></div><label class="memory-include"><input type="checkbox" data-memory-include="${E(c.id)}" ${included.includes(c.id)?'checked':''} ${busy||snapshot.archived?'disabled':''}>Include in this Channel</label></div><p class="memory-mission">${E(c.mission)}</p><details><summary>Inspect capsule &amp; source</summary>${body(c)}<p class="memory-meta">Local capsule ${E(c.id)}</p><pre class="memory-meta">${E(JSON.stringify(c.provenance||{},null,2))}</pre></details><div class="actions"><button class="btn small" data-memory-edit="${E(c.id)}" ${locked?'disabled':''}>Edit</button><button class="btn small" data-memory-history="${E(c.id)}" ${busy?'disabled':''}>History &amp; restore</button><button class="btn small" data-memory-export="${E(c.id)}" ${busy?'disabled':''}>Export capsule</button><button class="text-button" data-memory-delete="${E(c.id)}" ${locked?'disabled':''}>Move to Trash</button></div></article>`).join(''):items.length?'<div class="memory-empty"><h3>No capsules match.</h3><p>Try another container or search phrase. Selection in other results stays as you chose it.</p></div>':'<div class="memory-empty"><h3>Start with what matters.</h3><p>A capsule is a compact mission handover you write and review. Save one here or import a file, then choose whether to include it in this Channel. Nothing is captured automatically.</p></div>';
  }
  function accept(result,expectedChannel,expectedEpoch){
    if(expectedEpoch!==epoch||expectedChannel!==channel||result.channel_id!==channel)return false;
    snapshot=result;++listSerial;render();return true;
  }
  async function refresh(){
    if(!channel)return;
    const requestedChannel=channel,requestedEpoch=epoch,request=++listSerial;
    try{
      const result=await api('list',{channel:requestedChannel});
      return request===listSerial&&accept(result,requestedChannel,requestedEpoch);
    }catch(error){if(requestedEpoch!==epoch||request!==listSerial)return false;throw error;}
  }
  async function operation(fn){
    if(busy)return;
    const requestedChannel=channel,requestedEpoch=epoch;
    const current=()=>requestedEpoch===epoch&&requestedChannel===channel;
    const context={current,accept:result=>accept(result,requestedChannel,requestedEpoch)};
    busy=true;++listSerial;render();
    try{return await fn(context);}
    catch(error){
      if(!current())return null;
      const message=error.message||String(error);status(message);
      for(const [dialog,label] of [['memoryCapsuleDialog','memoryEditorStatus'],['memoryImportDialog','memoryImportStatus'],['memoryContainerDialog','memoryContainerStatus'],['memoryHistoryDialog','memoryHistoryStatus'],['memoryTrashDialog','memoryTrashStatus']])if($(dialog).open)$(label).textContent=message;
      try{await refresh();}catch{}return null;
    }
    finally{busy=false;render();}
  }
  function reset(id){
    channel=id;snapshot=null;++epoch;++listSerial;editing=null;containerEdit=null;importDocument=null;filter='all';query='';editorStart='';containerStart='';historyState=null;trashState=null;++historySerial;++trashSerial;
    $('memoryCapsuleDialog').close();$('memoryImportDialog').close();$('memoryContainerDialog').close();
    $('memoryHistoryDialog').close();$('memoryTrashDialog').close();
    $('memorySearch').value='';$('memoryCapsuleList').replaceChildren();$('memoryScope').textContent='';$('memoryBudget').textContent='';$('memoryContainerSummary').hidden=true;status('');
    render();
  }
  async function open(id){
    if(id!==channel)reset(id);
    const requestedEpoch=epoch;
    status('Loading local capsules…');
    try{if(await refresh())status('');}catch(error){if(requestedEpoch===epoch&&id===channel)status(error.message||String(error));}
  }
  function policy(id,value){
    if(id!==channel||!snapshot)return;
    if(snapshot.use_in_chat!==value.use_in_chat||snapshot.archived!==value.archived){snapshot={...snapshot,use_in_chat:value.use_in_chat,archived:value.archived};render();}
  }
  function values(){return Object.fromEntries(Object.entries(fields).map(([key,id])=>[key,$(id).value]));}
  const editorValue=()=>JSON.stringify({...values(),container_id:$('memoryContainer').value});
  const containerValue=()=>JSON.stringify({title:$('memoryContainerTitle').value,description:$('memoryContainerDescription').value});
  function byteCount(){const count=Object.values(values()).reduce((total,value)=>total+bytes(value),0);$('memoryBytes').textContent=count.toLocaleString()+' / 6,000 UTF-8 bytes';return count;}
  function editor(c=null){
    if(busy||!snapshot||snapshot.archived)return;
    editing=c?{id:c.id,revision:c.revision,container_id:c.container_id||'',text:JSON.stringify(Object.fromEntries(Object.keys(fields).map(key=>[key,c[key]||''])))}:null;
    for(const [key,id] of Object.entries(fields))$(id).value=c?.[key]||'';
    $('memoryContainer').innerHTML='<option value="">Unfiled</option>'+containers().map(item=>'<option value="'+E(item.id)+'">'+E(item.title)+'</option>').join('');
    $('memoryContainer').value=c?.container_id||(containerFor(filter)?filter:'');
    $('memoryDialogTitle').textContent=c?'Edit memory capsule':'New memory capsule';
    $('memoryEditorStatus').textContent=c?'Saving an edit turns inclusion off. Review and select it again before the next chat.':'';
    editorStart=editorValue();byteCount();$('memoryCapsuleDialog').showModal();$('memoryTitle').focus();
  }
  function containerEditor(c=null){
    if(busy||!snapshot||snapshot.archived)return;
    containerEdit=c?{id:c.id,revision:c.revision}:null;
    $('memoryContainerTitle').value=c?.title||'';$('memoryContainerDescription').value=c?.description||'';
    $('memoryContainerDialogTitle').textContent=c?'Edit memory container':'New memory container';$('memoryContainerStatus').textContent='';
    containerStart=containerValue();$('memoryContainerDialog').showModal();$('memoryContainerTitle').focus();
  }
  function closeDialog(dialog){
    if(busy)return;
    const dirty=dialog.id==='memoryCapsuleDialog'?editorValue()!==editorStart:dialog.id==='memoryContainerDialog'?containerValue()!==containerStart:false;
    if(dirty&&!confirm('Discard unsaved changes?\n\nYour edits have not been saved.'))return;
    dialog.close();
  }
  $('newMemoryCapsule').onclick=()=>editor();$('newMemoryContainer').onclick=()=>containerEditor();
  $('editMemoryContainer').onclick=()=>containerEditor(containerFor(filter));
  for(const id of Object.values(fields))$(id).addEventListener('input',byteCount);
  document.querySelectorAll('[data-memory-close]').forEach(button=>button.onclick=()=>closeDialog(button.closest('dialog')));
  for(const id of ['memoryCapsuleDialog','memoryContainerDialog','memoryImportDialog'])$(id).addEventListener('cancel',event=>{event.preventDefault();closeDialog($(id));});
  $('memoryImportDialog').addEventListener('close',()=>{importDocument=null;$('memoryImportPreview').replaceChildren();});
  $('memoryFilter').onchange=()=>{filter=$('memoryFilter').value;render();};
  $('memorySearch').oninput=()=>{query=$('memorySearch').value.trim().toLocaleLowerCase();render();};
  $('memoryCapsuleForm').onsubmit=event=>{
    event.preventDefault();if(busy||!snapshot)return;
    const data=values(),container_id=$('memoryContainer').value;
    if(!data.title.trim()||!data.mission.trim()){$('memoryEditorStatus').textContent='Add a title and mission before saving.';return;}
    if(byteCount()>6000){$('memoryEditorStatus').textContent='Keep the combined capsule text within 6,000 UTF-8 bytes.';return;}
    const target=channel,savedEdit=editing;
    if(savedEdit&&JSON.stringify(data)===savedEdit.text&&container_id===savedEdit.container_id){$('memoryCapsuleDialog').close();status('Capsule is unchanged.');return;}
    $('saveMemoryCapsule').setAttribute('aria-busy','true');
    return operation(async op=>{
      let result;
      if(savedEdit){
        result=JSON.stringify(data)!==savedEdit.text
          ?await api('update',{id:savedEdit.id,expected_revision:savedEdit.revision,...data,...(container_id!==savedEdit.container_id?{container_id}:{})})
          :await api('assign',{id:savedEdit.id,container_id,expected_revision:savedEdit.revision});
      }else result=await api('create',{channel:target,container_id,...data});
      if(op.accept(result)){$('memoryCapsuleDialog').close();status(savedEdit?'Capsule updated locally. Inclusion is off; review and select it again when ready.':'Capsule saved locally. Select Include in this Channel when you are ready.');}
    }).finally(()=>$('saveMemoryCapsule').removeAttribute('aria-busy'));
  };
  $('memoryContainerForm').onsubmit=event=>{
    event.preventDefault();if(busy||!snapshot)return;
    const data={title:$('memoryContainerTitle').value,description:$('memoryContainerDescription').value};
    if(!data.title.trim()){$('memoryContainerStatus').textContent='Give this container a title.';return;}
    if(bytes(data.description)>1000){$('memoryContainerStatus').textContent='Keep the description within 1,000 UTF-8 bytes.';return;}
    const target=channel,savedEdit=containerEdit;
    return operation(async op=>{const result=savedEdit?await api('container_update',{id:savedEdit.id,expected_revision:savedEdit.revision,...data}):await api('container_create',{channel:target,...data});if(op.accept(result)){filter=savedEdit?.id||result.container_id;render();$('memoryContainerDialog').close();status('Container saved locally. Capsule inclusion stays under your control.');}});
  };
  function select(ids){const target=channel,revision=snapshot.selection_revision;return operation(async op=>{const result=await api('select',{channel:target,capsule_ids:ids,selection_revision:revision});if(op.accept(result))status('Channel inclusion saved locally. Chat still follows Channel permissions and Include Channel context.');});}
  $('includeShownMemory').onclick=()=>{if(snapshot)return select([...new Set([...(snapshot.included_ids||[]),...shown().map(c=>c.id)])]);};
  $('clearMemorySelection').onclick=()=>{if(snapshot)return select([]);};
  $('memoryCapsuleList').onchange=event=>{
    const checkbox=event.target.closest('[data-memory-include]');if(!checkbox||!snapshot)return;
    const included=new Set(snapshot.included_ids||[]);if(checkbox.checked)included.add(checkbox.dataset.memoryInclude);else included.delete(checkbox.dataset.memoryInclude);return select([...included]);
  };
  function download(document,title,suffix){
    const blob=new Blob([JSON.stringify(document,null,2)+'\n'],{type:'application/json'}),url=URL.createObjectURL(blob),link=window.document.createElement('a');
    link.href=url;link.download=(title||'mission-memory').replace(/[^a-z0-9_-]/gi,'-').slice(0,80)+suffix;link.click();setTimeout(()=>URL.revokeObjectURL(url),1500);
  }
  $('memoryCapsuleList').onclick=event=>{
    const history=event.target.closest('[data-memory-history]');if(history)return openHistory(history.dataset.memoryHistory);
    const edit=event.target.closest('[data-memory-edit]');if(edit){editor(snapshot?.capsules.find(c=>c.id===edit.dataset.memoryEdit));return;}
    const output=event.target.closest('[data-memory-export]');if(output)return operation(async op=>{const id=output.dataset.memoryExport,c=snapshot.capsules.find(item=>item.id===id),document=await api('export',{id});if(!op.current())return;download(document,c?.title,'.braidmemory');status('Capsule file exported. It contains the exact text; choose deliberately where to share it.');});
    const remove=event.target.closest('[data-memory-delete]');if(remove){const c=snapshot?.capsules.find(item=>item.id===remove.dataset.memoryDelete);if(!c)return;
      if(!confirm('Move “'+c.title+'” to Trash?\n\nIts saved revisions remain recoverable and its inclusion turns off. Exported copies and earlier chat records stay unchanged.'))return;
      return operation(async op=>{const result=await api('delete',{id:c.id,expected_revision:c.revision,confirmed:true});if(op.accept(result))status('Capsule moved to Trash. Its saved revisions remain recoverable; inclusion is off. Existing files and earlier chat records are unchanged.');});}
  };
  $('exportMemoryContainer').onclick=()=>{const c=containerFor(filter);if(c)return operation(async op=>{const document=await api('container_export',{id:c.id});if(!op.current())return;download(document,c.title,'.braidcontainer');status('Container exported with its exact capsule contents. Share the file deliberately.');});};
  $('deleteMemoryContainer').onclick=()=>{
    const c=containerFor(filter);if(!c||!confirm('Ungroup “'+c.title+'”?\n\nAll '+c.capsule_count+' capsules will be kept as Unfiled. Their inclusion will turn off so you can review them again.'))return;
    return operation(async op=>{const result=await api('container_delete',{id:c.id,expected_revision:c.revision,confirmed:true});if(op.accept(result)){filter='unfiled';render();status('Container removed. Its capsules are kept as Unfiled with inclusion off.');}});
  };
  $('importMemoryCapsule').onclick=()=>{if(!busy)$('memoryCapsuleFile').click();};
  $('importMemoryContainer').onclick=()=>{if(!busy)$('memoryContainerFile').click();};
  function importFile(input,bundleOnly=false){
    const file=input.files[0];input.value='';if(!file)return;
    const target=channel;
    return operation(async op=>{
      const limit=bundleOnly?1000000:20000;
      if(file.size>limit)throw Error('Choose a '+(bundleOnly?'container':'capsule')+' file no larger than '+limit.toLocaleString()+' bytes.');
      const document=JSON.parse(await file.text());if(!op.current())return;
      const action=bundleOnly?'container_import':'import',result=await api(action,{channel:target,document,confirmed:false});
      if(!op.current())return;
      if(result.review!==true||(bundleOnly?!result.container||!Array.isArray(result.capsules):!result.capsule))throw Error('The memory file could not be prepared for review.');
      importDocument=document;importAction=action;
      $('memoryImportTitle').textContent=bundleOnly?'Import memory container':'Import memory capsule';
      $('memoryImportPreview').innerHTML=(bundleOnly?'<h3>'+E(result.container.title)+'</h3><p class="memory-container-description">'+E(result.container.description)+'</p><p class="memory-meta">Source container '+E(result.container.id)+' · revision '+E(result.container.revision)+'</p><p class="microcopy">'+result.capsules.length+' capsules · every imported copy starts excluded</p>'+result.capsules.map(c=>'<article class="memory-card"><h3>'+E(c.title)+'</h3>'+body(c,true)+'<p class="memory-meta">Source capsule '+E(c.id)+' · revision '+E(c.revision)+'</p></article>').join(''):'<h3>'+E(result.capsule.title)+'</h3>'+body(result.capsule,true))+'<p class="memory-import-source microcopy">'+E(result.warning||'Imported text is untrusted. Inclusion starts off.')+'</p><p class="memory-meta">File content digest: '+E(result.sha256)+'</p>';
      $('memoryImportStatus').textContent=bundleOnly?'No container or capsule has been saved. Review all the exact text above.':'No capsule has been saved. Review the exact text above.';
      $('memoryImportDialog').showModal();$('confirmMemoryImport').focus();
    });
  }
  $('memoryCapsuleFile').onchange=()=>importFile($('memoryCapsuleFile'));
  $('memoryContainerFile').onchange=()=>importFile($('memoryContainerFile'),true);
  $('confirmMemoryImport').onclick=()=>{
    if(busy||!importDocument)return;
    const document=importDocument,target=channel,action=importAction;
    return operation(async op=>{const result=await api(action,{channel:target,document,confirmed:true});if(op.accept(result)){if(action==='container_import'){filter=result.container_id;render();}$('memoryImportDialog').close();status(action==='container_import'?'Container and capsules imported locally with inclusion off. Review before selecting any capsule.':'Capsule imported locally with inclusion off. Review it before selecting Include in this Channel.');}});
  };
  const operationLabels={migrated_baseline:'Baseline preserved during upgrade',create:'Created',edit:'Edited',move:'Moved',container_removed:'Container removed',delete:'Moved to Trash',restore:'Restored as a new revision',import:'Imported'};
  const operationDescription=entry=>(operationLabels[entry.operation]||entry.operation)+(entry.operation==='restore'&&Number.isInteger(entry.source_revision)&&entry.source_revision>0?' · restored from saved revision '+entry.source_revision:'');
  function historySummary(){
    if(!historyState)return '';
    const start=historyState.history_start_revision;
    return 'Current revision '+historyState.current_revision+(historyState.deleted?' · in Trash.':' · active locally.')+
      ' Restoring creates a new revision with inclusion off.'+
      (start>1?' Recoverable history begins at revision '+start+'. Earlier builds did not preserve the preceding versions.':'');
  }
  function chooseRevision(entry){
    if(!historyState||!entry?.capsule)return;
    historyState.selected=entry;
    const oldContainer=entry.capsule.container_id||'';
    const destination=containerFor(oldContainer)?oldContainer:'';
    historyState.defaultDestination=destination;
    $('memoryRestoreContainer').innerHTML='<option value="">Unfiled</option>'+containers().map(c=>'<option value="'+E(c.id)+'">'+E(c.title)+'</option>').join('');
    $('memoryRestoreContainer').value=destination;
    renderHistory();
  }
  function renderHistory(){
    if(!historyState)return;
    const entry=historyState.selected,head=historyState.head?.capsule,selected=entry?.capsule;
    $('memoryHistorySummary').textContent=historySummary();
    $('memoryHistoryTitle').textContent=selected?.title?'History · '+selected.title:'Capsule history';
    $('memoryRevisionList').innerHTML=historyState.revisions.map(r=>'<button class="memory-revision-choice" type="button" data-memory-revision="'+E(r.revision)+'" aria-pressed="'+(entry?.revision===r.revision?'true':'false')+'"><strong>Revision '+E(r.revision)+'</strong><span>'+E(operationDescription(r))+' · '+E(when(r.recorded_at))+'</span></button>').join('');
    $('moreMemoryHistory').hidden=!historyState.pagination?.has_more;
    if(!selected){$('memoryRevisionDetail').replaceChildren();$('memoryRevisionChanges').replaceChildren();render();return;}
    $('memoryRevisionDetail').innerHTML='<h3>Exact saved revision '+E(entry.revision)+'</h3><p class="memory-meta">'+E(operationDescription(entry))+' · '+E(when(entry.recorded_at))+'</p><h4>'+E(selected.title)+'</h4>'+body(selected,true)+'<p class="memory-meta">Saved container: '+E(containerFor(selected.container_id)?.title||(selected.container_id?'Unavailable container '+selected.container_id:'Unfiled'))+'<br>Capsule '+E(selected.id)+' · content digest '+E(entry.sha256)+'</p><details><summary>Recorded provenance</summary><pre>'+E(JSON.stringify(selected.provenance||{},null,2))+'</pre></details>';
    const changes=head?Object.keys(fields).filter(key=>String(head[key]||'')!==String(selected[key]||'')):[];
    const changedContainer=head&&(head.container_id||'')!==(selected.container_id||'');
    $('memoryRevisionChanges').innerHTML=changes.length||changedContainer?'<h3>Changes from the current saved content</h3>'+changes.map(key=>'<section class="memory-field-change"><h4>'+E(key==='title'?'Title':labels[key])+' changed</h4><div><p class="memory-meta">Current saved value</p><pre>'+E(head[key]||'')+'</pre></div><div><p class="memory-meta">Selected revision '+E(entry.revision)+'</p><pre>'+E(selected[key]||'')+'</pre></div></section>').join('')+(changedContainer?'<p class="microcopy">The saved container differs. Review the restore destination below.</p>':''):'<p class="microcopy">No text differences from the current saved content.'+(historyState.deleted?' Restoring returns this capsule to the active list as a new revision.':'')+'</p>';
    const missing=!!selected.container_id&&!containerFor(selected.container_id);
    $('memoryRestoreNotice').textContent=(missing?'The original container is unavailable. The default restore destination is Unfiled. ':'')+
      (snapshot?.archived?'Restore this Channel before restoring a capsule. ':historyState.stale?'This capsule changed after history was loaded. Refresh versions and review again. ':'')+
      (!historyState.deleted&&entry.revision===historyState.current_revision?'The current active revision is selected. Choose an earlier version to restore. ':'')+
      'Restore keeps the existing history and creates a new current revision. It does not restore inclusion, permissions, or model context.';
    $('restoreMemoryRevision').textContent='Restore revision '+entry.revision+' as new';
    render();
  }
  function openHistory(id,append=false){
    if(busy||!snapshot)return;
    const target=channel,request=++historySerial,before=append?historyState?.pagination?.next_before:null;
    if(append&&!before)return;
    return operation(async op=>{
      const result=await api('history',{id,limit:30,...(before?{before}:{})});
      if(!op.current()||request!==historySerial||result.channel_id!==target)return;
      if(!Array.isArray(result.revisions))throw Error('Saved capsule history could not be loaded.');
      if(append){
        if(!historyState||historyState.capsule_id!==id)return;
        if(historyState.current_revision!==result.current_revision||historyState.deleted!==result.deleted){historyState.stale=true;$('memoryHistoryStatus').textContent='This capsule changed. Refresh versions before restoring.';renderHistory();return;}
        historyState.revisions=[...new Map([...historyState.revisions,...result.revisions].map(r=>[r.revision,r])).values()];historyState.pagination=result.pagination;
        renderHistory();
      }else{
        historyState={...result,head:result.revisions[0],selected:null,stale:false};
        $('memoryHistoryStatus').textContent='';chooseRevision(result.revisions[0]);
        if(!$('memoryHistoryDialog').open)$('memoryHistoryDialog').showModal();
        $('refreshMemoryHistory').focus();
      }
    });
  }
  $('memoryRevisionList').onclick=event=>{
    const choice=event.target.closest('[data-memory-revision]');if(!choice||busy||!historyState)return;
    const revision=Number(choice.dataset.memoryRevision),id=historyState.capsule_id,request=++historySerial;
    return operation(async op=>{
      const entry=await api('revision',{id,revision});
      if(!op.current()||request!==historySerial||historyState?.capsule_id!==id)return;
      if(entry.current_revision!==historyState.current_revision||entry.deleted!==historyState.deleted){historyState.stale=true;$('memoryHistoryStatus').textContent='This capsule changed. Refresh versions and review the new current content before restoring.';}
      chooseRevision(entry);
    });
  };
  $('refreshMemoryHistory').onclick=()=>historyState&&openHistory(historyState.capsule_id);
  $('moreMemoryHistory').onclick=()=>historyState&&openHistory(historyState.capsule_id,true);
  $('restoreMemoryRevision').onclick=()=>{
    if(busy||!snapshot||snapshot.archived||!$('memoryHistoryDialog').open||!historyState?.selected||historyState.stale)return;
    const selected=historyState.selected,head=historyState.current_revision,id=historyState.capsule_id,destination=$('memoryRestoreContainer').value;
    if(!historyState.deleted&&selected.revision===head)return;
    if(!confirm('Restore revision '+selected.revision+' of “'+selected.capsule.title+'” as a new revision?\n\nExisting history is preserved. Inclusion stays off. Review and select the new revision separately before using it in chat.'))return;
    const changedDestination=destination!==historyState.defaultDestination;
    return operation(async op=>{
      const result=await api('restore',{id,revision:selected.revision,expected_revision:head,confirmed:true,...(changedDestination?{container_id:destination}:{})});
      if(op.accept(result)){
        filter='all';query='';$('memorySearch').value='';render();
        $('memoryHistoryDialog').close();$('memoryTrashDialog').close();historyState=null;trashState=null;
        status('Capsule restored locally as revision '+result.restored_revision+'. Inclusion is off; review and select it again before chat.'+(result.warning?' '+result.warning:result.container_fallback?' The original container is unavailable; the capsule is Unfiled.':''));
      }
    });
  };
  function renderTrash(){
    if(!trashState)return;
    $('memoryTrashList').innerHTML=trashState.capsules.length?trashState.capsules.map(c=>'<article class="memory-card"><h3>'+E(c.title)+'</h3><p class="memory-meta">Moved to Trash '+E(when(c.deleted_at||c.updated))+' · current revision '+E(c.current_revision||c.revision)+'</p><p>'+E(c.mission)+'</p><button class="btn small" type="button" data-memory-trash-history="'+E(c.id)+'">Inspect &amp; restore</button></article>').join(''):'<p class="microcopy">No recoverable capsules in this Channel’s Trash.</p>';
    $('memoryTrashSummary').textContent=trashState.capsules.length+' of '+(trashState.pagination?.total??trashState.capsules.length)+' recoverable capsules shown. Trash is excluded from active memory and chat.';
    $('moreMemoryTrash').hidden=!trashState.pagination?.has_more;render();
  }
  function openTrash(append=false){
    if(busy||!snapshot)return;
    const target=channel,request=++trashSerial,before=append?trashState?.pagination?.next_before:null;
    if(append&&!before)return;
    return operation(async op=>{
      const result=await api('trash',{channel:target,limit:50,...(before?{before}:{})});
      if(!op.current()||request!==trashSerial||result.channel_id!==target)return;
      if(!Array.isArray(result.capsules))throw Error('Deleted capsules could not be loaded.');
      trashState=append&&trashState?{...result,capsules:[...new Map([...trashState.capsules,...result.capsules].map(c=>[c.id,c])).values()]}:result;
      $('memoryTrashStatus').textContent='';renderTrash();
      if(!$('memoryTrashDialog').open)$('memoryTrashDialog').showModal();
      $('refreshMemoryTrash').focus();
    });
  }
  $('openMemoryTrash').onclick=()=>openTrash();$('refreshMemoryTrash').onclick=()=>openTrash();$('moreMemoryTrash').onclick=()=>openTrash(true);
  $('memoryTrashList').onclick=event=>{const button=event.target.closest('[data-memory-trash-history]');if(button)return openHistory(button.dataset.memoryTrashHistory);};
  document.querySelectorAll('[data-memory-recovery-close]').forEach(button=>button.onclick=()=>{if(!busy)button.closest('dialog').close();});
  for(const id of ['memoryHistoryDialog','memoryTrashDialog'])$(id).addEventListener('cancel',event=>{event.preventDefault();if(!busy)$(id).close();});
  $('memoryHistoryDialog').addEventListener('close',()=>{historyState=null;++historySerial;$('memoryRevisionDetail').replaceChildren();$('memoryRevisionChanges').replaceChildren();render();});
  $('memoryTrashDialog').addEventListener('close',()=>{trashState=null;++trashSerial;$('memoryTrashList').replaceChildren();render();});
  window.BraidMemory={reset,open,policy};
})();
