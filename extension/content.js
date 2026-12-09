(() => {
  'use strict';
  const api = globalThis.browser ?? (globalThis.chrome?.runtime?.id ? globalThis.chrome : null);
  const demo = location.protocol === 'file:' && document.documentElement.dataset.moiraineDemo === 'true';
  const installed = Symbol.for('moiraine.chatgpt.content');
  if ((!api && !demo) || globalThis[installed]) return;
  globalThis[installed] = true;

  const stop = 'button[data-testid="stop-button"],button[aria-label="Stop generating"],button[aria-label="Stop streaming"]';
  const answer = '[data-chatgpt-search-unit-key$=":assistant"],[data-message-author-role="assistant"]';
  const thinking = '[data-testid="reasoning-status"],[aria-label="Thinking"],[aria-label="Reasoning"]';
  const visible = element => element.getClientRects().length > 0 &&
    !element.closest('[hidden],[aria-hidden="true"]') && getComputedStyle(element).visibility !== 'hidden';
  const showing = selector => Array.from(document.querySelectorAll(selector)).some(visible);
  const frame = document.createElement('iframe');
  frame.id = 'moiraine-local-companion';
  frame.title = 'Moiraine companion';
  frame.src = demo ? 'companion.html' : api.runtime.getURL('companion.html');
  Object.assign(frame.style, {
    position:'fixed', top:'50%', width:'192px', height:'208px', border:'0', background:'transparent',
    zIndex:'2147483646', pointerEvents:'none', colorScheme:'normal'
  });
  const target = demo ? '*' : new URL(frame.src).protocol + '//' + new URL(frame.src).host;
  const settings = {enabled:true, scale:1, position:'right'};
  function layout() {
    const left = settings.position === 'left';
    frame.style.display = settings.enabled === false ? 'none' : 'block';
    frame.style.left = left ? '18px' : 'auto';
    frame.style.right = left ? 'auto' : '18px';
    frame.style.transformOrigin = left ? 'left center' : 'right center';
    frame.style.transform = 'translateY(-50%) scale(' + Math.max(.6,Math.min(1.5,Number(settings.scale)||1)) + ')';
  }
  let ready = false, previousAnswer = null, speaking = false, sent = '', timer = 0;
  function update() {
    timer = 0;
    if (!frame.isConnected) {
      ready = false;
      document.documentElement.append(frame);
    }
    const generating = showing(stop);
    const streaming = showing('[data-is-streaming="true"]');
    const latest = Array.from(document.querySelectorAll(answer)).filter(visible).at(-1);
    if (!generating && !streaming) speaking = false;
    else if (streaming || (latest && latest !== previousAnswer)) speaking = true;
    previousAnswer = latest;
    const state = speaking ? 'talk' : generating ? 'think' : 'idle';
    const reason = state === 'think' && showing(thinking) ? 'reasoning' : '';
    if (ready && sent !== state + reason) {
      sent = state + reason;
      frame.contentWindow.postMessage({channel:'moiraine-local',type:'state',state,reason}, target);
    }
  }
  window.addEventListener('message', event => {
    if (event.source !== frame.contentWindow || event.data?.channel !== 'moiraine-local' || event.data.type !== 'ready') return;
    ready = true;
    sent = '';
    update();
  });
  layout();
  update();
  new MutationObserver(() => {
    if (!timer) timer = setTimeout(update, 60);
  }).observe(document.documentElement, {subtree:true, childList:true, attributes:true,
    attributeFilter:['data-testid','data-is-streaming','aria-label','aria-hidden','hidden','data-message-author-role','data-chatgpt-search-unit-key']});
  if (api) {
    const keys = Object.keys(settings);
    api.storage.local.get(keys).then(values => { Object.assign(settings, values); layout(); });
    api.storage.onChanged.addListener((changes, area) => {
      if (area !== 'local') return;
      for (const key of keys) if (key in changes) settings[key] = changes[key].newValue;
      layout();
    });
  }
})();
