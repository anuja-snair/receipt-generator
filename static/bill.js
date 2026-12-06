// Bill entry screen: fast keyboard entry, live GST totals, save via JSON API.
(() => {
  const B = JSON.parse(document.getElementById('boot').textContent);
  const $ = id => document.getElementById(id);
  const tbody = document.querySelector('#lines tbody');
  const isSale = B.bill_type === 'sale';

  // item lookup by the text shown in the datalist ("NAME" or "NAME - SIZE")
  // An item name can have several entries with different rates. The list shows each as
  // "NAME - SIZE · ₹RATE"; typing just "NAME" picks it if there's only one entry.
  const p2rS = p => (p / 100).toFixed(2);
  const listRate = i => isSale ? i.sale_rate : (i.purchase_rate || i.sale_rate);
  const baseKey = i => (i.name + (i.size ? ' - ' + i.size : '')).toUpperCase();
  const itemByKey = {}, itemsByBase = {};
  B.items.forEach(i => {
    itemByKey[(baseKey(i) + ' · ₹' + p2rS(listRate(i))).toUpperCase()] = i;
    (itemsByBase[baseKey(i)] ||= []).push(i);
  });
  const partyByName = {};
  B.parties.forEach(p => { (partyByName[p.name.toUpperCase()] ||= []).push(p); });

  const p2r = p => (p / 100).toFixed(2);
  const toP = v => { const n = parseFloat(v); return isNaN(n) ? 0 : Math.round(n * 100 + (n >= 0 ? 1e-7 : -1e-7)); };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  const FIELDS = ['item', 'size', 'hsn', 'unit', 'gst', 'rate', 'qty', 'disc'];
  const [LIMIT, LOW, HIGH] = B.clothing;
  const GST_OPTS = `<option value="auto">Auto 5/18%</option>` +
    [0, 5, 12, 18, 40].map(r => `<option value="${r}">${r}% fixed</option>`).join('');
  // Clothing rule: per-piece sale value up to Rs 2,500 -> 5%, above -> 18% (same as app.py)
  const clothingRate = (taxable, qty) => (!qty || taxable / qty <= LIMIT) ? LOW : HIGH;
  function setGst(tr, mode, rate) {
    const sel = tr.querySelector('[data-f="gst"]');
    if (mode === 'fixed') {
      const v = String(Number(rate));
      if (![...sel.options].some(o => o.value === v)) sel.insertAdjacentHTML('beforeend', `<option value="${v}">${v}% fixed</option>`);
      sel.value = v;
    } else sel.value = 'auto';
  }

  function addRow(d = {}) {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td class="sl muted"></td>
      <td class="c-item"><input data-f="item" list="itemlist" autocomplete="off" value="${esc(d.item_name)}"></td>
      <td><input data-f="size" class="w-s" value="${esc(d.size)}"></td>
      <td><input data-f="hsn" class="w-s" value="${esc(d.hsn)}"></td>
      <td><input data-f="unit" class="w-xs" value="${esc(d.unit || 'Pcs')}"></td>
      <td><select data-f="gst">${GST_OPTS}</select></td>
      <td><input data-f="rate" class="w-s" inputmode="decimal" style="text-align:right;width:90px" value="${d.rate != null ? p2r(d.rate) : ''}"></td>
      <td><input data-f="qty" class="w-xs" inputmode="decimal" style="text-align:right" value="${esc(d.qty ?? '')}"></td>
      <td><input data-f="disc" class="w-xs" inputmode="decimal" style="text-align:right;width:70px" value="${d.discount ? p2r(d.discount) : ''}"></td>
      <td class="calc c-amt"></td><td class="calc c-gst"></td><td class="calc c-net"></td>
      <td><button class="del" title="Remove line" tabindex="-1">×</button></td>`;
    tbody.appendChild(tr);
    return tr;
  }

  const val = (tr, f) => tr.querySelector(`[data-f="${f}"]`).value.trim();

  function fillItem(tr) {
    const inp = tr.querySelector('[data-f="item"]');
    const typed = inp.value.trim().toUpperCase();
    if (tr.dataset.filled && tr.dataset.filled === inp.value) return tr.dataset.itemId ? true : 'rate';  // already filled
    let it = itemByKey[typed];
    if (!it) {
      const same = itemsByBase[typed];
      if (!same) { delete tr.dataset.itemId; return false; }
      if (same.length > 1) {            // several rates: fill the details, let the user type the rate
        const s = same[0];
        inp.value = s.name;
        tr.querySelector('[data-f="size"]').value = s.size || '';
        tr.querySelector('[data-f="hsn"]').value = s.hsn || '';
        tr.querySelector('[data-f="unit"]').value = s.unit || 'Pcs';
        setGst(tr, s.gst_mode, s.gst_rate);
        delete tr.dataset.itemId;
        tr.querySelector('[data-f="rate"]').value = '';
        tr.dataset.filled = inp.value;
        return 'rate';
      }
      it = same[0];
    }
    tr.dataset.itemId = it.id;
    inp.value = it.name;
    tr.querySelector('[data-f="size"]').value = it.size || '';
    tr.querySelector('[data-f="hsn"]').value = it.hsn || '';
    tr.querySelector('[data-f="unit"]').value = it.unit || 'Pcs';
    setGst(tr, it.gst_mode, it.gst_rate);
    const r = isSale ? it.sale_rate : it.purchase_rate;
    if (r) tr.querySelector('[data-f="rate"]').value = p2r(r);
    tr.dataset.filled = inp.value;
    return true;
  }

  // Same rules as calc_bill() in app.py
  function recalc() {
    const inter = $('is_interstate').checked;
    const t = { amount: 0, disc: 0, taxable: 0, cgst: 0, sgst: 0, igst: 0, net: 0 };
    [...tbody.rows].forEach((tr, i) => {
      tr.querySelector('.sl').textContent = i + 1;
      const rate = toP(val(tr, 'rate')), qty = parseFloat(val(tr, 'qty')) || 0;
      const disc = toP(val(tr, 'disc'));
      const amount = Math.round(rate * qty), taxable = amount - disc;
      const g = val(tr, 'gst'), gst = g === 'auto' ? clothingRate(taxable, qty) : (parseFloat(g) || 0);
      const tax = Math.round(taxable * gst / 100);
      const cgst = inter ? 0 : Math.floor(tax / 2), sgst = inter ? 0 : tax - cgst, igst = inter ? tax : 0;
      const filled = val(tr, 'item') && qty;
      tr.querySelector('.c-amt').textContent = filled ? p2r(amount) : '';
      tr.querySelector('.c-gst').innerHTML = filled ? `${p2r(tax)} <small>(${gst}%)</small>` : '';
      tr.querySelector('.c-net').textContent = filled ? p2r(taxable + tax) : '';
      if (!filled) return;
      t.amount += amount; t.disc += disc; t.taxable += taxable;
      t.cgst += cgst; t.sgst += sgst; t.igst += igst; t.net += taxable + tax;
    });
    const grand = Math.round(t.net / 100) * 100;
    const rows = [['Amount', t.amount]];
    if (t.disc) rows.push(['Discount', -t.disc]);
    rows.push(['Taxable', t.taxable]);
    if (inter) rows.push(['IGST', t.igst]); else rows.push(['CGST', t.cgst], ['SGST', t.sgst]);
    rows.push(['Rounded', grand - t.net]);
    $('totals').innerHTML = rows.map(([k, v]) => `<div>${k}</div><div>${p2r(v)}</div>`).join('') +
      `<div class="grand">Total</div><div class="grand">₹ ${p2r(grand)}</div>`;
    $('words').textContent = grand ? '(' + words(grand / 100) + ')' : '';
  }

  // Indian number words, same as amount_in_words() in app.py
  const ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve',
    'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen'];
  const TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety'];
  const two = n => n < 20 ? ONES[n] : TENS[Math.floor(n / 10)] + (n % 10 ? ' ' + ONES[n % 10] : '');
  const three = n => { const h = Math.floor(n / 100), r = n % 100; return [h ? ONES[h] + ' Hundred' : '', r ? (h ? 'And ' : '') + two(r) : ''].filter(Boolean).join(' '); };
  function words(n) {
    n = Math.abs(Math.round(n)); if (!n) return 'Zero Rupees Only';
    const cr = Math.floor(n / 1e7); n %= 1e7; const lk = Math.floor(n / 1e5); n %= 1e5;
    const th = Math.floor(n / 1000), rest = n % 1000, p = [];
    if (cr) p.push(three(cr) + ' Crore'); if (lk) p.push(two(lk) + ' Lakh'); if (th) p.push(two(th) + ' Thousand');
    if (rest) p.push(p.length && rest < 100 ? 'And ' + two(rest) : three(rest));
    return p.join(' ') + ' Rupees Only';
  }

  function focusRow(tr, f = 'item') { const el = tr.querySelector(`[data-f="${f}"]`); el.focus(); el.select?.(); }

  // ---- events
  // Number boxes: keep only digits and one decimal point (stray keys like ` are dropped)
  const NUMERIC = new Set(['rate', 'qty', 'disc']);
  tbody.addEventListener('input', e => {
    const f = e.target.dataset.f;
    if (NUMERIC.has(f)) {
      let v = e.target.value.replace(/[^0-9.]/g, '');
      const i = v.indexOf('.');
      if (i >= 0) v = v.slice(0, i + 1) + v.slice(i + 1).replace(/\./g, '');
      if (v !== e.target.value) e.target.value = v;
    }
    recalc();
  });
  tbody.addEventListener('change', e => { if (e.target.dataset.f === 'item') { fillItem(e.target.closest('tr')); recalc(); } });
  tbody.addEventListener('click', e => {
    if (!e.target.classList.contains('del')) return;
    e.target.closest('tr').remove();
    if (!tbody.rows.length) addRow();
    recalc();
  });

  tbody.addEventListener('keydown', e => {
    if (e.key !== 'Enter' || e.ctrlKey) return;
    e.preventDefault();
    const tr = e.target.closest('tr'), f = e.target.dataset.f;
    if (f === 'item') {
      if (!val(tr, 'item')) { $('saveprint').focus(); return; }   // empty item line + Enter -> finish
      const known = fillItem(tr); recalc();
      focusRow(tr, known === 'rate' ? 'rate' : known ? 'qty' : 'size');
      return;
    }
    if (f === 'qty' || f === 'disc') {
      let next = tr.nextElementSibling || addRow();
      recalc(); focusRow(next); return;
    }
    focusRow(tr, FIELDS[FIELDS.indexOf(f) + 1]);
  });

  // Header: Enter moves to next field; party picked from list fills place / GSTIN
  const headerOrder = ['bill_no', 'bill_date', 'supplier_bill_no', 'party_name', 'party_place', 'party_gstin'].filter(id => $(id));
  headerOrder.forEach((id, i) => $(id).addEventListener('keydown', e => {
    if (e.key !== 'Enter' || e.ctrlKey) return;
    e.preventDefault();
    if (id === 'party_name') fillParty();
    const nxt = headerOrder[i + 1];
    if (nxt) { $(nxt).focus(); $(nxt).select?.(); } else focusRow(tbody.rows[0]);
  }));
  function fillParty() {
    const list = partyByName[$('party_name').value.trim().toUpperCase()];
    if (!list) return;
    const p = list[0];
    if (!$('party_place').value) $('party_place').value = p.place || '';
    if (!$('party_gstin').value) $('party_gstin').value = p.gstin || '';
    $('is_interstate').checked = (p.state_code || B.shop_state) !== B.shop_state;
    recalc();
  }
  $('party_name').addEventListener('change', fillParty);
  $('is_interstate').addEventListener('change', recalc);

  // ---- save
  let saving = false;
  async function save(andPrint) {
    if (saving) return;
    $('msg').textContent = '';
    const lines = [...tbody.rows].map(tr => ({
      item_id: tr.dataset.itemId ? Number(tr.dataset.itemId) : null,
      item_name: val(tr, 'item'), size: val(tr, 'size'), hsn: val(tr, 'hsn'), unit: val(tr, 'unit'),
      gst_mode: val(tr, 'gst') === 'auto' ? 'clothing' : 'fixed',
      gst_rate: val(tr, 'gst') === 'auto' ? 0 : val(tr, 'gst'), rate: val(tr, 'rate'), qty: val(tr, 'qty'), discount: val(tr, 'disc'),
    })).filter(l => l.item_name);
    const bad = lines.find(l => !(parseFloat(l.qty) > 0) || !(parseFloat(l.rate) >= 0));
    if (bad) { $('msg').textContent = `Check quantity and rate for "${bad.item_name}"`; return; }
    const body = {
      id: B.bill ? B.bill.id : null, bill_type: B.bill_type, bill_no: $('bill_no').value,
      bill_date: $('bill_date').value, supplier_bill_no: $('supplier_bill_no')?.value || null,
      party_name: $('party_name').value, party_place: $('party_place').value, party_gstin: $('party_gstin').value,
      is_interstate: $('is_interstate').checked, lines,
    };
    saving = true;
    try {
      const r = await fetch('/api/bill', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      let j = {};
      try { j = await r.json(); } catch (_) { j = { error: `Could not save (error ${r.status}). Check the numbers and try again.` }; }
      if (!r.ok) { $('msg').textContent = j.error || 'Could not save'; return; }
      location.href = andPrint ? j.print_url + '?auto=1' : `/bill/${j.id}/edit`;
    } catch (err) {
      $('msg').textContent = 'Could not reach the billing program. Is it still running?';
    } finally { saving = false; }
  }
  $('save').addEventListener('click', () => save(false));
  $('saveprint').addEventListener('click', () => save(true));
  document.addEventListener('keydown', e => {
    if (e.ctrlKey && (e.key === 's' || e.key === 'S')) { e.preventDefault(); save(false); }
    if (e.ctrlKey && e.key === 'Enter') { e.preventDefault(); save(true); }
  });

  // ---- start
  if (B.lines.length) B.lines.forEach(l => {
    const tr = addRow(l), it = B.items.find(x => x.id === l.item_id);
    if (l.item_id) { tr.dataset.itemId = l.item_id; tr.dataset.filled = l.item_name; }
    if (it && it.gst_mode === 'fixed') setGst(tr, 'fixed', l.gst_rate);
  }); else addRow();
  recalc();
})();
