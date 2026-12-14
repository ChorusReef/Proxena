// Hand-drawn local portraits for the scripted ensemble. A mask belongs to a turn.
const icons={
  round:'M19 12c0 2.8-3.1 5-7 5s-7-2.2-7-5 3.1-5 7-5 7 2.2 7 5ZM2 11v2m20-2v2M10 3h4m0 18h-4',
  role:'M3 5q5 1 10-2v8q0 5-5 7-5-2-5-7ZM6 9h1m2 0h1m-4 3q2 2 4 0m6-5q3 1 5 0v8q0 5-5 6l-3-2m3-7h1m-2 5 2-1 1 1',
  panel:'M3 20v-9h4v9zm7 0V4h4v16zm7 0V8h4v12z',
  gear:'m10 2-.7 2.5-2 .9L5 4.3 2.6 8l1.8 1.8v4.4L2.6 16 5 19.7l2.3-1.1 2 .9L10 22h4l.7-2.5 2-.9 2.3 1.1 2.4-3.7-1.8-1.8V9.8L21.4 8 19 4.3l-2.3 1.1-2-.9L14 2ZM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0Z',
  play:'M6 4v16l13-8z',pause:'M7 5v14m10-14v14',next:'M4 5v14l11-7ZM19 5v14',
  cue:'M4 20V4l16 5-16 5',merge:'M3 5h3c5 0 5 7 10 7h5m-18 7h3c5 0 5-7 10-7m1-4 4 4-4 4',
  stop:'M6 6h12v12H6Z',send:'M4 12h16m-7-7 7 7-7 7',
  edit:'M4 16 16 4l4 4L8 20H4ZM13 7l4 4',
  book:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1Zm0 0v14',
  close:'M5 5l14 14M5 19 19 5',check:'m4 13 5 5L20 6',
  pulse:'M2 12h5l3-8 4 16 3-8h5',pin:'M4 12h16m-8-8v16',
  arrow:'M9 5l7 7-7 7',lock:'M5 10h14v11H5ZM8 10V7a4 4 0 118 0v3',
  replay:'M4 4v6h6M5 9a8 8 0 1 1 0 7',
  cuecard:'M4 4h16v16H4ZM8 9h8m-8 5h5',star:'m12 2 2.8 7.2L22 12l-7.2 2.8L12 22l-2.8-7.2L2 12l7.2-2.8Z'
};
function icon(name) {
  return '<svg viewBox="0 0 24 24" aria-hidden="true" class="ico" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[name]+'"/></svg>';
}
// Temporary turn overlays keep the participant's face recognizable.
function costume(effect){
  const art={
    demon:'<path fill="#e65065" stroke="#732448" d="M12 13Q1 10 6-7Q10 3 21 4ZM44 4Q54 3 58-7Q63 10 52 13Z"/><path stroke="#922e50" stroke-width="4" d="M53 62 63 23m-9-3-1 6q-2 7 8 9t11-4l2-6m-23-4 4-5 2 6m3 0 4-6 2 7m5 2 4-6 2 7"/>',
    halo:'<ellipse cx="32" cy="2" rx="21" ry="6" stroke="#a66008" stroke-width="7"/><ellipse cx="32" cy="2" rx="21" ry="6" stroke="#ffdc5a" stroke-width="4"/><path fill="#ffef99" stroke="#ba8006" d="m55 11 2-7 2 7 6 2-6 2-2 7-2-7-6-2Z"/>',
    bow:'<path stroke="#37669e" stroke-width="3" d="m47 4 6-8m0 13 9-4m-7 11 9 1"/><path fill="#6b8fe4" stroke="#284590" d="M36 53q10 1 16-5-1 14-18 14Z"/>',
    cool:'<path stroke="white" stroke-width="3" d="m13 30 6-1m18 0h8"/><path fill="#ffdc72" stroke="#916100" d="m51 10 2-9 2 9 8 2-8 2-2 9-2-9-8-2Z"/>',
    square:'<rect x="1" y="1" width="62" height="62" stroke="#6451b5" stroke-width="4" rx="5"/>'
  }[effect];
  return art?'<svg aria-hidden="true" viewBox="0 0 64 64" fill="none" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">'+art+'</svg>':'';
}
const faces=new Map(Object.entries({
  adjutant:['#e1d8ff',`<path fill="#493078" d="M10 32Q3 21 9 6q6 11 15 10h16Q50 16 55 6q6 15-1 26"/><path fill="#8d65dc" d="M15 27Q16 12 33 14q17 0 18 15l8-3q-1 10-8 13-4 15-19 16-15-1-19-16-7-3-8-13Z"/><path fill="#ffdfbb" d="M16 33q2-11 16-4 14-8 17 4l-2 10q-14 17-29 0Z"/><path d="m20 32 6 2m12-1 6-3M26 43q6 5 13-2" fill="none"/><path fill="white" d="m35 44 3 4 1-6Z"/><circle cx="24" cy="36" r="1.6"/><circle cx="40" cy="35" r="1.6"/><path fill="#ffe790" d="m30 16 2-6 2 6 5 2-5 2-2 5-2-5-5-2Z"/>`],
  claude:['#ffe5cf',`<path fill="#d97442" d="M7 40 9 11l15 9q8-3 16 0l15-9 2 29-25 18Z"/><path fill="#fff4d4" d="M9 35q15-3 23 8 8-11 23-8L32 56Z"/><rect fill="#fff" x="12" y="26" width="16" height="13" rx="4"/><rect fill="#fff" x="36" y="26" width="16" height="13" rx="4"/><path d="M28 31h8m-19 1h5m20 0h5m-18 12h6l-3 3Z"/>`],
  grok:['#c1e9ec',`<path fill="#5ab3bb" d="M9 53q-2-27 6-31 9-6 14-14l2 7 12-8-1 9 11-1-3 8q7 7 6 28l-9-3-7 6-8-5-7 5-8-5Z"/><path d="M8 25h48l-4 13-14 1-6-10-6 10-14-1Z"/><path stroke="#fff" d="m20 29-4 5m30-5-4 5"/><path fill="none" d="m29 43 6 1 5-3"/>`],
  deepseek:['#d3e3ff',`<path fill="#5786e2" d="M9 38Q8 17 26 16q15-1 19 13 3 7 5 6l-1-11 7 4 5-3-2 11q-9 22-33 17Q11 51 9 38Z"/><path fill="#fffcf0" d="M9 38q15 8 33 2-7 17-24 10Z"/><circle cx="30" cy="32" r="2"/><path fill="none" d="M21 11q-5-8-9-3m14 3q3-8 8-6m-6 35q3 6 10 4"/>`],
  gpt56:['#c3ebda',`<path fill="#3a9c80" d="M13 23q-7-14 4-14 9 1 8 11h13Q39 7 48 9q10 4 3 15l5 13q0 18-24 18T8 37Z"/><rect x="13" y="24" width="38" height="24" rx="11" fill="#effee9"/><path d="M21 32v5m22-5v5m-14 2 3 2 4-2" fill="none"/><path fill="#fff5b7" d="m32 5 3 7-3 7-3-7Z"/>`],
  gemini:['#e2d9ff',`<path fill="#9e83e6" d="M32 3Q38 26 60 32 37 39 32 60 26 39 4 32 27 26 32 3Z"/><path d="M25 30v4m14-4v4m-10 3q3 3 6 0" fill="none"/><circle cx="48" cy="12" r="4" fill="#ffee98"/>`],
  mara:['#ffdfbf',`<path fill="#884f39" d="M10 55 13 24Q17 7 33 9q20 0 20 20l3 26Z"/><path fill="#ffbf90" d="M16 30q12-2 21-11 1 9 11 11v10q-15 24-32 0Z"/><path d="M24 33v3m16-3v3m-10 5h4"/><path fill="#f5ae29" d="M12 22Q14 4 33 5q17 1 19 17H12Zm-2 0h44v6H10Z"/>`],
  orin:['#cbdff3',`<path fill="#a56446" d="M14 21h36v20q-16 26-36 0Z"/><path d="M15 35q14 14 35 0l-3 15-15 8-16-8Zm8-6v3m17-3v3"/><path stroke="#eed5bb" d="M28 43h8"/><path fill="#526e9a" d="M11 20Q16 4 33 6q14 0 20 14L33 26Zm1-4h40v6H12Z"/>`],
  user:['#e3e4eb','<circle cx="32" cy="23" r="11" fill="#8988a0"/><path fill="#8988a0" d="M10 56q4-19 22-19t22 19"/>']
}));
function avatar(id,name='') {
  const [base,drawing]=faces.get(id)||['#ede8db','<text x="32" y="43" text-anchor="middle" font-size="32" stroke="none">'+(name.match(/[a-z0-9]/i)?.[0]?.toUpperCase()||'•')+'</text>'];
  return '<svg class="avatar" style="background:'+base+'" viewBox="0 0 64 64" aria-hidden="true"><g fill="#252339" stroke="#252339" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round">'+drawing+'</g></svg>';
}
