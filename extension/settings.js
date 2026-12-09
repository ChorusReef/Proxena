const localSettings = (globalThis.browser ?? globalThis.chrome).storage.local;
const fields = ['enabled', 'scale', 'position', 'idleExpression'];
localSettings.get(fields).then(s => {
  document.querySelector('#enabled').checked = s.enabled !== false;
  document.querySelector('#scale').value = s.scale || 1;
  document.querySelector('#position').value = s.position || 'right';
  document.querySelector('#idleExpression').value = s.idleExpression || 'Neutral';
});
for (const key of fields) {
  document.querySelector('#' + key).addEventListener('change', ({target}) => {
    const value = key === 'enabled' ? target.checked : key === 'scale' ? Number(target.value) : target.value;
    localSettings.set({[key]: value});
  });
}
