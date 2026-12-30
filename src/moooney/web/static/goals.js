// Simulador de Metas: suma lo que ahorrarías recortando categorías o dando de baja recurrentes
// y recalcula cuándo llegarías a cada meta. Solo cuentas en el navegador; no guarda nada.
(() => {
  const src = document.getElementById('sim-data');
  if (!src) return;
  const data = JSON.parse(src.textContent);
  const _ = Graf._;
  const fmt = (v) => Graf.eur(Math.round(v));
  const addMonths = (ym, n) => {
    const [y, m0] = ym.split('-').map(Number);
    const m = m0 - 1 + n;
    return Graf.mesLargo((y + Math.floor(m / 12)) + '-' + String(m % 12 + 1).padStart(2, '0'));
  };

  function render() {
    let extra = 0;
    document.querySelectorAll('.sim-cut').forEach((s) => {
      extra += parseFloat(s.dataset.amount) * parseInt(s.value, 10) / 100;
    });
    document.querySelectorAll('.sim-drop').forEach((c) => {
      if (c.checked) extra += parseFloat(c.dataset.amount);
    });
    const net = data.net + extra;
    const value = document.getElementById('sim-net');
    value.textContent = fmt(net);
    value.className = 'value ' + (net >= 0 ? 'pos' : 'neg');
    document.getElementById('sim-delta').textContent =
      extra > 0 ? _('{mes} más al mes, {año} al año', { mes: fmt(extra), año: fmt(extra * 12) }) : _('como ahora');
    const box = document.getElementById('sim-goals');
    box.replaceChildren();
    data.goals.filter((g) => g.missing > 0).forEach((g) => {
      const line = document.createElement('div');
      const name = document.createElement('strong');
      name.textContent = g.name;
      line.append(name);
      if (net <= 0) {
        line.append(_(': así tampoco llegas.'));
      } else if (g.missing / net > 1200) {  // como MAX_MONTHS en analytics/goals.py
        line.append(_(': tardarías más de 100 años.'));
      } else {
        const n = Math.ceil(g.missing / net);
        const datos = { mes: addMonths(data.month, n), n };
        line.append(n === 1 ? _(': llegarías en {mes} ({n} mes)', datos) : _(': llegarías en {mes} ({n} meses)', datos));
      }
      box.append(line);
    });
  }

  document.querySelectorAll('.sim-cut, .sim-drop').forEach((e) => e.addEventListener('change', render));
  render();
})();
