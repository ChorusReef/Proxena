import { SpriteAnimator } from './vendor/animator.js';
import { expressions, idleKey, idleSequences } from './expressions.js';
const sprite = document.querySelector('#sprite');
const canvas = document.querySelector('#talk');
const ctx = canvas.getContext('2d');
const status = document.querySelector('#status');
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const atlas = new Image(); atlas.src = new URL('./assets/moiraine.png', import.meta.url).href;
// Calm the notepad cycle: the original 820 ms loop is too brisk for reading.
const thinkingFrames = [1200,1200,1200,1200,1200,2200].map((duration,column)=>({row:7,column,duration}));
const lookFrames = Array.from({length:16},(_,i)=>({row:9+Math.floor(i/8),column:i%8,duration:300}));
let idleExpression = 'Neutral', idleVariation = null, previewPaused = false;
const animator = new SpriteAnimator(sprite, {atlasUrl: atlas.src, scale:1, reducedMotion: reduced.matches,
  state:idleKey(idleExpression), sequences:{...idleSequences,running:thinkingFrames,'look-around':lookFrames},
  onFrame:frame=>sprite.toggleAttribute('data-wink',frame.wink===true)});
const states = new Set(['idle','think','talk','happy','oops','excited','wave','wait','review','run_left','run_right','look']);
const mapping = {idle:'idle',think:'running',happy:'waving',oops:'failed',excited:'jumping',wave:'waving',wait:'waiting',review:'review',run_left:'running-left',run_right:'running-right',look:'look-around'};
const durations = {happy:700,oops:1220,excited:840,wave:700,wait:1010,review:1030,think:8200,idle:2750,run_left:1060,run_right:1060,look:4800};
let state='idle', timer=0, talkTimer=0, epoch=0, phase=0;
function paintTalk() {
  ctx.clearRect(0,0,192,208);
  // Existing idle pose plus existing open-mouth pixels from jumping frame 2.
  // This browser-only composition never changes the official atlas.
  const still = reduced.matches || previewPaused;
  const bob = still ? 0 : [0,-1,0,1][phase%4];
  ctx.drawImage(atlas,0,0,192,208,0,bob,192,208);
  if (!still && phase%4 !== 0) {
    ctx.save(); ctx.beginPath(); ctx.ellipse(101.5,80+bob,6.5,4.7,0,0,Math.PI*2); ctx.clip();
    const h=phase%4===2?10:7;
    ctx.drawImage(atlas,384+98,832+67,13,10,95,80-h/2+bob,13,h);
    ctx.restore();
  }
  phase++; if(state==='talk'&&!still) talkTimer=setTimeout(paintTalk,[150,100,170,120][phase%4]);
}
function play(command, once=false, reason='') {
  if(!states.has(command)) return;
  clearTimeout(timer); clearTimeout(talkTimer); const token=++epoch; state=command;
  canvas.hidden=command!=='talk'; sprite.hidden=command==='talk';
  status.textContent=command==='think'?(reason==='reasoning'?'Thinking':'Working / pending'):command==='talk'?'Speaking':command==='idle'?'Idle':command[0].toUpperCase()+command.slice(1);
  document.querySelector('#stage').setAttribute('aria-label',`Moiraine, ${command==='idle'?idleExpression:status.textContent}`);
  if(command==='talk') {animator.pause(); phase=0; if(atlas.complete&&atlas.naturalWidth) paintTalk();}
  else {
    if (previewPaused || reduced.matches) animator.pause(); else animator.resume();
    const idle = idleKey(idleExpression,reduced.matches?'still':idleVariation);
    animator.play(command==='idle'?idle:mapping[command],{loop:!once});
  }
  if(once) timer=setTimeout(()=>{if(token===epoch)play('idle');},durations[command]||1000);
}
function selectIdle(name, variation=null) {
  idleExpression = Object.hasOwn(expressions,name) ? name : 'Neutral';
  idleVariation = Number.isInteger(variation) && expressions[idleExpression][variation] ? variation : null;
  if (state==='idle') play('idle');
}
function pausePreview(paused) {
  previewPaused = paused;
  if (paused) {animator.pause();clearTimeout(talkTimer);}
  else if (!reduced.matches) {
    if (state==='talk' && atlas.complete && atlas.naturalWidth) paintTalk();
    else animator.resume();
  }
}
const prefs = (globalThis.browser ?? globalThis.chrome)?.storage;
if (prefs) {
  let receivedChange = false;
  prefs.onChanged.addListener((changes,area)=>{
    if(area==='local' && changes.idleExpression) {
      receivedChange = true;
      selectIdle(changes.idleExpression.newValue);
    }
  });
  prefs.local.get('idleExpression').then(value=>{if(!receivedChange)selectIdle(value.idleExpression);});
}
atlas.addEventListener('load',()=>{if(atlas.naturalWidth!==1536||atlas.naturalHeight!==2288){status.textContent='Atlas size error';return;} if(state==='talk')paintTalk();});
atlas.addEventListener('error',()=>status.textContent='Moiraine image could not load');
reduced.addEventListener('change',()=>{
  animator.setReducedMotion(reduced.matches);
  if (state==='idle') play('idle');
  else if (state==='talk') {
    animator.pause();
    clearTimeout(talkTimer);
    if (atlas.complete && atlas.naturalWidth) paintTalk();
  } else if (previewPaused) animator.pause();
});
addEventListener('message',event=>{
  if(event.source!==parent) return;
  // Only the ChatGPT parent (or the packaged file demo) can drive this frame.
  if(event.origin!=='https://chatgpt.com'&&event.origin!=='null'&&!event.origin.startsWith('moz-extension://'))return;
  const data=event.data;
  if(data?.channel==='moiraine-local'&&data.type==='state'&&states.has(data.state))play(data.state,data.once===true,data.reason);
});
parent.postMessage({channel:'moiraine-local',type:'ready'},'*');
