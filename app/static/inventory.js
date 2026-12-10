/* One silent recognizer at a time. Never save from a recognition callback. */
let stockRecognizer = null;
function stopStockMic() {
  const old = stockRecognizer;
  stockRecognizer = null;
  if (old) {
    old.onresult = old.onerror = old.onend = null;
    old.abort();
  }
}
window.addEventListener('hashchange', stopStockMic);
const stockDefaults = [
  'each',
  'oz',
  'lb',
  'fl oz',
  'tsp',
  'tbsp',
  'cup',
  'pt',
  'qt',
  'gal',
  'case',
  'can',
  'bag',
  'tub',
];
const stockAliases = {
  oz: ['ounce', 'ounces'],
  lb: ['pound', 'pounds', 'lbs'],
  'fl oz': ['fluid ounce', 'fluid ounces'],
  tsp: ['teaspoon', 'teaspoons'],
  tbsp: ['tablespoon', 'tablespoons'],
  pt: ['pint', 'pints'],
  qt: ['quart', 'quarts'],
  gal: ['gallon', 'gallons'],
};
function stockUnitKey(s) {
  const text = s.toLowerCase().trim().replace(/\./g, '');
  return (
    Object.keys(stockAliases).find((k) => k === text || stockAliases[k].includes(text)) ||
    text.replace(/s$/, '')
  );
}
function stockNumber(words) {
  if (/^(?:\d+(?:\.\d+)?|\.\d+)$/.test(words)) return Number(words);
  if (/^\d+\/\d+$/.test(words)) {
    const [a, b] = words.split('/').map(Number);
    return b ? a / b : null;
  }
  const small =
    'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(
      ' ',
    );
  const tens = 'twenty thirty forty fifty sixty seventy eighty ninety'.split(' ');
  if (['half', 'a half', 'one half'].includes(words)) return 0.5;
  if (['a quarter', 'one quarter'].includes(words)) return 0.25;
  const mixed = words.match(/^(.+) and (a half|a quarter)$/);
  if (mixed) {
    const whole = stockNumber(mixed[1]);
    return whole === null ? null : whole + stockNumber(mixed[2]);
  }
  if (small.includes(words)) return small.indexOf(words);
  const parts = words.split(' ');
  if (
    tens.includes(parts[0]) &&
    (parts.length === 1 ||
      (parts.length === 2 && small.indexOf(parts[1]) > 0 && small.indexOf(parts[1]) < 10))
  )
    return 10 * (tens.indexOf(parts[0]) + 2) + (parts.length === 2 ? small.indexOf(parts[1]) : 0);
  return null;
}
function parseStockQuantity(raw, units) {
  const text = raw
    .trim()
    .toLowerCase()
    .replace(/(\d)([a-z])/g, '$1 $2')
    .replace(/([a-z])-([a-z])/g, '$1 $2')
    .replace(/\.$/, '');
  const words = text.split(/\s+/);
  for (let i = 1; i <= words.length; i++) {
    const n = stockNumber(words.slice(0, i).join(' '));
    if (n === null) continue;
    const suffix = words.slice(i).join(' ');
    if (!suffix) return { n, options: units };
    const options = units.filter((u) => stockUnitKey(u) === stockUnitKey(suffix));
    if (options.length) return { n, options };
  }
  return null;
}
function stockEl(tag, text, parent) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (parent) parent.append(node);
  return node;
}
function stockButton(parent, label, fn) {
  const button = stockEl('button', label, parent);
  button.type = 'button';
  button.onclick = async () => {
    button.disabled = true;
    try {
      await fn();
    } catch (e) {
      alert(e.message);
    } finally {
      button.disabled = false;
    }
  };
  return button;
}
function stockInput(form, label, value = '', choices = null) {
  const wrap = stockEl('label', label, form);
  const input = stockEl('input', null, wrap);
  input.setAttribute('aria-label', label);
  input.value = value;
  if (choices) {
    const list = stockEl('datalist', null, wrap);
    list.id = 'stock-list-' + Math.random().toString(36).slice(2);
    input.setAttribute('list', list.id);
    for (const v of choices) stockEl('option', v, list).value = v;
  }
  return input;
}
const stockApi = (path = '', method = 'GET', data) =>
  api('/api/v1/inventory' + path, {
    method,
    ...(data === undefined ? {} : { body: JSON.stringify(data) }),
  });
function stockGuid() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64;
  b[8] = (b[8] & 63) | 128;
  return [...b]
    .map((x, i) => ([4, 6, 8, 10].includes(i) ? '-' : '') + x.toString(16).padStart(2, '0'))
    .join('');
}
async function renderInventory(root) {
  stopStockMic();
  root.replaceChildren();
  const card = stockEl('section', null, root);
  card.className = 'card stock-tool';
  const info = await stockApi().catch((e) => {
    stockEl('p', e.message, card);
    return null;
  });
  if (!info || !card.isConnected) return;
  const manager = state.employee.role === 'admin';
  stockEl('h2', 'Inventory', card);
  stockButton(card, info.active ? 'Resume count / review' : 'Start count', async () => {
    const id = info.active || (await stockApi('/counts', 'POST')).id;
    await displayStockCount(card, id, manager);
  });
  if (!manager) return;
  stockButton(card, info.spots.length ? 'Continue shelf setup' : 'Set up counting sheets', () =>
    stockSetup(card, info),
  );
  if (info.items.length) {
    stockButton(card, 'Receive invoice item', () => stockReceipt(card, info));
    stockButton(card, 'Adjust current cost', () => stockReceipt(card, info, true));
  }
  if (info.items.length) {
    const stock = stockEl('details', null, card);
    stockEl('summary', 'Inventory balances', stock);
    for (const i of info.items)
      stockEl(
        'p',
        i.name +
          ' · ' +
          (i.on_hand === null ? 'Awaiting verified balance' : Number(i.on_hand) + ' ' + i.base) +
          ' · ' +
          (i.price === null ? 'No current cost' : '$' + Number(i.price) + ' / ' + i.base),
        stock,
      );
  }
  if (info.history.length) {
    const history = stockEl('details', null, card);
    stockEl('summary', 'Recent invoices and cost changes', history);
    for (const e of info.history) {
      const d = e.details;
      stockEl(
        'p',
        e.source === 'invoice'
          ? [
              d.invoice_date,
              e.reference,
              e.item,
              d.quantity + ' ' + d.unit + ' × $' + d.unit_price,
              'freight $' + d.freight,
              Number(e.quantity) + ' ' + e.base,
              'current $' + Number(e.price) + ' / ' + e.base,
            ].join(' · ')
          : [fmtDate(e.at), e.item, 'Cost adjustment', '$' + Number(e.price) + ' / ' + e.base].join(
              ' · ',
            ),
        history,
      );
    }
  }
  if (info.spots.length) {
    const layout = stockEl('details', null, card);
    stockEl('summary', 'Shelf route', layout);
    for (const s of info.spots) {
      const row = stockEl('p', [s.area, s.rack, s.shelf, s.name || 'Empty space'].join(' → '), layout);
      stockButton(row, 'Move', () => {
        card.replaceChildren();
        stockEl('h2', 'Move ' + (s.name || 'empty space'), card);
        const fields = ['area', 'rack', 'shelf'].map((k) => stockInput(card, k, s[k]));
        stockButton(card, 'Save location', async () => {
          await stockApi('/spots/' + s.spot, 'PATCH', {
            area: fields[0].value,
            rack: fields[1].value,
            shelf: fields[2].value,
          });
          await stockHome(card);
        });
        stockButton(card, 'Back', () => stockHome(card));
      });
    }
  }
  if (info.reports.length) {
    stockEl('h3', 'Accepted inventory usage reports', card);
    for (const r of info.reports)
      stockButton(card, 'Count #' + r.id + ' · ' + fmtDate(r.at), () =>
        displayStockCount(card, r.id, true),
      );
  }
}
function stockHome(card) {
  return renderInventory(card.parentNode);
}
function stockSetup(card, info) {
  card.replaceChildren();
  let guided = true,
    firstShelf = true;
  const areas = [
    'Back of house',
    'Front of house',
    'Dry storage',
    'Soda',
    'Walk-in / cooler',
    'Freezer',
    'Kitchen',
  ];
  const where = { area: '', rack: '', shelf: '' };
  function location(from = 0) {
    const questions = [
      ['area', 'Which area are we organizing?', areas],
      ['rack', 'Stand at the first storage rack. What do you call it?', []],
      ['shelf', 'Which shelf are you facing?', ['Top shelf', 'Middle shelf', 'Bottom shelf']],
    ];
    card.replaceChildren();
    const [key, q, presets] = questions[from];
    stockEl('h2', guided ? q : 'Choose ' + key, card);
    const choices = [...new Set([...presets, ...info.spots.map((s) => s[key])])];
    const v = stockInput(card, key, where[key], choices);
    stockButton(card, 'Continue', () => {
      where[key] = v.value.trim();
      if (!where[key]) throw Error('Enter a ' + key);
      if (from < 2) {
        where[questions[from + 1][0]] = '';
        location(from + 1);
      } else item(true);
    });
    stockButton(card, 'Save and exit', () => stockHome(card));
    v.focus();
  }
  function item(first) {
    card.replaceChildren();
    stockEl('p', Object.values(where).join(' → '), card);
    stockEl(
      'h2',
      guided
        ? first
          ? 'What is in the far-left spot?'
          : 'What is immediately to its right?'
        : 'Next shelf item',
      card,
    );
    const names = [...new Set([...info.items.map((i) => i.name), ...info.recipes.map((i) => i.name)])];
    const name = stockInput(card, 'Inventory item', '', names);
    const base = stockInput(card, 'Track inventory in', '', stockDefaults);
    const unitsBox = stockEl('div', null, card);
    let rows = [];
    function unitRow(unit = '', factor = '') {
      const wrap = stockEl('div', null, unitsBox);
      wrap.className = 'stock-unit';
      const u = stockInput(wrap, 'Count unit', unit, stockDefaults);
      const v = stockInput(wrap, 'Base units per count unit', factor);
      v.inputMode = 'decimal';
      rows.push([u, v]);
    }
    function suggest() {
      const existing = info.items.find((i) => i.name.toLowerCase() === name.value.trim().toLowerCase());
      const recipe = info.recipes.find((i) => i.name.toLowerCase() === name.value.trim().toLowerCase());
      base.value = existing?.base || recipe?.unit || '';
      base.readOnly = !!existing;
      unitsBox.replaceChildren();
      rows = [];
      unitRow(base.value, '1');
      const u = rows[0][0],
        v = rows[0][1];
      u.onchange = () => {
        v.value = existing?.units[u.value] || (u.value === base.value ? '1' : '');
      };
    }
    name.onchange = suggest;
    unitRow();
    stockButton(card, 'Add another count unit', () => unitRow());
    async function save(empty) {
      const options = [],
        factors = {};
      if (!empty) {
        for (const [u, v] of rows) {
          const key = u.value.trim() || base.value.trim();
          if (!key || !name.value.trim() || !base.value.trim())
            throw Error('Enter the item and its units.');
          const factor = key === base.value.trim() ? '1' : v.value.trim();
          if (!(Number(factor) > 0)) throw Error('Enter the conversion for ' + key);
          options.push(key);
          factors[key] = factor;
        }
      }
      await stockApi('/spots', 'POST', {
        ...where,
        name: empty ? null : name.value.trim(),
        base: empty ? null : base.value.trim(),
        options,
        factors,
      });
      info = await stockApi();
      if (guided) after();
      else item(false);
    }
    stockButton(card, 'Save item', () => save(false));
    stockButton(card, 'Mark empty space', () => save(true));
    stockButton(card, 'Finish shelf', shelfDone);
    if (!guided)
      stockButton(card, 'Guide me again', () => {
        guided = true;
        item(first);
      });
    name.focus();
  }
  function after() {
    card.replaceChildren();
    stockEl('h2', 'Spot saved', card);
    stockEl('p', Object.values(where).join(' → '), card);
    stockButton(card, 'Next spot to the right', () => item(false));
    stockButton(card, 'Finish shelf', shelfDone);
  }
  function shelfDone() {
    card.replaceChildren();
    stockEl('h2', firstShelf ? 'Your first shelf' : 'Shelf complete', card);
    const saved = info.spots.filter((s) => Object.keys(where).every((k) => s[k] === where[k]));
    stockEl('p', saved.map((s) => s.name || 'Empty space').join(' → '), card);
    function next(mode) {
      guided = mode;
      firstShelf = false;
      card.replaceChildren();
      stockEl('h2', guided ? 'Where do you want to go next?' : 'Continue setup', card);
      stockButton(card, 'Next shelf', () => {
        where.shelf = '';
        location(2);
      });
      stockButton(card, 'Next rack', () => {
        where.rack = '';
        location(1);
      });
      stockButton(card, 'Next area', () => {
        where.area = '';
        location(0);
      });
      stockButton(card, 'Finish setup', () => stockHome(card));
    }
    stockButton(card, 'Keep guiding me', () => next(true));
    stockButton(card, 'I’ll take it from here', () => next(false));
    stockButton(card, 'Finish setup', () => stockHome(card));
  }
  location();
}
function stockReceipt(card, info, adjust = false) {
  card.replaceChildren();
  stockEl('h2', adjust ? 'Adjust current cost' : 'Receive invoice item', card);
  const select = stockEl('select', null, card);
  for (const i of info.items) stockEl('option', i.name, select).value = i.id;
  const fields = stockEl('div', null, card);
  function draw() {
    fields.replaceChildren();
    const item = info.items.find((i) => i.id === Number(select.value));
    const key = stockGuid();
    if (adjust) {
      const price = stockInput(fields, 'Current dollars per ' + item.base, item.price || '');
      stockButton(fields, 'Save current cost', async () => {
        await stockApi('/price', 'POST', { item_id: item.id, price: price.value });
        await stockHome(card);
      });
      return;
    }
    const ref = stockInput(fields, 'Supplier / invoice number');
    const day = stockInput(fields, 'Invoice date', isoDay(new Date()));
    day.type = 'date';
    const qty = stockInput(fields, 'Quantity received');
    const unit = stockInput(fields, 'Shipping unit', item.base, Object.keys(item.units));
    const factor = stockInput(fields, item.base + ' per shipping unit', '1');
    unit.onchange = () => {
      factor.value = item.units[unit.value] || '';
    };
    const price = stockInput(fields, 'Dollars per shipping unit');
    const freight = stockInput(fields, 'Freight allocated to this line ($)', '0');
    const override = stockInput(fields, 'Optional current cost per ' + item.base + ' ($)');
    stockButton(fields, 'Save invoice line', async () => {
      await stockApi('/receipts', 'POST', {
        request_id: key,
        item_id: item.id,
        reference: ref.value,
        invoice_date: day.value,
        quantity: qty.value,
        unit: unit.value,
        pack_size: factor.value,
        unit_price: price.value,
        freight: freight.value,
        override_price: override.value || null,
      });
      await stockHome(card);
    });
  }
  select.onchange = draw;
  draw();
  stockButton(card, 'Back to inventory', () => stockHome(card));
}

async function displayStockCount(card, id, manager) {
  const sheet = await stockApi('/counts/' + id);
  if (!card.isConnected) return;
  card.replaceChildren();
  const entries = sheet.entries;
  if (sheet.state !== 'counting') {
    stockEl(
      'h2',
      sheet.state === 'accepted' ? 'Inventory usage report' : 'Count submitted for review',
      card,
    );
    if (manager && sheet.report) {
      const table = stockEl('table', null, card);
      table.className = 'data-table';
      const keys = [
        'name',
        'unit',
        'opening',
        'received',
        'closing',
        'actual',
        'recipe',
        'variance',
        'cost',
        'usage_value',
        'variance_value',
      ];
      const headers = [
        'Item',
        'Unit',
        'Opening',
        'Received',
        'Counted',
        'Actual use',
        'Recipe use',
        '+/−',
        'Current $/unit',
        'Usage $',
        '+/− $',
      ];
      const tr = stockEl('tr', null, stockEl('thead', null, table));
      for (const h of headers) stockEl('th', h, tr);
      const tbody = stockEl('tbody', null, table);
      for (const r of sheet.report) {
        const row = stockEl('tr', null, tbody);
        for (const k of keys) stockEl('td', r[k] == null ? '—' : r[k], row);
        if (
          r.opening == null ||
          r.missing_units.length ||
          (sheet.state === 'accepted' && r.cost == null)
        ) {
          const notes = stockEl(
            'td',
            [
              r.opening == null ? 'Opening baseline' : null,
              r.missing_units.length ? 'Missing conversion: ' + r.missing_units.join(', ') : null,
              sheet.state === 'accepted' && r.cost == null ? 'Missing current cost' : null,
            ]
              .filter(Boolean)
              .join(' · '),
            stockEl('tr', null, tbody),
          );
          notes.colSpan = keys.length;
        }
      }
      const detail = stockEl('details', null, card);
      stockEl('summary', 'Counts by shelf', detail);
      for (const e of entries)
        stockEl(
          'p',
          [
            e.area,
            e.rack,
            e.shelf,
            e.name,
            Object.entries(e.count)
              .map(([u, q]) => q + ' ' + u)
              .join(' + '),
            e.counter,
          ].join(' · '),
          detail,
        );
      if (sheet.state === 'review') {
        stockButton(card, 'Accept count and post adjustments', async () => {
          await stockApi('/counts/' + id + '/accept', 'POST');
          await displayStockCount(card, id, true);
        });
        stockButton(card, 'Return to counting', async () => {
          await stockApi('/counts/' + id + '/reopen', 'POST');
          await displayStockCount(card, id, true);
        });
      } else
        stockButton(card, 'Export inventory usage CSV', async () => {
          const response = await fetch('/api/v1/inventory/counts/' + id + '/export', {
            headers: { Authorization: 'Bearer ' + sessionStorage.getItem('kisnet.token') },
          });
          if (!response.ok) throw Error('Export failed');
          const link = document.createElement('a');
          link.href = URL.createObjectURL(await response.blob());
          link.download = 'inventory-usage-' + id + '.csv';
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        });
    }
    stockButton(card, 'Back to inventory', () => stockHome(card));
    return;
  }
  let index = entries.findIndex((e) => e.count === null);
  const showReview = () => {
    stopStockMic();
    card.replaceChildren();
    stockEl('h2', 'Review count sheet', card);
    const missing = entries.filter((e) => e.count === null).length;
    stockEl('p', missing ? missing + ' spots still uncounted' : 'Every spot counted', card);
    for (const [i, e] of entries.entries()) {
      const label =
        e.count === null
          ? 'Uncounted'
          : Object.entries(e.count)
              .map(([u, q]) => q + ' ' + u)
              .join(' + ');
      stockButton(card, [e.area, e.rack, e.shelf, e.name, label].join(' · '), () => {
        index = i;
        draw();
      });
    }
    if (!missing)
      stockButton(card, 'Submit count for manager review', async () => {
        await stockApi('/counts/' + id + '/submit', 'POST');
        await displayStockCount(card, id, manager);
      });
    stockButton(card, 'Save and exit', () => stockHome(card));
  };
  function draw() {
    stopStockMic();
    card.replaceChildren();
    const e = entries[index],
      units = Object.keys(e.units);
    const fields = {};
    let ambiguous = null;
    stockEl(
      'p',
      [e.area, e.rack, e.shelf].join(' → ') + ' · ' + (index + 1) + ' of ' + entries.length,
      card,
    );
    stockEl('h2', e.name, card);
    for (const u of units) {
      const field = stockInput(card, u, e.count?.[u] ?? '');
      field.inputMode = 'decimal';
      field.oninput = () => {
        stopStockMic();
        ambiguous = null;
        choice.replaceChildren();
        status.textContent = '';
      };
      fields[u] = field;
    }
    const status = stockEl('p', '', card);
    status.setAttribute('aria-live', 'polite');
    const choice = stockEl('div', null, card);
    function listen() {
      stopStockMic();
      const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Recognition || !window.isSecureContext) {
        status.textContent =
          'Type the count or use keyboard dictation. Automatic voice entry needs a supported browser on HTTPS or localhost.';
        return;
      }
      const mic = new Recognition();
      stockRecognizer = mic;
      mic.lang = 'en-US';
      mic.continuous = false;
      mic.interimResults = false;
      mic.onresult = (event) => {
        if (stockRecognizer !== mic || !card.isConnected) return;
        const heard = event.results[0][0].transcript;
        const match = parseStockQuantity(heard, units);
        choice.replaceChildren();
        ambiguous = null;
        if (!match) {
          status.textContent =
            'Heard “' + heard + '”. Use a displayed unit, try again, or type the count.';
          return;
        }
        const set = (u) => {
          fields[u].value = String(match.n);
          ambiguous = null;
          choice.replaceChildren();
          status.textContent = 'Captured ' + match.n + ' ' + u + '.';
        };
        if (match.options.length === 1) set(match.options[0]);
        else {
          ambiguous = match;
          status.textContent = 'Which unit for ' + match.n + '?';
          for (const u of match.options) stockButton(choice, match.n + ' ' + u, () => set(u));
        }
      };
      mic.onerror = (event) => {
        if (stockRecognizer === mic)
          status.textContent =
            event.error === 'not-allowed'
              ? 'Microphone access is off. Allow it or type the quantity.'
              : 'Voice unavailable. Tap microphone to retry or type the quantity.';
      };
      mic.onend = () => {
        if (stockRecognizer === mic) {
          stockRecognizer = null;
          if (status.textContent === 'Listening…')
            status.textContent = 'Tap microphone or type the quantity.';
        }
      };
      try {
        mic.start();
        status.textContent = 'Listening…';
      } catch {
        stopStockMic();
        status.textContent = 'Tap microphone or type the quantity.';
      }
    }
    stockButton(card, 'Microphone', listen);
    const nextButton = stockButton(card, 'Next', async () => {
      if (ambiguous) throw Error('Choose a unit before saving.');
      const amounts = {};
      for (const [u, f] of Object.entries(fields))
        if (f.value.trim() !== '') {
          if (!/^\d+(?:\.\d{1,6})?$/.test(f.value.trim()))
            throw Error('Enter a nonnegative quantity for ' + u);
          amounts[u] = f.value.trim();
        }
      if (!Object.keys(amounts).length) throw Error('Enter a count, enter zero, or skip this spot.');
      stopStockMic();
      const res = await stockApi('/counts/' + id + '/entries/' + e.spot, 'PUT', {
        revision: e.revision,
        amounts,
      });
      e.count = amounts;
      e.revision = res.revision;
      if (++index < entries.length) draw();
      else showReview();
    });
    nextButton.className = 'stock-next';
    stockButton(card, 'Skip', () => {
      if (++index < entries.length) draw();
      else showReview();
    });
    stockButton(card, 'Review / pause', showReview);
    listen();
  }
  if (index < 0) showReview();
  else draw();
}
