// Explorador del Resumen: elegir una categoría en el flujo del dinero (su fila o su cinta) la deja sola en toda la página, en el
// ritmo del mes o en el gasto mes a mes de un periodo. El flujo ya viene dibujado del servidor (web/graficos.py).
// Los datos llegan en <script id="explorer-data">; aquí no se pide nada al servidor.
(function () {
  'use strict';
  var MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
  var selected = {};  // categoría elegida por página (clave del periodo): sobrevive al cambio de tema
  var idioma = document.documentElement.lang, es = idioma === 'es';
  // como `_` en idioma.py: el castellano es la clave, y base.html trae en TEXTOS lo que haya traducido
  function _(texto, huecos) {
    return ((window.TEXTOS || {})[texto] || texto).replace(/\{([^}]+)\}/g, function (todo, k) { return huecos && k in huecos ? huecos[k] : todo; });
  }
  function fecha(iso, partes) { return new Intl.DateTimeFormat(idioma, partes).format(new Date(+iso.slice(0, 4), iso.slice(5, 7) - 1, +iso.slice(8) || 1)); }
  var $ = function (id) { return document.getElementById(id); };
  var sum = function (a) { return cents(a.reduce(function (x, y) { return x + y; }, 0)); };

  // Lo que comparten todas las gráficas de Chart.js: colores del tema, rejilla, leyenda y ficha al pasar por encima.
  var Graf = window.Graf = {
    _: _,
    eur: function (v, d) {
      // como `eur` en dinero.py: el mismo símbolo, delante o detrás, y los decimales que tenga la moneda
      var m = document.querySelector('[data-simbolo]').dataset; d = Math.min(d || 0, m.decimales);
      var n = new Intl.NumberFormat(es ? 'es-ES' : idioma, { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: 'always' }).format(v).replace('-', '−');
      if (!('delante' in m)) return n + '\u00a0' + m.simbolo;
      return n.replace(/^−?/, '$&' + m.simbolo.replace('$', '$$$$') + (/\p{L}$/u.test(m.simbolo) ? '\u00a0' : ''));
    },
    // de «4,5» a «4,5 %»; `minimo`, los decimales que salen siempre
    pct: function (v, d, minimo) { return new Intl.NumberFormat(es ? 'es-ES' : idioma, { style: 'percent', maximumFractionDigits: d || 0, minimumFractionDigits: minimo === undefined ? d || 0 : minimo }).format(v / 100).replace('-', '−'); },
    color: function (n) { return getComputedStyle(document.documentElement).getPropertyValue(typeof n === 'number' ? '--chart-' + n : '--' + n).trim(); },
    mes: function (m) { return !es ? fecha(m, { month: 'short', year: 'numeric' }) : MESES[+m.slice(5, 7) - 1] + ' ' + m.slice(2, 4); },
    mesLargo: function (m) { return es ? fecha(m, { month: 'long' }) + ' ' + m.slice(0, 4) : fecha(m, { month: 'long', year: 'numeric' }); },
    ejeEur: function () { return { beginAtZero: true, ticks: { maxTicksLimit: 5, callback: function (v) { return Graf.eur(v); } }, grid: { color: Graf.color('chart-grid') }, border: { display: false } }; },
    ejeX: function (n) { return { grid: { display: false }, ticks: { maxTicksLimit: n || 12, maxRotation: 0 }, border: { color: Graf.color('line-soft') } }; },
    mk: function (id, cfg) {
      var el = $(id), d = Chart.defaults;
      if (!el) return;
      d.font.family = 'Work Sans'; d.font.size = 13;
      d.color = Graf.color('chart-text');
      d.maintainAspectRatio = false;
      d.interaction.mode = 'index'; d.interaction.intersect = false;
      if (d.animation) d.animation.duration = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 200;
      Object.assign(d.plugins.legend, { position: 'top', align: 'end' });
      Object.assign(d.plugins.legend.labels, { boxWidth: 8, boxHeight: 8, padding: 14 });
      Object.assign(d.plugins.tooltip, { backgroundColor: Graf.color('ink'), titleColor: Graf.color('paper'), bodyColor: Graf.color('paper'),
        padding: 10, cornerRadius: 6, caretSize: 0, boxWidth: 8, boxHeight: 8, boxPadding: 4, filter: function (c) { return c.raw != null; } });
      Object.assign(d.datasets.bar, { maxBarThickness: 20, borderRadius: 2 });
      // la misma gráfica con otros datos pasa de unos a otros; si cambia lo que lleva, se hace de nuevo
      var c = el._chart, sets = cfg.data.datasets;
      if (c && c.ctx && c.data.datasets.length === sets.length && sets.every(function (s, i) { return s.type === c.data.datasets[i].type; })) {
        c.data.labels = cfg.data.labels;
        sets.forEach(function (s, i) { Object.assign(c.data.datasets[i], s); });
        c.options = cfg.options;
        c.update();
        return;
      }
      if (c) c.destroy();
      el._chart = new Chart(el, cfg);
    }
  };
  var eur = Graf.eur, mk = Graf.mk;
  // El nombre de cada línea, al final de ella: sin leyenda que ir a buscar.
  var alFinal = { id: 'alFinal', afterDatasetsDraw: function (c) {
    c.data.datasets.forEach(function (s, i) {
      var pts = c.getDatasetMeta(i).data, p = pts[s.data.length - 1], x = c.ctx;
      if (!p) return;
      var cabe = p.x + 8 + x.measureText(s.label).width < c.width;
      x.save();
      x.font = '500 13px "Work Sans"'; x.fillStyle = Graf.color('ink-2');
      x.textAlign = cabe ? 'left' : 'right'; x.textBaseline = cabe ? 'middle' : 'bottom';
      x.strokeStyle = Graf.color('paper'); x.lineWidth = 6; x.lineJoin = 'round';  // que la otra línea no lo tache
      x.strokeText(s.label, cabe ? p.x + 8 : p.x, cabe ? p.y : p.y - 6);
      x.fillText(s.label, cabe ? p.x + 8 : p.x, cabe ? p.y : p.y - 6);
      x.restore();
    });
  } };

  // al céntimo: sumando decimales, 3.229,50 € se queda en 3.229,4999… y se redondea al euro que no es
  function cents(x) { return Math.round(x * 100) / 100; }
  // Suma por posición de las series de las categorías elegidas (todas si no hay ninguna).
  function total(series, cat, n) {
    var out = new Array(n).fill(0);
    Object.keys(series || {}).forEach(function (c) {
      if (cat && c !== cat) return;
      series[c].forEach(function (x, i) { if (i < n) out[i] += x; });
    });
    return out.map(cents);
  }
  function cumulative(a) { var s = 0; return a.map(function (x) { s += x; return cents(s); }); }

  // El nombre de una categoría como lo escribe el servidor en su fila: aquí solo viaja la clave.
  function nombre(cat) {
    var fila = [].filter.call(document.querySelectorAll('[data-cat-row]'), function (tr) { return tr.dataset.catRow === cat; })[0];
    return fila ? fila.querySelector('.cat-pick').textContent : cat;
  }

  window.renderSummary = function () {
    var node = $('explorer-data');
    if (!node || !window.Chart) return;
    var d = JSON.parse(node.textContent);

    function draw() {
      var cat = selected[d.id] && d.cats.indexOf(selected[d.id]) >= 0 ? selected[d.id] : null;
      document.querySelectorAll('[data-cat-row]').forEach(function (tr) {
        var on = tr.dataset.catRow === cat;
        tr.classList.toggle('on', on);
        var b = tr.querySelector('.cat-pick'); if (b) b.setAttribute('aria-pressed', on ? 'true' : 'false');
        if (on && tr.closest('.flujo-resto')) abrirResto(true);
      });
      marcaCinta(cat);
      var bar = $('sel-bar');
      if (bar) {
        bar.hidden = !cat;
        if (cat) { $('sel-name').textContent = nombre(cat); $('sel-link').dataset.url = '/transactions?' + d.tx + '&category=' + encodeURIComponent(cat); }
      }
      if (cat) document.querySelectorAll('details[data-fold]').forEach(function (x) { x.open = true; });
      if (d.kind === 'month') pace(cat); else monthly(cat);
    }

    // Mes: gasto acumulado día a día frente al mes anterior.
    function pace(cat) {
      var days = Array.from({ length: Math.max(d.days, d.prev ? d.prev_days : 0) }, function (_, i) { return i + 1; });
      var cur = cumulative(total(d.daily, cat, d.cutoff));
      var before = d.prev ? cumulative(total(d.prev, cat, d.prev_days)) : null;
      var now = cur.length ? cur[cur.length - 1] : 0;
      var datos = { n: d.cutoff, importe: eur(now), categoría: cat && nombre(cat) };
      var text = d.partial ? (cat ? _('A día {n} llevas {importe} en {categoría}.', datos) : _('A día {n} llevas {importe}.', datos))
        : cat ? _('Gastaste {importe} en {categoría}.', datos) : _('Gastaste {importe}.', datos);
      if (before && before.length && (!d.partial || d.comparable)) {
        // con el mes a medias, hasta el mismo día, el último que se conoce de todas las cuentas; ya cerrado, los dos enteros aunque uno tenga más días
        var then = before[(d.partial ? Math.min(d.comparable, before.length) : before.length) - 1];
        var corto = d.partial && d.comparable < d.cutoff;
        if (corto) now = cur[d.comparable - 1];
        var diff = Math.round(now) - Math.round(then);  // la resta de lo que se ve
        var frente = { dif: eur(Math.abs(diff)), mes: d.prev_label, antes: eur(then) };
        frente = d.partial ? (!diff ? _('igual que en {mes} a estas alturas', frente)
            : diff > 0 ? _('{dif} más que en {mes} a estas alturas ({antes})', frente) : _('{dif} menos que en {mes} a estas alturas ({antes})', frente))
          : !diff ? _('igual que en {mes}', frente) : diff > 0 ? _('{dif} más que en {mes} ({antes})', frente) : _('{dif} menos que en {mes} ({antes})', frente);
        text += ' ' + (corto ? _('A día {n}, hasta donde llegan todos tus extractos, llevabas {importe}: {comparación}.', { n: d.comparable, importe: eur(now), comparación: frente })
          : frente[0].toUpperCase() + frente.slice(1) + '.');
      }
      $('pace-text').textContent = text;
      var sale = Graf.color('sale');
      var sets = [{ label: d.label, data: cur, borderColor: sale, backgroundColor: sale + '1f', fill: true, stepped: true, borderWidth: 2, pointRadius: 0, pointHitRadius: 12 }];
      if (before) sets.push({ label: d.prev_label, data: before, borderColor: Graf.color('ink-3'), borderDash: [2, 4], stepped: true, borderWidth: 1.5, pointRadius: 0, pointHitRadius: 12 });
      mk('chart-pace', { type: 'line', data: { labels: days, datasets: sets }, plugins: [alFinal],
        options: { layout: { padding: { top: 20 } }, scales: { x: Graf.ejeX(8), y: Graf.ejeEur() },
          plugins: { legend: { display: false },
            tooltip: { callbacks: { title: function (c) { return _('Día {n}', { n: c[0].label }); }, label: function (c) { return c.dataset.label + ': ' + eur(c.raw); } } } } } });
    }

    // Trimestre, año o rango: gasto de cada mes (y lo que entró, si no hay categoría elegida).
    function monthly(cat) {
      var sets = [{ label: cat ? nombre(cat) : _('Gastos'), data: total(d.by_month, cat, d.months.length), backgroundColor: Graf.color('sale') }];
      if (!cat) sets.unshift({ label: _('Ingresos'), data: d.income, backgroundColor: Graf.color('entra') });
      mk('chart-months', { type: 'bar', data: { labels: d.months.map(Graf.mes), datasets: sets },
        options: { scales: { x: Graf.ejeX(), y: Graf.ejeEur() },
          plugins: { tooltip: { callbacks: { label: function (c) { return c.dataset.label + ': ' + eur(c.raw); } } } },
          onHover: function (e, els) { e.native.target.style.cursor = els.length ? 'pointer' : 'default'; },
          onClick: function (e, els) { if (els.length) window.go('/?month=' + d.months[els[0].index]); } } });
    }

    function pick(cat) { selected[d.id] = cat; draw(); }
    window.pickCategory = pick;
    if (window.matchMedia('(min-width: 1001px)').matches) document.querySelectorAll('details[data-fold]').forEach(function (x) { x.open = true; });
    // El desglose va abierto en escritorio y plegado en móvil: ahí el flujo ya dice categoría e importe.
    syncFlow();
    draw();
  };

  // La cinta de una categoría; si va en «Otras», la de todas ellas (data-cinta vacío).
  function marcaCinta(cat) {
    var todas = [].slice.call(document.querySelectorAll('.cintas [data-cinta]'));
    var suya = cat && (todas.filter(function (p) { return p.dataset.cinta === cat; })[0] || todas.filter(function (p) { return !p.dataset.cinta; })[0]);
    todas.forEach(function (p) { p.classList.toggle('on', p === suya); });
  }
  function abrirResto(si, lado) {
    lado = lado || 'gastos';
    var b = document.querySelector('[data-flujo-resto="' + lado + '"]'), t = document.querySelector('[data-resto="' + lado + '"]');
    if (b && t) { t.hidden = !si; b.setAttribute('aria-expanded', si ? 'true' : 'false'); }
  }

  // Resumen: Ingresos / Gastos (conmutables: tocar el activo vuelve a «ambos») y la ficha de Inversión.
  // El modo vive en <html data-flow> (hx-boost no lo sustituye) y en sessionStorage; el CSS oculta lo que
  // no toca. Sin JS no hay atributo y se ve todo.
  var FLOW_TEXT = { in: _('Viendo ingresos'), out: _('Viendo gastos'), both: _('Viendo ingresos y gastos') };
  function syncFlow() {
    var f = document.documentElement.dataset.flow || 'both';
    document.querySelectorAll('.flow-pick[data-flow]').forEach(function (b) { b.setAttribute('aria-pressed', b.dataset.flow === f ? 'true' : 'false'); });
  }
  function setFlow(f) {
    if (f === 'in' || f === 'out') document.documentElement.dataset.flow = f; else delete document.documentElement.dataset.flow;
    try { if (f === 'in' || f === 'out') sessionStorage.setItem('moooney-flujo', f); else sessionStorage.removeItem('moooney-flujo'); } catch (e) {}
    syncFlow();
    var live = $('flow-live'); if (live) live.textContent = FLOW_TEXT[f] || FLOW_TEXT.both;
    if (f === 'in' && window.pickCategory) window.pickCategory(null);  // la categoría elegida es de gastos
  }

  // Acordeón de la tira de métricas de Tendencias: solo una tarjeta abierta cada vez, y su detalle se
  // abre en un panel a anchura completa justo debajo de la tira —así la fila nunca se descuadra y el
  // contenido ancho (gráficas, tablas) tiene sitio de sobra—. summary.js corre en <head>, así que la
  // tira se engancha en DOMContentLoaded (o al cargarse ya el DOM).
  var panelCard = null;
  var pulsada = null;  // la que acaba de tocar el usuario: solo entonces se baja hasta su detalle
  var chosen = null;  // la tarjeta abierta más reciente: el orden del DOM no es el orden de clic
  function panelNode() { return document.getElementById('jump-panel'); }
  function panelHome() {
    var p = panelNode();
    if (p && panelCard && document.body.contains(panelCard)) { while (p.firstChild) panelCard.appendChild(p.firstChild); }
    panelCard = null;
    if (p) p.hidden = true;
  }
  function panelSync() {
    var jumps = document.querySelector('.jumps');
    if (!jumps) return;
    var open = chosen && chosen.open ? chosen : null;
    if (!open) jumps.querySelectorAll('details.jump').forEach(function (d) { if (d.open && !open) open = d; });
    jumps.querySelectorAll('details.jump[open]').forEach(function (x) { if (x !== open) x.open = false; });
    if (!open) { panelHome(); return; }
    if (panelCard !== open) {
      panelHome();
      panelCard = open;
      var p = panelNode();
      if (p) {
        p.innerHTML = '';
        Array.prototype.slice.call(open.children).forEach(function (n) { if (n.tagName !== 'SUMMARY') p.appendChild(n); });
        p.hidden = false;
      }
    }
  }
  // En el móvil el panel queda bajo seis tarjetas, fuera de la pantalla: al tocar una parecía que no pasaba nada.
  function verPanel() {
    var p = panelNode();
    if (p && p.getBoundingClientRect().top > innerHeight * 0.6) p.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
  }
  function onToggle(e) {
    if (!e.target || !e.target.matches || !e.target.matches('details.jump')) return;
    if (e.target.open) chosen = e.target;
    panelSync();
    if (e.target.open && e.target === pulsada) verPanel();
    pulsada = null;
  }
  function initJumps() {
    if (panelCard && !document.body.contains(panelCard)) { panelCard = null; chosen = null; }
    var jumps = document.querySelector('.jumps');
    if (!jumps) { panelCard = null; chosen = null; return; }
    var nueva = !jumps.dataset.jumpsBound;
    if (nueva) {
      jumps.dataset.jumpsBound = '1';
      jumps.addEventListener('toggle', onToggle, true);
      jumps.addEventListener('click', function (e) { pulsada = e.target.closest('details.jump'); });
    }
    var id = location.hash.slice(1);
    if (id) {
      var el = document.getElementById(id);
      var d = el && el.closest ? el.closest('details.jump') : null;
      if (d) { d.open = true; chosen = d; }
    }
    panelSync();  // estado inicial (p. ej. «Evolución» abierta al llegar pidiendo una categoría)
    if (panelCard && nueva) setTimeout(verPanel);  // después de que htmx suba la página
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initJumps); else initJumps();
  document.addEventListener('htmx:afterSettle', initJumps);
  document.addEventListener('htmx:historyRestore', initJumps);

  // Leer el saldo de un día: el más cercano al ratón o al dedo, o el que se elija con las flechas. De los que vienen, también cómo
  // quedaría sin gastar en nada más. `i` puede ser una función del número de días.
  function leeSaldo(plano, i) {
    var lee = document.querySelector('.saldo-plano .lee');
    if (!lee) return;
    lee.hidden = !plano;
    if (!plano) return;
    var d = JSON.parse($('saldo-data').textContent), n = d.dias.length - 1;
    i = Math.max(0, Math.min(n, Math.round(i(n))));
    var f = d.dias[i], dia = !es ? fecha(f, n > 366 ? { day: 'numeric', month: 'short', year: 'numeric' } : { day: 'numeric', month: 'short' })
      : +f.slice(8) + ' ' + MESES[+f.slice(5, 7) - 1] + (n > 366 ? ' ' + f.slice(0, 4) : '');
    plano.setAttribute('aria-valuenow', i);
    plano.setAttribute('aria-valuetext', dia + ', ' + eur(d.saldos[i]) + (i > d.hoy ? ' ' + _('previstos') : ''));
    lee.style.left = i / n * 100 + '%';
    lee.classList.toggle('der', i > n / 2);
    lee.innerHTML = '<span>' + dia + '<br><b>' + eur(d.saldos[i]) + '</b>'
      + (i > d.hoy ? ' ' + _('si todo sigue como siempre') + '<br><b>' + eur(d.cobros[i - d.hoy - 1]) + '</b> ' + _('contando solo lo fijo') : '') + '</span>';
  }
  function apunta(e) {
    var plano = e.target.closest && e.target.closest('.saldo-plano'), r = plano && plano.getBoundingClientRect();
    leeSaldo(plano, function (n) { return (e.clientX - r.left) / r.width * n; });
  }
  document.addEventListener('pointermove', apunta);
  document.addEventListener('pointerdown', apunta);
  document.addEventListener('focusout', function (e) { if (e.target.matches('.saldo-plano')) leeSaldo(null); });
  document.addEventListener('keydown', function (e) {
    var pasos = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -7, PageUp: 7, Home: -1e4, End: 1e4 };
    if (!pasos[e.key] || !e.target.matches('.saldo-plano')) return;
    e.preventDefault();
    leeSaldo(e.target, function () { return +e.target.getAttribute('aria-valuenow') + pasos[e.key]; });
  });

  // Al pasar por una fila del flujo se enciende su cinta, y al revés.
  document.addEventListener('mouseover', function (e) {
    var x = e.target.closest && e.target.closest('.flujo [data-cat-row], .flujo [data-cinta]');
    var cat = x && (x.dataset.catRow || x.dataset.cinta);
    document.querySelectorAll('.flujo .cerca').forEach(function (n) { n.classList.remove('cerca'); });
    if (cat) document.querySelectorAll('.flujo [data-cat-row], .flujo [data-cinta]').forEach(function (n) {
      if ((n.dataset.catRow || n.dataset.cinta) === cat) n.classList.add('cerca');
    });
  });

  document.addEventListener('click', function (e) {
    // Respuesta inmediata al tocar una barra: se marca ya, antes de que llegue el periodo nuevo.
    var mc = e.target.closest && e.target.closest('.mbars a.mcol');
    if (mc && !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button)) {
      var antes = mc.parentElement.querySelector('[aria-current]');
      var marca = function (de, a) { if (de) de.removeAttribute('aria-current'); if (a) a.setAttribute('aria-current', 'date'); };
      marca(antes, mc);
      document.body.addEventListener('htmx:afterRequest', function (e) { if (!e.detail.successful) marca(mc, antes); }, { once: true });
    }
    var fp = e.target.closest && e.target.closest('.flow-pick[data-flow]');
    // Conmutables: tocar el botón ya activo vuelve a «ambos» (la vista por defecto, sin data-flow).
    if (fp) { var cur = document.documentElement.dataset.flow || 'both'; setFlow(fp.dataset.flow === cur ? 'both' : fp.dataset.flow); return; }
    var resto = e.target.closest && (e.target.closest('[data-flujo-resto]') || e.target.closest('[data-cinta=""]'));
    if (resto) { var lado = resto.dataset.flujoResto || 'gastos'; abrirResto(document.querySelector('[data-resto="' + lado + '"]').hidden, lado); return; }
    var cinta = e.target.closest && e.target.closest('[data-cinta]');
    if (cinta && window.pickCategory) { window.pickCategory(cinta.classList.contains('on') ? null : cinta.dataset.cinta); return; }
    var b = e.target.closest && e.target.closest('.cat-pick');
    if (b && window.pickCategory) {
      var row = b.closest('[data-cat-row]');
      window.pickCategory(row.classList.contains('on') ? null : row.dataset.catRow);
      return;
    }
    if (e.target.closest && e.target.closest('#sel-clear') && window.pickCategory) window.pickCategory(null);
    var link = e.target.closest && e.target.closest('#sel-link');
    if (link && link.dataset.url) window.go(link.dataset.url);
  });
})();
