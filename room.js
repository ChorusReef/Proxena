'use strict';
const $=id=>document.getElementById(id);
const esc=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const glyphs=new Map(Object.entries({square:'▣',cool:'😎',bow:'🙇',demon:'😈',halo:'😇',spark:'✦'}));
const options=(items,v)=>items.map(([key,label])=>'<option value="'+esc(key)+'" '+(key===v?'selected':'')+'>'+esc(label)+'</option>').join('');
const button=(doWhat,html,id='',klass='')=>'<button type="button" class="'+esc(klass)+'" data-do="'+doWhat+'" data-id="'+esc(id)+'">'+html+'</button>';
const label=id=>id==='adjutant'?'Adjutant':id==='user'?'You':room.agents.find(a=>a.id===id)?.name??'Participant';
const members=()=>room.agents.map(a=>[a.id,a.name]);
const last=arr=>arr[arr.length-1];
const message=id=>room.archive.find(m=>m.id===id);
const highlight=(id,copy)=>button('jump',copy,id);
const sectionName=key=>({open:'Open',settled:'Settled',positions:'Positions',disputed:'Disputed',commitments:'Commitments'})[key]||'Note';
let workspace,room,busy=false,playing=false,timer,noticeTimer,effectTimer,shownEffect,queuedStop=false;
const drafts=new Map();
const motion=matchMedia('(prefers-reduced-motion: reduce)');
$('mark').innerHTML=avatar('adjutant');
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));
function note(text,error=false){
  if(error&&$('sheet').open){$('inlineError').hidden=false;$('inlineError').textContent=text;return}
  clearTimeout(noticeTimer);$('notice').hidden=false;$('notice').textContent=text;
  noticeTimer=setTimeout(()=>$('notice').hidden=true,error?7500:4000);
}
function modal(title,html){
  $('inlineError').hidden=true;$('sheetTitle').textContent=title;$('details').innerHTML=html;
  if(!$('sheet').open)$('sheet').showModal();
  $('sheet').scrollTop=0;
}
function stopPlayback(){
  playing=false;clearTimeout(timer);
  if(room)renderTransport();
}
function renderTransport(){
  const b=$('run'), done=workspace.finished;
  const verb=playing?'Pause':room.custom?'Next cue':done?'Replay demo':room.stopped?'Resume demo':'Run demo';
  b.innerHTML=icon(playing?'pause':room.custom?'cue':done?'replay':'play')+verb;
  $('kind').textContent=(room.custom?'Manual scene':'Simulated demo')+(room.stopped?'  /  Stopped':playing?'  /  Playing':'');
  $('suggestion').textContent=room.stopped?'Stopped':'Next · '+room.recommendation;
  for(const n of document.querySelectorAll('.transport button')){
    n.dataset.best=!room.stopped&&n.dataset.do===room.recommendation;
    n.disabled=n.dataset.do==='stop'&&room.stopped||n.dataset.do==='continue'&&done;
    if(n.dataset.do==='continue'){
      n.innerHTML=icon('next')+(room.stopped&&!done?'Resume':'Continue');
      n.title=room.custom?'Prepare the next participant’s Cue':'Advance one scripted contribution';
    }
  }
}
function address(target){
  $('target').value=target;
  if(target==='adjutant')$('private').checked=false;
  $('whisper').hidden=target==='adjutant';
  $('text').placeholder=target==='adjutant'?'Ask Adjutant to continue or summarize…':'Prepare a cue for '+label(target)+'…';
  $('help').textContent=$('private').checked?'Private direction · only this participant’s Cue':
    target==='adjutant'?'Enter to send · Shift + Enter for a new line':'Visible to the room · directed to '+label(target);
  for(const b of $('crew').children)b.setAttribute('aria-pressed',b.dataset.id===target);
}
function renderCrew(change){
  const target=change?'adjutant':$('target').value;
  const crew=[{id:'adjutant',name:'Adjutant',role:'Dot · Conductor'},...room.agents];
  const scroll=$('crew').scrollLeft;
  $('crew').innerHTML=crew.map(a=>button('address',avatar(a.id,a.name)+'<span><b>'+esc(a.name)+'</b><small>'+esc(a.role)+'</small></span>',a.id,'crew')).join('');
  $('crew').scrollLeft=change?0:scroll;
  $('target').innerHTML=options(crew.map(a=>[a.id,a.name]),target);
  address(target||'adjutant');
}
function renderScore(){
  const s=room.score;
  $('version').textContent='Revision '+s.version;
  function block(key,title,body){
    return '<section class="score-block '+key+'"><h3 class="cap">'+title+'</h3>'+body+'</section>';
  }
  let html=block('purpose','Purpose',highlight(s.purposeSource,esc(s.purpose)));
  const pending=room.archive.filter(m=>m.status==='proposed');
  if(pending.length)html+=block('cue','Pending review',pending.map(m=>highlight(m.id,'<b>'+esc(label(m.sender))+'</b> · '+esc(m.delta[0]?.text))).join(''));
  for(const key of ['settled','positions','disputed','open','commitments']){
    const items=s[key];
    if(key==='commitments'&&!items.length)continue;
    const content=items.map(it=>highlight(it.source,'<b>'+esc(label(it.sender))+'</b> · '+esc(it.text))).join('');
    html+=block(content?key:'',sectionName(key),content||'<div class="empty">'+(key==='settled'?'No decisions yet':'—')+'</div>');
  }
  $('scoreBody').innerHTML=html+block('cue','Next cue',highlight(s.nextSource,esc(s.next)));
  $('register').innerHTML=icon('pulse')+'PROXENA<span>'+room.affects.reduce((sum,a)=>sum+a.strength,0)+' / 25</span>'+icon('arrow');
}
function fx(m){
  const glyph=glyphs.get(m.effect);
  if(!glyph||shownEffect!==m.id||workspace.effects==='off')return '';
  return '<span class="fx '+esc(m.effect)+'" role="img" aria-label="'+esc(m.effect)+'">'+(costume(m.effect)||glyph)+'</span>';
}
function renderArchive(scroll){
  const feed=$('archive'), top=feed.scrollTop, nav=$('rail'), navTop=nav.scrollTop;
  const markers=[];
  const trials=new Map(room.auditions.map(t=>[t.artifactSource,t]));
  feed.innerHTML=room.archive.map((m,i)=>{
    const person=label(m.sender), privateMsg=!m.audience.includes('public'), worker=!!m.cueId;
    const trial=trials.get(m.id);
    const where=privateMsg?'Private':m.correctedByUser?'Corrected':m.status==='proposed'?'Proposed':m.delta?.some(d=>d.section==='disputed')?'Dispute':m.effect==='halo'?'Clarification':'';
    const markerText='#'+(i+1)+' · '+person+' · '+where+' '+m.content.slice(0,70);
    markers.push('<button data-do="jump" data-id="'+esc(m.id)+'" class="'+(privateMsg?'private':where==='Dispute'?'dispute':where||!worker?'important':'')+'" aria-label="'+esc(markerText)+'" title="'+esc(markerText)+'"></button>');
    let meta=worker?button('correct',esc(m.mask)+(m.correctedByUser?' ✓':''),m.id,'mask '+m.stance)+'<span class="meta stance">'+esc(m.stance)+'</span>':'';
    if(m.floor.length)meta+='<span class="meta">→ '+esc(label(m.floor[0]))+'</span>';
    if(privateMsg)meta+='<span class="badge">'+icon('lock')+'Private</span>';
    if(trial)meta+='<span class="badge">'+esc(trial.form)+'</span><span class="meta">Local audition</span>';
    if(m.provenance==='manual'||m.provenance==='simulated')meta+='<span class="meta">'+(m.provenance==='manual'?'Manual':'Simulated')+'</span>';
    let decision='';
    if(m.status==='proposed'){
      decision='<div class="proposal"><b>Proposed Score change</b>'+m.delta.map(d=>'<div>'+esc(sectionName(d.section))+' · '+esc(d.text)+'</div>').join('')+
       button('accept','Accept',m.id,'primary')+button('reject','Decline',m.id)+'</div>';
    }else if(m.status==='rejected')decision='<div class="small">Proposal declined</div>';
    return '<article class="entry'+(trial?' audition':'')+'" tabindex="-1" data-ref="'+esc(m.id)+'"><div class="portrait">'+avatar(m.sender,person)+fx(m)+'</div><div class="words"><div class="byline"><strong>'+esc(person)+'</strong>'+meta+
      button(trial?'review':'info',icon('cuecard')+(trial?'Review audition':worker?'Cue':'Details'),m.id,'more')+'</div><p>'+esc(m.content)+'</p>'+decision+'</div></article>';
  }).join('');
  nav.innerHTML=markers.join('');
  feed.scrollTop=scroll?feed.scrollHeight:top;
  nav.scrollTop=scroll?nav.scrollHeight:navTop;
  const pending=room.cues.filter(c=>c.status==='prepared');
  if(pending.length){
    const c=last(pending);
    $('help').innerHTML=button('inspect','Cue ready for '+esc(label(c.target))+' →',c.id);
  }
}
function jump(id){
  $('sheet').close();closeScore();
  const entry=Array.from($('archive').children).find(el=>el.dataset.ref===id);
  if(!entry)return;
  for(const b of $('rail').children)b.setAttribute('aria-current',b.dataset.id===id);
  entry.scrollIntoView({block:'center'});entry.focus({preventScroll:true});entry.classList.add('highlight');
  setTimeout(()=>entry.classList.remove('highlight'),1800);
}
function render(data,action,fields){
  const changed=!room||data.mode!==workspace.mode||['restore','stage','reset','undo'].includes(action);
  const prior=room?.archive.length||0;
  if(action==='mode')drafts.set(workspace.mode,{text:$('text').value,target:$('target').value,private:$('private').checked});
  if(action==='restore'||action==='undo')drafts.clear();
  if(action==='stage'||action==='reset')drafts.delete(data.mode);
  workspace=data;room=data.room;
  document.body.classList.toggle('motion',data.effects==='system'&&!motion.matches);
  $('saved').textContent=data.saved?'Saved locally':'Local preview';
  $('title').textContent=room.title;
  for(const b of $('modes').children)b.setAttribute('aria-pressed',b.dataset.mode===data.mode);
  const recent=room.archive.slice(changed?0:prior).filter(m=>m.cueId);
  if(changed||recent.length||['effects','correct','stop'].includes(action)){
    clearTimeout(effectTimer);shownEffect=action==='stop'?null:action==='correct'?fields.id:last(recent)?.id;
    effectTimer=setTimeout(()=>{shownEffect=null;document.querySelectorAll('.fx').forEach(el=>el.remove())},3800);
  }
  if(changed){$('text').value='';$('text').style.height='';$('scoreBody').scrollTop=0}
  renderTransport();renderCrew(changed);
  const draft=changed&&drafts.get(data.mode);
  if(draft?.text){
    $('text').value=draft.text;$('private').checked=draft.private;address(draft.target);
    $('text').style.height=$('text').scrollHeight+'px';
  }
  renderScore();renderArchive(changed?data.saved:room.archive.length>prior);
  if(changed&&!data.saved){$('archive').scrollTop=0;$('rail').scrollTop=0}
}
async function request(cmd){
  const res=await fetch('/api/room',cmd?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...cmd,revision:workspace.revision})}:{});
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'Could not save this change.');
  return data;
}
async function act(action,fields={}){
  if(busy){if(action==='stop')queuedStop=true;return false}
  busy=true;
  try{
    const before=room?.events.length||0;
    const data=await request(action?{action,...fields}:null);
    render(data,action,fields);
    if(['manual','restore','stage','undo','reset','correct','accept','reject','release','load','message'].includes(action))$('sheet').close();
    if(['manual','continue','message'].includes(action)){
      const events=room.events.slice(before);
      const review=events.find(e=>e.type==='audition_review_requested');
      if(review)await reviewAudition(review.source);
      else if(events.some(e=>e.type==='no_opening'))note('No live opening. Try an active room with an unresolved affect.');
      else if(events.some(e=>e.type==='no_audition'))note('No audition in this room yet.');
      else if(events.some(e=>e.type==='no_delta'))note('No new contribution. Exchange stopped.');
      else if(events.some(e=>e.type==='exchange_stopped'))note('Exchange stopped.');
      else if(action==='message'&&events.some(e=>e.type==='cue_created'))note('Cue prepared locally. No provider was contacted.');
    }
    return true;
  }catch(e){stopPlayback();note(e.message,true);return false}
  finally{busy=false;if(queuedStop){queuedStop=false;await act('stop')}}
}
async function advance(){
  if(room.stopped){if(!await act('load')||room.stopped)return false}
  return act('continue');
}
async function play(){
  if(playing){stopPlayback();return}
  if(room.custom){if(await advance())inspect(last(room.cues));return}
  if(workspace.finished&&!await act('reset'))return;
  playing=true;renderTransport();
  async function step(){
    if(!playing)return;
    if(!await advance()||!playing||room.stopped){stopPlayback();return}
    timer=setTimeout(step,2350);
  }
  await step();
}
const dl=items=>'<dl>'+items.filter(([,v])=>v!=null&&v!=='').map(([key,v])=>'<dt>'+esc(key)+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl>';
function inspect(c,m){
  if(!m&&c)m=room.archive.find(x=>x.cueId===c.id);
  let html='';
  if(m){
    html+=dl([['Source',label(m.sender)+' · '+m.provenance+' · '+new Date(m.timestamp).toLocaleString()],['Audience',m.audience.includes('public')?'Room':m.audience.map(label).join(', ')],['Floor',m.floor.map(label).join(', ')],['Expectation',m.expectation],['Authority',m.authority],['Stance',m.stance],['Mask',m.mask],['Editorial effect',m.effect],['Recommendation',m.next],['Score change',m.status],...(m.delta||[]).map(d=>[sectionName(d.section),d.text]),...(m.withdrawn||[]).map(d=>['Withdrawn',d.text])]);
    if(m.cueId)html+='<div class="row">'+button('correct','Correct mask or effect',m.id)+'</div>';
    if(m.sourceRefs?.length)html+=sources(m.sourceRefs);
  }
  if(c){
    const points=Object.values(c.relevantScore).flat().map(x=>label(x.sender)+' · '+x.text);
    html+='<h3>Cue for '+esc(label(c.target))+'</h3>'+dl([['Objective',c.objective],['Role',c.role],['Posture',c.posture],['Directions',c.directives.join('\n')],['Expected',c.expectedDelta],['Status',c.status],['Relevant Score',points.join('\n')||'Independent of other replies.'],['Private knowledge',c.privateContext],['Private directions',c.privateNotes.join('\n')]])+
      sources(c.sourceRefs)+'<p class="small">Local session · '+esc(c.sessionId)+'</p>';
    if(c.status==='prepared')html+='<div class="row">'+button('answer','Enter manual reply',c.id,'primary')+'</div>';
  }
  modal(m?'Contribution details':'Cue inspector',html);
}
function sources(ids){
  return '<h3>Sources</h3>'+ids.map(id=>{const m=message(id);return m?highlight(id,esc(label(m.sender)+' · '+m.content.slice(0,80))):''}).join(' ');
}
function tryAudition(){
  const examples={roundtable:'a lighter way to ask the Heartpan question',roleplay:'a quiet line for the scene',panel:'a short song about the missing ballots'};
  modal('Affective Form Audition','<form id="auditionForm" class="stack">'+
    '<p>Adjutant sketches three ways to shift the tone and writes one. This local experiment uses templates. Automatic triggering is off.</p>'+
    '<label>Dot, audition…<textarea name="prompt" rows="2" maxlength="1000" required>'+esc(examples[room.mode])+'</textarea></label>'+
    '<p class="small">Your next message in this room records one response to this piece. Use Review audition to see the sketches and the outcome.</p>'+
    '<button class="primary">Run audition</button></form>');
  const f=$('auditionForm');
  f.onsubmit=e=>{
    e.preventDefault();
    act('message',{target:'adjutant',text:'Dot, audition '+f.elements.prompt.value.trim()});
  };
}
async function reviewAudition(source){
  try{
    const res=await fetch('/api/room/audition?source='+encodeURIComponent(source));
    const {trial:t,episode,error}=await res.json();
    if(!res.ok)throw Error(error);
    const sketches=t.sketches.map((s,i)=>{
      const v=s.scores, chosen=i===t.winner;
      return '<div class="sketch'+(chosen?' chosen':'')+'"><b>'+esc(s.form)+(chosen?' · Selected':'')+'</b><p>'+esc(s.sketch)+'</p>'+
        '<p class="small">'+esc(['Form '+v.form,'Movement '+v.movement,'Ease '+v.burden,'Novelty '+v.novelty,'Fit '+v.fit].join(' · '))+'</p></div>';
    }).join('');
    modal('Audition review','<p>'+esc(t.intent)+'</p><p class="small">'+esc(t.anchor)+'</p>'+
      dl([['Listening pass',t.listening],['Next response',episode?episode.outcome+' · local estimate for this piece':'Waiting for your next message in this room.']])+
      '<h3>Three sketches</h3><p class="small">Local estimates out of five. Higher ease means less effort for the reader. Fit and emotional movement carry the most weight.</p>'+
      sketches+'<div class="row">'+highlight(t.source,'Original request')+highlight(t.artifactSource,'Selected piece')+'</div>');
  }catch(e){note(e.message,true)}
}
function backstage(){
  const controls='<label>Visual effects<select id="effects">'+options([['system','Follow system setting'],['reduced','Reduced motion'],['off','Off']],workspace.effects)+'</select></label>';
  modal('Backstage','<div class="stack">'+controls+
    '<p>Dot is the intended conductor. This rehearsal runs locally without a connection to Dot, ChatGPT or your other apps. Messages cannot authorize external actions.</p>'+
    '<p class="small">Try “Dot, load the crew”, “continue”, “what did we decide?” or “stop”. A free-form message prepares a Cue. Select any mask to correct it.</p></div>'+
    '<h3>Workspace</h3><p class="small">Changes save on this computer. Your file includes all three rooms and their private directions. Restore replaces the rooms and keeps one local checkpoint.</p>'+
    '<div class="row"><a href="/api/room/export" class="btn" download>Save a copy</a>'+button('pick','Restore file')+(workspace.checkpoint?button('undo','Undo last replacement'):'')+'</div>'+
    '<div class="row">'+button('reset','Restart this demo')+button('load','Load the crew')+button('activity','Activity & Cues')+'</div>'+
    '<h3>Classic Conductor</h3><p class="small">Stage a copy of your current cast and their private context in Roleplay for manual replies. This replaces the Roleplay room and leaves your original scene and canon intact.</p>'+
    '<div class="row"><a href="/" class="btn">Classic editor</a>'+button('stage','Stage current scene')+'</div>');
}
function manual(cue){
  let who=$('target').value;
  const waiting=room.cues.filter(c=>c.status==='prepared');
  if(who==='adjutant'&&!cue)cue=last(waiting);
  if(who==='adjutant')who=cue?.target||room.agents[0].id;
  const priv=cue?!cue.audience.includes('public'):$('private').checked;
  const target=cue?.target||who;
  if(!cue)cue=last(waiting.filter(c=>c.target===target&&c.audience.includes('public')===!priv));
  modal('Add a manual reply','<form id="manualForm" class="stack">'+(cue?'<p class="small">Cue · '+esc(cue.objective)+'</p>':'')+
   '<label>Speaker<select name="target">'+options(members(),target)+'</select></label>'+
   '<label>Reply, or PASS to stop<textarea name="text" rows="4" maxlength="12000" required></textarea></label>'+
   '<label><input type="checkbox" name="private" '+(priv?'checked':'')+'> Private · exclude from Score</label>'+
   '<label>Stance<select name="stance">'+options(['build','challenge','question','synthesize','divert'].map(x=>[x,x]))+'</select></label>'+
   '<label>Temporary mask<input name="mask" maxlength="40" placeholder="Contributor"></label>'+
   '<div id="proposalFields"><label>Propose a change to<select name="section">'+options(['positions','open','disputed','settled','commitments'].map(k=>[k,sectionName(k)]))+'</select></label>'+
   '<label>Short proposal<input name="summary" maxlength="300" placeholder="Defaults to the first line of the reply"></label></div>'+
   '<button class="primary">Add reply</button></form>');
  const f=$('manualForm');
  if(cue){f.elements.target.disabled=true;f.elements.private.disabled=true}
  function privacy(){$('proposalFields').hidden=f.elements.private.checked}
  f.elements.private.onchange=privacy;privacy();f.elements.text.focus();
  f.onsubmit=e=>{e.preventDefault();act('manual',{...Object.fromEntries(new FormData(f)),cueId:cue?.id,target:f.elements.target.value,private:f.elements.private.checked})};
}
function correct(m){
  modal('Correct the portrayal','<p class="small">Adjutant’s interpretation applies to this contribution only. The reply and its Score stay intact.</p>'+
   '<p>'+esc(m.content)+'</p><form class="stack" id="editForm"><label>Temporary mask<input name="mask" required maxlength="40" value="'+esc(m.mask)+'"></label>'+
   '<label>Visual effect<select name="effect">'+options(['none',...glyphs.keys()].map(k=>[k,k]),m.effect)+'</select></label>'+
   '<button class="primary">Save correction</button></form>');
  const form=$('editForm');form.elements.mask.select();
  form.onsubmit=e=>{e.preventDefault();act('correct',{id:m.id,...Object.fromEntries(new FormData(form))})};
}
function showRegister(){
  modal('Executive register','<p>Adjutant keeps the outstanding significance for this room. Each affect can use up to ten of the shared 25 points.</p>'+
    (room.affects.map(a=>'<h3>'+esc(a.label)+' · '+esc(a.strength)+'</h3><p>'+esc(a.reason)+'</p><div class="row">'+highlight(a.source,'View source')+button('release','Mark resolved',a.label)+'</div>').join('')||'<p class="small">Nothing outstanding.</p>')+
    '<p class="small">This local rehearsal uses scripted significance proposals. No external register is connected.</p>');
}
function activity(){
  const events=room.events.slice(-60).reverse();
  modal('Activity & Cues','<h3>Prepared and past Cues</h3>'+room.cues.slice().reverse().map(c=>button('inspect',esc(label(c.target)+' · '+c.status),c.id)).join(' ')+
    '<h3>Recent activity</h3>'+events.map(e=>{
      const text=esc([e.type.replaceAll('_',' '),e.label||e.reason||e.issue,e.target&&label(e.target)].filter(Boolean).join(' · '));
      return e.source?'<p>'+highlight(e.source,text)+'</p>':'<p class="small">'+text+'</p>'
    }).join('')+(events.length?'':'<p>No changes yet.</p>'));
}
function closeScore(){$('score').classList.remove('open');$('score').removeAttribute('role');$('score').removeAttribute('aria-modal');$('crew').inert=false;document.querySelector('.room').inert=false}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('sheet').open&&$('score').classList.contains('open')){closeScore();document.querySelector('[data-do=score]').focus()}});
matchMedia('(max-width:930px)').addEventListener('change',closeScore);
motion.addEventListener('change',()=>document.body.classList.toggle('motion',workspace?.effects==='system'&&!motion.matches));
$('private').onchange=$('target').onchange=()=>{stopPlayback();address($('target').value)};
$('text').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('compose').requestSubmit()}};
$('text').oninput=()=>{stopPlayback();$('text').style.height='auto';$('text').style.height=$('text').scrollHeight+'px'};
$('compose').onsubmit=async e=>{
  e.preventDefault();stopPlayback();
  const text=$('text').value.trim(),target=$('target').value,priv=$('private').checked;
  if(!text)return $('text').focus();
  if(await act('message',{text,target,private:priv})){
    if($('text').value.trim()===text){$('text').value='';$('text').style.height=''}
    $('text').focus();
  }
};
$('restoreFile').onchange=async e=>{
  const file=e.target.files[0];e.target.value='';if(!file)return;
  try{
    if(file.size>32*1024*1024)throw Error('Choose a workspace under 32 MB.');
    const saved=JSON.parse(await file.text());
    if(await act('restore',{workspace:saved}))note('Workspace restored.');
  }catch{note('Choose a valid Adjutant .polycond.json file.',true)}
};
document.addEventListener('change',async e=>{
  if(e.target.id==='effects'&&await act('effects',{effects:e.target.value}))$('sheet').close();
});
document.addEventListener('click',async e=>{
  const b=e.target.closest('button[data-do]');
  if(!b||!room)return;
  const what=b.dataset.do,id=b.dataset.id;
  if(what==='run'){if(!busy||playing)await play();return}
  stopPlayback();
  switch(what){
    case 'address':address(id);$('text').focus();break;
    case 'mode':if(workspace.mode!==b.dataset.mode){closeScore();await act('mode',{mode:b.dataset.mode})}break;
    case 'backstage':backstage();break;
    case 'register':showRegister();break;
    case 'close':$('sheet').close();break;
    case 'jump':jump(id);break;
    case 'score':$('score').classList.add('open');$('score').setAttribute('role','dialog');$('score').setAttribute('aria-modal','true');$('crew').inert=true;document.querySelector('.room').inert=true;document.querySelector('[data-do=closeScore]').focus();break;
    case 'closeScore':closeScore();document.querySelector('[data-do=score]').focus();break;
    case 'correct':correct(message(id));break;
    case 'manual':manual();break;
    case 'audition':tryAudition();break;
    case 'review':await reviewAudition(id);break;
    case 'answer':manual(room.cues.find(x=>x.id===id));break;
    case 'inspect':inspect(room.cues.find(x=>x.id===id));break;
    case 'info':{const m=message(id);inspect(room.cues.find(x=>x.id===m.cueId),m);break}
    case 'cue':{
      const target=$('target').value;
      const text=$('text').value.trim();
      if(await act('cue',{target:target==='adjutant'?null:target,text,private:$('private').checked})){
        if($('text').value.trim()===text){$('text').value='';$('text').style.height=''}
        inspect(last(room.cues));
      }
      break;
    }
    case 'activity':activity();break;
    case 'continue':if(await advance()&&room.custom)inspect(last(room.cues));break;
    case 'accept':case 'reject':if(await act(what,{id}))note(what==='accept'?'Score updated.':'Proposal declined.');break;
    case 'release':await act('release',{label:id,reason:'resolved_by_event'});break;
    case 'pick':$('restoreFile').click();break;
    case 'reset':case 'undo':case 'stage':case 'load':case 'stop':case 'synthesize':await act(what);break;
  }
});
act().then(ok=>{if(!ok)$('title').textContent='Could not open the room. Your files have been left in place.'});
