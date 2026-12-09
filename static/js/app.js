/* Phimart Interactive Analytics Dashboard — frontend
   Semua data diambil dari API Flask yang sudah teragregasi; tidak ada data mentah besar di browser. */
(() => {
  "use strict";

  // ------------------------------------------------------------------ warna
  // Sekuensial (nilai rendah = terang, nilai tinggi = gelap) dari palet brand.
  const SEQ = ["#FAC3F4", "#A594F7", "#4532DC"];
  const SEQ_SCALE = [[0, SEQ[0]], [0.5, SEQ[1]], [1, SEQ[2]]];
  // Kategorikal tervalidasi (CVD & kontras di latar gelap) — warna mengikuti entitas, bukan peringkat.
  const CAT = ["#8F7EF4", "#2FAE9F", "#D2862B"];
  const GENDER = { Pria: "#A594F7", Wanita: "#E58AD6" };
  const INK = "#ece9ff", INK2 = "#b9b3e6", INK3 = "#8a84bd", GRID = "rgba(165,148,247,0.10)";

  const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
  const lerp = (a, b, t) => Math.round(a + (b - a) * t);
  function seqColor(v, min, max) {
    let t = max > min ? (v - min) / (max - min) : 1;
    t = Math.max(0, Math.min(1, t));
    const [a, b, tt] = t < 0.5 ? [SEQ[0], SEQ[1], t / 0.5] : [SEQ[1], SEQ[2], (t - 0.5) / 0.5];
    const A = hex(a), B = hex(b);
    return `rgb(${lerp(A[0], B[0], tt)},${lerp(A[1], B[1], tt)},${lerp(A[2], B[2], tt)})`;
  }
  const seqColors = (vals, min = 0) => { const mx = Math.max(...vals, 0); return vals.map(v => seqColor(v, min, mx)); };

  // ------------------------------------------------------------------ format
  const nf = (d = 0) => { d = Number.isInteger(d) ? Math.max(0, Math.min(d, 6)) : 0; return new Intl.NumberFormat("id-ID", { minimumFractionDigits: d, maximumFractionDigits: d }); };
  const num = (v, d = 0) => (v == null || isNaN(v)) ? "–" : nf(d).format(v);
  const pct = (v, d = 1) => (v == null || isNaN(v)) ? "–" : nf(d).format(v) + "%";
  const rp = v => (v == null || isNaN(v)) ? "–" : "Rp " + nf(0).format(Math.round(v));
  function rpc(v) {
    if (v == null || isNaN(v)) return "–";
    const a = Math.abs(v);
    if (a >= 1e12) return "Rp " + nf(2).format(v / 1e12) + " T";
    if (a >= 1e9) return "Rp " + nf(2).format(v / 1e9) + " M";
    if (a >= 1e6) return "Rp " + nf(1).format(v / 1e6) + " jt";
    if (a >= 1e3) return "Rp " + nf(1).format(v / 1e3) + " rb";
    return "Rp " + nf(0).format(v);
  }
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = id => document.getElementById(id);
  const short = s => String(s).replace("PHI Mini Market - ", "");

  // ------------------------------------------------------------------ state
  const state = { meta: null, tab: "overview", filters: { start: "", end: "", cabang: [], kategori: [], produk: [], satuan: [] },
    loaded: {}, data: {}, satuanFokus: null, hargaProduk: null, monthlyMode: "total", mapLayer: "all",
    detail: { q: "", sort: "tanggal", order: "asc", page: 1, size: 25 }, alpha: "0.05", cabangColor: {}, katColor: {} };
  const ms = {};

  // ------------------------------------------------------------------ API
  let pending = 0;
  function busy(d) { pending += d; $("loading").hidden = pending <= 0; }
  function toast(msg) { const t = $("toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast._t); toast._t = setTimeout(() => t.hidden = true, 6000); }
  function qs(extra = {}) {
    const f = state.filters, p = new URLSearchParams();
    if (f.start) p.set("start", f.start);
    if (f.end) p.set("end", f.end);
    ["cabang", "kategori", "produk", "satuan"].forEach(k => f[k].length && p.set(k, f[k].join(",")));
    Object.entries(extra).forEach(([k, v]) => v != null && v !== "" && p.set(k, v));
    return p.toString();
  }
  async function api(path, extra) {
    busy(1);
    try {
      const r = await fetch(`/api/${path}?${qs(extra)}`);
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.statusText);
      return j;
    } finally { busy(-1); }
  }

  // ------------------------------------------------------------------ Plotly helpers
  const CONFIG = { responsive: true, displaylogo: false, modeBarButtonsToRemove: ["lasso2d", "select2d", "autoScale2d"] };
  function layout(extra = {}) {
    const base = {
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: "Inter, Segoe UI, system-ui, sans-serif", color: INK2, size: 12 },
      margin: { l: 60, r: 16, t: 10, b: 44 },
      xaxis: { gridcolor: GRID, zerolinecolor: GRID, linecolor: GRID, tickfont: { color: INK3 }, automargin: true },
      yaxis: { gridcolor: GRID, zerolinecolor: GRID, linecolor: GRID, tickfont: { color: INK3 }, automargin: true },
      hoverlabel: { bgcolor: "#1e1a49", bordercolor: "#A594F7", font: { color: INK, size: 12 } },
      legend: { orientation: "h", y: -0.2, x: 0, font: { color: INK2 } },
      separators: ",.", bargap: 0.25, hovermode: "closest",
    };
    const out = { ...base, ...extra };
    out.xaxis = { ...base.xaxis, ...(extra.xaxis || {}) };
    out.yaxis = { ...base.yaxis, ...(extra.yaxis || {}) };
    return out;
  }
  function plot(id, traces, lay) {
    const el = $(id);
    if (!traces.length || traces.every(t => !(t.x || t.z || t.values || t.q1 || []).length)) {
      Plotly.purge(el); el.innerHTML = '<div class="empty">Tidak ada data untuk filter ini.</div>'; return;
    }
    if (el.querySelector(".empty")) el.innerHTML = "";
    Plotly.react(el, traces, layout(lay), CONFIG);
  }
  // Tick rupiah bergaya Indonesia (rb / jt / M / T), bukan prefiks SI (k / M / G).
  function niceTicks(lo, hi, n = 5) {
    if (!(hi > lo)) { hi = lo + 1; }
    const raw = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(st => st >= raw);
    const out = []; for (let v = Math.floor(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(+v.toFixed(6));
    return out;
  }
  function rpAx(vals, extra = {}) {
    const v = vals.flat().filter(x => x != null && !isNaN(x));
    let lo = Math.min(...v), hi = Math.max(...v);
    if (extra._zero) { lo = Math.min(0, lo); delete extra._zero; }
    const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.05 || 1;
    const t = niceTicks(lo - pad, hi + pad, 5).filter(x => x >= lo - pad && x <= hi + pad);
    return { tickvals: t, ticktext: t.map(rpc), ...extra };
  }
  const rpBar = (vals, extra = {}) => rpAx(vals, { _zero: true, range: [0, Math.max(...vals.flat(), 1) * 1.05], ...extra });

  // ------------------------------------------------------------------ MultiSelect
  class MultiSelect {
    constructor(el, placeholder, onChange) {
      this.el = el; this.ph = placeholder; this.onChange = onChange; this.options = []; this.selected = new Set();
      el.innerHTML = `<button type="button" class="ms-btn" aria-haspopup="listbox">${placeholder}</button><div class="ms-pop" hidden></div>`;
      this.btn = el.querySelector(".ms-btn"); this.pop = el.querySelector(".ms-pop");
      this.btn.addEventListener("click", e => { e.stopPropagation(); this.toggle(); });
      document.addEventListener("click", e => { if (!this.el.contains(e.target)) this.close(); });
      document.addEventListener("keydown", e => { if (e.key === "Escape") this.close(); });
    }
    setOptions(opts) {
      this.options = opts;
      const allowed = new Set(opts.map(o => o.value));
      let changed = false;
      [...this.selected].forEach(v => { if (!allowed.has(v)) { this.selected.delete(v); changed = true; } });
      this.renderBtn(); if (!this.pop.hidden) this.renderPop();
      return changed;
    }
    toggle() { this.pop.hidden ? this.open() : this.close(); }
    open() { Object.values(ms).forEach(m => m !== this && m.close()); this.renderPop(); this.pop.hidden = false; const s = this.pop.querySelector("input[type=search]"); s && s.focus(); }
    close() { if (!this.pop.hidden) { this.pop.hidden = true; } }
    renderPop(filter = "") {
      const f = filter.toLowerCase();
      const rows = this.options.filter(o => !f || o.label.toLowerCase().includes(f)).map(o =>
        `<label class="ms-opt"><input type="checkbox" value="${esc(o.value)}" ${this.selected.has(o.value) ? "checked" : ""}>
         <span>${esc(o.label)}</span>${o.hint ? `<small>${esc(o.hint)}</small>` : ""}</label>`).join("");
      this.pop.innerHTML = `${this.options.length > 8 ? `<input type="search" placeholder="Cari…" value="${esc(filter)}">` : ""}
        <div class="ms-tools"><a data-a="all">Pilih semua</a><a data-a="none">Kosongkan</a></div>${rows || '<div class="empty">Tidak ada opsi</div>'}`;
      const s = this.pop.querySelector("input[type=search]");
      if (s) { s.addEventListener("input", () => { const pos = s.selectionStart; this.renderPop(s.value); const n = this.pop.querySelector("input[type=search]"); n.focus(); n.setSelectionRange(pos, pos); }); }
      this.pop.querySelectorAll("input[type=checkbox]").forEach(cb => cb.addEventListener("change", () => {
        cb.checked ? this.selected.add(cb.value) : this.selected.delete(cb.value); this.renderBtn(); this.onChange();
      }));
      this.pop.querySelectorAll(".ms-tools a").forEach(a => a.addEventListener("click", () => {
        if (a.dataset.a === "all") this.options.forEach(o => this.selected.add(o.value)); else this.selected.clear();
        this.renderPop(this.pop.querySelector("input[type=search]")?.value || ""); this.renderBtn(); this.onChange();
      }));
    }
    renderBtn() {
      const n = this.selected.size;
      const lbl = n === 0 ? this.ph : n === 1 ? (this.options.find(o => this.selected.has(o.value))?.label || [...this.selected][0]) : `${n} dipilih`;
      this.btn.textContent = lbl; this.btn.classList.toggle("has", n > 0); this.btn.title = lbl;
    }
    values() { return [...this.selected]; }
    clear() { this.selected.clear(); this.renderBtn(); }
  }

  // ------------------------------------------------------------------ filter
  let debounce;
  function readFilters() {
    const f = state.filters;
    f.start = $("fStart").value; f.end = $("fEnd").value;
    ["cabang", "kategori", "produk", "satuan"].forEach(k => f[k] = ms[k].values());
  }
  function refreshProdukOptions() {
    const kat = new Set(ms.kategori.values()), sat = new Set(ms.satuan.values());
    const opts = state.meta.produk.filter(p => (!kat.size || kat.has(p.kode_kategori)) && (!sat.size || sat.has(p.kode_satuan)))
      .map(p => ({ value: p.kode_produk, label: p.nama_produk, hint: p.kode_satuan }));
    ms.produk.setOptions(opts);
  }
  function onFilterChange() {
    refreshProdukOptions();
    clearTimeout(debounce);
    debounce = setTimeout(() => {
      readFilters();
      if (state.filters.start && state.filters.end && state.filters.start > state.filters.end) { toast("Tanggal mulai tidak boleh setelah tanggal akhir."); return; }
      renderChips(); state.loaded = {}; state.detail.page = 1; loadTab(state.tab);
    }, 350);
  }
  function renderChips() {
    const f = state.filters, m = state.meta, chips = [];
    if (f.start || f.end) chips.push(`Periode: ${f.start || m.date_range.min} s/d ${f.end || m.date_range.max}`);
    const name = (k, v) => k === "cabang" ? short(m.cabang.find(c => c.kode_cabang === v)?.nama_cabang || v)
      : k === "kategori" ? (m.kategori.find(c => c.kode_kategori === v)?.nama_kategori || v)
      : k === "produk" ? (m.produk.find(c => c.kode_produk === v)?.nama_produk || v) : v;
    ["cabang", "kategori", "produk", "satuan"].forEach(k => f[k].length && chips.push(`${k[0].toUpperCase() + k.slice(1)}: ${f[k].map(v => name(k, v)).join(", ")}`));
    $("activeChips").innerHTML = chips.length ? chips.map(c => `<span class="chip">${esc(c)}</span>`).join("") : "";
  }
  function resetFilters() {
    $("fStart").value = ""; $("fEnd").value = "";
    Object.values(ms).forEach(m => m.clear());
    refreshProdukOptions(); readFilters(); renderChips();
    state.loaded = {}; state.detail = { q: "", sort: "tanggal", order: "asc", page: 1, size: +$("detailSize").value };
    $("detailSearch").value = "";
    loadTab(state.tab);
  }

  // ------------------------------------------------------------------ tabs
  function showTab(tab) {
    state.tab = tab;
    document.querySelectorAll(".tab").forEach(b => { const on = b.dataset.tab === tab; b.classList.toggle("active", on); b.setAttribute("aria-selected", on); });
    document.querySelectorAll(".panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + tab));
    loadTab(tab);
    requestAnimationFrame(() => {
      document.querySelectorAll(`#tab-${tab} .js-plotly-plot`).forEach(el => Plotly.Plots.resize(el));
      if (tab === "overview" && map) map.invalidateSize();
    });
  }
  async function loadTab(tab) {
    const key = qs() + (tab === "inferensia" ? "&a=" + state.alpha : "") + (tab === "produk" ? "&s=" + state.satuanFokus : "");
    if (state.loaded[tab] === key) return;
    state.loaded[tab] = key;
    try {
      if (tab === "overview") renderOverview(await api("overview"));
      if (tab === "produk") renderProduk(await api("produk", { satuan_fokus: state.satuanFokus }));
      if (tab === "karyawan") renderKaryawan(await api("karyawan"));
      if (tab === "penjualan") { renderPenjualan(await api("penjualan")); loadDetail(); }
      if (tab === "inferensia") renderInferensia(await api("inferensia", { alpha: state.alpha }));
    } catch (e) { state.loaded[tab] = null; toast("Gagal memuat data: " + e.message); console.error(e); }
  }

  // ================================================================== OVERVIEW
  function kpiCard(lbl, val, meta) { return `<div class="kpi"><div class="lbl">${lbl}</div><div class="val">${val}</div><div class="meta">${meta || ""}</div></div>`; }
  function renderOverview(d) {
    state.data.overview = d;
    const k = d.kpi;
    const mom = k.mom && k.mom.pct != null ? `<span class="${k.mom.pct >= 0 ? "up" : "down"}">${k.mom.pct >= 0 ? "▲" : "▼"} ${pct(Math.abs(k.mom.pct))}</span> ${k.mom.bulan} vs ${k.mom.pembanding}` : "periode tunggal";
    $("kpiGrid").innerHTML = [
      kpiCard("Nilai penjualan", rpc(k.nilai_penjualan), mom),
      kpiCard("Rata-rata per hari", rpc(k.rata_harian), `${num(k.hari_transaksi)} hari transaksi`),
      kpiCard("Baris detail penjualan", num(k.baris_detail), "bukan jumlah nota unik"),
      kpiCard("Sesi kasir-harian", num(k.sesi_kasir_harian), "tanggal × cabang × kasir"),
      kpiCard("Margin kotor indikatif", pct(k.margin_kotor_pct, 2), `${rpc(k.margin_kotor)} · sebelum biaya_cabang`),
      kpiCard("Cakupan", `${num(k.produk_terjual)} produk`, `${num(k.cabang_aktif)} cabang · ${num(k.kasir_aktif)} kasir aktif`),
    ].join("");
    renderMonthly();
    // kategori
    const kat = [...d.kategori].sort((a, b) => a.nilai - b.nilai);
    plot("chKategori", [{ type: "bar", orientation: "h", y: kat.map(r => r.nama_kategori), x: kat.map(r => r.nilai),
      marker: { color: seqColors(kat.map(r => r.nilai)), line: { color: "#12102a", width: 2 } },
      text: kat.map(r => pct(r.share)), textposition: "auto", textfont: { color: INK },
      customdata: kat.map(r => [rp(r.nilai), pct(r.share), num(r.baris), r.n_produk]),
      hovertemplate: "<b>%{y}</b><br>Nilai: %{customdata[0]}<br>Pangsa: %{customdata[1]}<br>Baris: %{customdata[2]}<br>Produk: %{customdata[3]}<extra></extra>" }],
      { xaxis: rpBar(kat.map(r => r.nilai), { title: { text: "Nilai penjualan", font: { size: 11 } } }), margin: { l: 130, r: 16, t: 10, b: 44 } });
    // top 10
    const t = [...d.top_produk].reverse();
    plot("chTop10", [{ type: "bar", orientation: "h", y: t.map(r => `${r.rank}. ${r.nama_produk}`), x: t.map(r => r.nilai),
      marker: { color: seqColors(t.map(r => r.nilai)), line: { color: "#12102a", width: 2 } },
      customdata: t.map(r => [rp(r.nilai), pct(r.share, 2), r.nama_kategori, num(r.jumlah), num(r.qty_satuan), r.kode_satuan]),
      hovertemplate: "<b>%{y}</b><br>%{customdata[2]}<br>Nilai: %{customdata[0]} (%{customdata[1]})<br>Jumlah pembelian: %{customdata[3]} unit jual<br>Kuantitas: %{customdata[4]} %{customdata[5]}<extra></extra>" }],
      { xaxis: rpBar(t.map(r => r.nilai)), margin: { l: 250, r: 16, t: 10, b: 36 } });
    // cabang
    const c = [...d.cabang].sort((a, b) => a.nilai - b.nilai);
    plot("chCabang", [{ type: "bar", orientation: "h", y: c.map(r => short(r.nama_cabang)), x: c.map(r => r.nilai),
      marker: { color: seqColors(c.map(r => r.nilai)), line: { color: "#12102a", width: 2 } },
      text: c.map(r => pct(r.share)), textposition: "auto", textfont: { color: INK },
      customdata: c.map(r => [rp(r.nilai), rp(r.rata_harian), r.nama_kota]),
      hovertemplate: "<b>%{y}</b> (%{customdata[2]})<br>Nilai: %{customdata[0]}<br>Rata-rata/hari: %{customdata[1]}<extra></extra>" }],
      { xaxis: rpBar(c.map(r => r.nilai)), margin: { l: 120, r: 16, t: 6, b: 30 } });
    $("tblCabang").innerHTML = `<thead><tr><th>Cabang</th><th>Kota</th><th class="num">Nilai</th><th class="num">Pangsa</th><th class="num">Rata-rata/hari</th><th class="num">Baris</th><th class="num">Karyawan</th><th class="num">Margin kotor*</th></tr></thead><tbody>` +
      d.cabang.map(r => `<tr><td><span class="dot" style="background:${state.cabangColor[r.kode_cabang] || INK3}"></span>${esc(short(r.nama_cabang))}</td><td>${esc(r.nama_kota)}</td><td class="num">${rp(r.nilai)}</td><td class="num">${pct(r.share, 2)}</td><td class="num">${rp(r.rata_harian)}</td><td class="num">${num(r.baris)}</td><td class="num">${num(r.n_karyawan)}</td><td class="num">${pct(r.margin_pct, 2)}</td></tr>`).join("") +
      `</tbody>`;
    renderMap(d.map);
    $("insightList").innerHTML = d.insights.map(i => `<li class="${i.tipe}"><b>${esc(i.tipe)}</b>${esc(i.teks)}</li>`).join("");
  }
  function renderMonthly() {
    const d = state.data.overview; if (!d) return;
    const byMonth = {};
    d.monthly.forEach(r => { byMonth[r.bulan] = byMonth[r.bulan] || { label: r.label, nilai: 0, baris: 0 }; byMonth[r.bulan].nilai += r.nilai; byMonth[r.bulan].baris += r.baris; });
    const months = Object.keys(byMonth).sort();
    if (state.monthlyMode === "total") {
      const v = months.map(m => byMonth[m].nilai);
      plot("chMonthly", [{ type: "bar", x: months.map(m => byMonth[m].label), y: v, marker: { color: seqColors(v, Math.min(...v) * 0.9), line: { color: "#12102a", width: 2 } },
        customdata: months.map(m => [rp(byMonth[m].nilai), num(byMonth[m].baris)]),
        hovertemplate: "<b>%{x}</b><br>Nilai: %{customdata[0]}<br>Baris detail: %{customdata[1]}<extra></extra>" }],
        { yaxis: rpBar(v, { title: { text: "Nilai penjualan", font: { size: 11 } } }) });
    } else {
      const cab = [...new Set(d.monthly.map(r => r.kode_cabang))].sort();
      plot("chMonthly", cab.map(kc => { const rows = d.monthly.filter(r => r.kode_cabang === kc);
        return { type: "scatter", mode: "lines+markers", name: short(rows[0].nama_cabang), x: rows.map(r => r.label), y: rows.map(r => r.nilai),
          line: { color: state.cabangColor[kc], width: 2 }, marker: { size: 8, line: { color: "#12102a", width: 2 } },
          hovertemplate: "<b>%{fullData.name}</b><br>%{x}: Rp %{y:,.0f}<extra></extra>" }; }),
        { yaxis: rpAx(d.monthly.map(r => r.nilai)), hovermode: "x unified" });
    }
  }

  // ------------------------------------------------------------------ map
  let map, mapLayer;
  function renderMap(m) {
    if (!map) {
      map = L.map("map", { zoomControl: true, scrollWheelZoom: false, worldCopyJump: false }).setView([-2.5, 117.5], 5);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
      map.on("click", () => map.scrollWheelZoom.enable());
    }
    if (mapLayer) mapLayer.remove();
    mapLayer = L.layerGroup().addTo(map);
    const rows = m.kota.filter(r => state.mapLayer === "all" || r.nilai > 0);
    const maxV = Math.max(...m.kota.map(r => r.nilai), 0);
    const maxReg = Math.max(...m.kota.map(r => r.cabang_terdaftar), 1);
    // gambar kota tanpa transaksi dahulu, kota aktif di atasnya
    rows.sort((a, b) => a.nilai - b.nilai).forEach(r => {
      const active = r.nilai > 0;
      const radius = active ? 14 + 10 * Math.sqrt(r.nilai / (maxV || 1)) : 4 + 8 * Math.sqrt(r.cabang_terdaftar / maxReg);
      const color = seqColor(r.nilai, 0, maxV);
      const mk = L.circleMarker([r.lat, r.lon], { radius, color: active ? "#ffffff" : "#12102a", weight: active ? 2 : 1,
        fillColor: color, fillOpacity: active ? 0.95 : 0.7 });
      const listAktif = r.cabang_aktif_nama.length ? `<br><b>Cabang bertransaksi:</b> ${r.cabang_aktif_nama.map(esc).join(", ")}` : "";
      mk.bindPopup(`<h4>${esc(r.nama_kota)}</h4>${esc(r.nama_propinsi)}<br>
        Cabang terdaftar: <b>${num(r.cabang_terdaftar)}</b> · aktif: <b>${num(r.cabang_aktif)}</b><br>
        Nilai penjualan: <b>${rp(r.nilai)}</b><br>Baris detail: ${num(r.baris)}${listAktif}
        <br><span style="color:${INK3}">Titik = pusat kota, bukan lokasi toko.</span>`);
      mk.bindTooltip(`${esc(r.nama_kota)} · ${active ? rpc(r.nilai) : num(r.cabang_terdaftar) + " cabang, tanpa transaksi"}`, { direction: "top" });
      mk.addTo(mapLayer);
    });
    $("mapLegend").innerHTML = `<span>Nilai penjualan: rendah/0<span class="grad"></span>tinggi</span>
      <span>● besar + garis putih = kota dengan transaksi</span><span>● kecil = cabang terdaftar tanpa transaksi (ukuran ∝ jumlah cabang)</span>`;
    $("mapNote").textContent = m.catatan + (m.kota_tanpa_koordinat.length ? ` Kota tanpa koordinat: ${m.kota_tanpa_koordinat.join(", ")}.` : "");
  }

  // ================================================================== PRODUK
  function renderProduk(d) {
    state.data.produk = d;
    state.satuanFokus = d.satuan_fokus;
    state.loaded.produk = qs() + "&s=" + state.satuanFokus;
    $("satuanCards").innerHTML = d.satuan.map(s => `<div class="sc ${s.kode_satuan === d.satuan_fokus ? "on" : ""}" data-s="${esc(s.kode_satuan)}">
      <div class="s">${esc(s.kode_satuan)}</div><div class="q">${num(s.qty_satuan)} ${esc(s.kode_satuan)}</div>
      <div class="m">${num(s.n_produk)} produk · ${num(s.baris)} baris</div><div class="m">${rpc(s.nilai)} · ${pct(s.share)}</div></div>`).join("") || '<div class="empty">Tidak ada data</div>';
    $("satuanCards").querySelectorAll(".sc").forEach(el => el.addEventListener("click", () => setSatuanFokus(el.dataset.s)));
    $("satuanFokus").innerHTML = d.satuan.map(s => `<option value="${esc(s.kode_satuan)}" ${s.kode_satuan === d.satuan_fokus ? "selected" : ""}>${esc(s.kode_satuan)}</option>`).join("");
    // qty bulanan (satuan sama)
    const sat = d.satuan_fokus || "";
    const v = d.qty_bulanan_total.map(r => r.qty_satuan);
    plot("chQtyMonth", [{ type: "bar", x: d.qty_bulanan_total.map(r => r.label), y: v,
      marker: { color: seqColors(v, Math.min(...v, 0) * 0.9), line: { color: "#12102a", width: 2 } },
      customdata: d.qty_bulanan_total.map(r => [num(r.qty_satuan), num(r.baris)]),
      hovertemplate: `<b>%{x}</b><br>Kuantitas: %{customdata[0]} ${sat}<br>Baris: %{customdata[1]}<extra></extra>` }],
      { yaxis: { title: { text: `Kuantitas (${sat})`, font: { size: 11 } }, tickformat: ",.0f" } });
    // heat produk x bulan untuk satuan fokus
    const months = [...new Set(d.qty_bulanan.map(r => r.bulan))].sort();
    const mlabel = Object.fromEntries(d.qty_bulanan.map(r => [r.bulan, r.label]));
    const prods = [...new Set(d.qty_bulanan.map(r => r.nama_produk))];
    const tot = {}; d.qty_bulanan.forEach(r => tot[r.nama_produk] = (tot[r.nama_produk] || 0) + r.qty_satuan);
    prods.sort((a, b) => tot[a] - tot[b]);
    const z = prods.map(p => months.map(m => d.qty_bulanan.find(r => r.nama_produk === p && r.bulan === m)?.qty_satuan ?? null));
    plot("chQtyHeat", [{ type: "heatmap", x: months.map(m => mlabel[m]), y: prods, z, colorscale: SEQ_SCALE, xgap: 2, ygap: 2,
      colorbar: { title: { text: sat, side: "right" }, tickfont: { color: INK3 }, tickformat: ",.0f", outlinewidth: 0 },
      hovertemplate: `<b>%{y}</b><br>%{x}: %{z:,.0f} ${sat}<extra></extra>` }],
      { yaxis: { tickmode: "array", tickvals: prods, tickfont: { size: 10, color: INK3 } }, margin: { l: 200, r: 10, t: 10, b: 40 } });
    // kategori bulanan
    const kats = [...new Set(d.kategori_bulanan.map(r => r.nama_kategori))].sort();
    plot("chKatMonth", kats.map(kn => { const rows = d.kategori_bulanan.filter(r => r.nama_kategori === kn);
      const kode = state.meta.kategori.find(k => k.nama_kategori === kn)?.kode_kategori;
      return { type: "scatter", mode: "lines+markers", name: kn, x: rows.map(r => r.label), y: rows.map(r => r.nilai),
        line: { color: state.katColor[kode], width: 2 }, marker: { size: 8, line: { color: "#12102a", width: 2 } },
        hovertemplate: "<b>%{fullData.name}</b><br>%{x}: Rp %{y:,.0f}<extra></extra>" }; }),
      { yaxis: rpAx(d.kategori_bulanan.map(r => r.nilai)), hovermode: "x unified" });
    // harga rata-rata
    const plist = d.ranking.map(r => ({ v: r.kode_produk, l: `${r.nama_produk} (${r.kode_satuan})` }));
    if (!plist.find(p => p.v === state.hargaProduk)) state.hargaProduk = plist[0]?.v || null;
    $("hargaProduk").innerHTML = plist.map(p => `<option value="${esc(p.v)}" ${p.v === state.hargaProduk ? "selected" : ""}>${esc(p.l)}</option>`).join("");
    renderHarga();
    // heatmap nilai produk x bulan
    const hm = [...new Set(d.heatmap.map(r => r.bulan))].sort();
    const hl = Object.fromEntries(d.heatmap.map(r => [r.bulan, r.label]));
    const hp = [...d.ranking].reverse().map(r => r.nama_produk);
    const idx = {}; d.heatmap.forEach(r => idx[r.nama_produk + "|" + r.bulan] = r.nilai);
    plot("chProdHeat", [{ type: "heatmap", x: hm.map(m => hl[m]), y: hp, z: hp.map(p => hm.map(m => idx[p + "|" + m] ?? null)),
      colorscale: SEQ_SCALE, xgap: 2, ygap: 2, colorbar: { ...rpAx(d.heatmap.map(r => r.nilai)), tickfont: { color: INK3 }, outlinewidth: 0 },
      hovertemplate: "<b>%{y}</b><br>%{x}: Rp %{z:,.0f}<extra></extra>" }], { yaxis: { tickmode: "array", tickvals: hp, tickfont: { size: 10.5, color: INK3 } }, margin: { l: 230, r: 10, t: 10, b: 40 } });
    // ranking table
    const maxN = Math.max(...d.ranking.map(r => r.nilai), 1);
    sortableTable("tblRanking", [
      { k: "rank", t: "#", n: 1 }, { k: "nama_produk", t: "Produk" }, { k: "nama_kategori", t: "Kategori" }, { k: "kode_satuan", t: "Satuan" },
      { k: "unit", t: "Unit/jual", n: 1 }, { k: "baris", t: "Baris", n: 1, f: num }, { k: "jumlah", t: "Jumlah pembelian (unit jual)", n: 1, f: num },
      { k: "qty_satuan", t: "Kuantitas (satuan)", n: 1, f: (v, r) => `${num(v)} ${esc(r.kode_satuan)}` },
      { k: "nilai", t: "Nilai penjualan", n: 1, f: (v) => `<div class="bar-cell"><div class="b" style="width:${v / maxN * 100}%;background:${seqColor(v, 0, maxN)}"></div><span>${rp(v)}</span></div>` },
      { k: "share", t: "Pangsa", n: 1, f: v => pct(v, 2) }, { k: "harga_rata", t: "Harga rata-rata", n: 1, f: rp },
      { k: "margin_pct", t: "Margin kotor*", n: 1, f: v => pct(v, 2) },
    ], d.ranking);
  }
  function renderHarga() {
    const d = state.data.produk; if (!d) return;
    const rows = d.harga_bulanan.filter(r => r.kode_produk === state.hargaProduk).sort((a, b) => a.bulan.localeCompare(b.bulan));
    plot("chHarga", [{ type: "scatter", mode: "lines+markers", x: rows.map(r => r.label), y: rows.map(r => r.harga_rata),
      line: { color: "#A594F7", width: 2 }, marker: { size: 8, color: seqColors(rows.map(r => r.harga_rata), Math.min(...rows.map(r => r.harga_rata)) * 0.98), line: { color: "#12102a", width: 2 } },
      hovertemplate: `%{x}: Rp %{y:,.0f} per unit jual (${rows[0]?.kode_satuan || ""})<extra></extra>` }],
      { yaxis: { tickprefix: "Rp ", tickformat: ",.0f", title: { text: "Nilai ÷ jumlah pembelian", font: { size: 11 } } } });
  }
  function setSatuanFokus(s) { state.satuanFokus = s; state.loaded.produk = null; loadTab("produk"); }

  // generic client-side sortable table
  function sortableTable(id, cols, rows) {
    const el = $(id);
    el._cols = cols; el._rows = rows;
    const st = el._sort || { k: null, dir: 1 };
    const data = [...rows];
    if (st.k) data.sort((a, b) => { const x = a[st.k], y = b[st.k]; return (typeof x === "number" ? x - y : String(x).localeCompare(String(y), "id")) * st.dir; });
    el.innerHTML = `<thead><tr>${cols.map(c => `<th data-k="${c.k}" class="${c.n ? "num" : ""} ${st.k === c.k ? (st.dir > 0 ? "asc" : "desc") : ""}">${c.t}</th>`).join("")}</tr></thead><tbody>${
      data.map(r => `<tr>${cols.map(c => `<td class="${c.n ? "num" : ""}">${c.f ? c.f(r[c.k], r) : esc(r[c.k])}</td>`).join("")}</tr>`).join("") || `<tr><td colspan="${cols.length}" class="empty">Tidak ada data</td></tr>`}</tbody>`;
    el.querySelectorAll("th").forEach(th => th.addEventListener("click", () => {
      const k = th.dataset.k; el._sort = { k, dir: st.k === k ? -st.dir : (typeof rows[0]?.[k] === "number" ? -1 : 1) };
      sortableTable(id, el._cols, el._rows);
    }));
  }

  // ================================================================== KARYAWAN
  function renderKaryawan(d) {
    const r = d.ringkas;
    $("kpiKaryawan").innerHTML = [kpiCard("Karyawan terdaftar", num(r.karyawan), "dalam cabang terfilter"),
      kpiCard("Kasir dengan transaksi", num(r.kasir_aktif), `${num(r.karyawan - r.kasir_aktif)} tanpa transaksi`),
      kpiCard("Pria", num(r.pria), pct(r.pria / Math.max(r.karyawan, 1) * 100)), kpiCard("Wanita", num(r.wanita), pct(r.wanita / Math.max(r.karyawan, 1) * 100))].join("");
    const cabs = [...new Set(d.distribusi.map(x => x.kode_cabang))].sort();
    const cname = Object.fromEntries(d.distribusi.map(x => [x.kode_cabang, short(x.nama_cabang)]));
    plot("chDistKar", ["Pria", "Wanita"].map(g => ({ type: "bar", name: g, x: cabs.map(c => cname[c]),
      y: cabs.map(c => d.distribusi.find(x => x.kode_cabang === c && x.jk_label === g)?.jumlah || 0),
      marker: { color: GENDER[g], line: { color: "#12102a", width: 2 } }, text: cabs.map(c => `${g}: ${d.distribusi.find(x => x.kode_cabang === c && x.jk_label === g)?.jumlah || 0}`),
      textposition: "inside", textfont: { color: "#12102a" }, hovertemplate: `<b>%{x}</b><br>${g}: %{y} orang<extra></extra>` })),
      { barmode: "group", yaxis: { title: { text: "Orang", font: { size: 11 } }, dtick: 1 }, legend: { orientation: "h", y: 1.15 }, margin: { l: 50, r: 10, t: 24, b: 30 } });
    $("tblGender").innerHTML = `<thead><tr><th>Jenis kelamin</th><th class="num">Karyawan</th><th class="num">Kasir aktif</th><th class="num">Total baris</th><th class="num">Rata-rata baris/kasir aktif</th><th class="num">Median baris/kasir aktif</th><th class="num">Median nilai/kasir aktif</th></tr></thead><tbody>` +
      d.gender.map(g => `<tr><td><span class="dot" style="background:${GENDER[g.jk_label]}"></span>${esc(g.jk_label)}</td><td class="num">${num(g.kasir)}</td><td class="num">${num(g.kasir_aktif)}</td><td class="num">${num(g.baris)}</td><td class="num">${num(g.baris_per_kasir_aktif, 1)}</td><td class="num">${num(g.median_baris_kasir_aktif, 1)}</td><td class="num">${rpc(g.median_nilai_kasir_aktif)}</td></tr>`).join("") + "</tbody>";
    // kasir bar
    const ks = [...d.kasir].sort((a, b) => a.kode_cabang.localeCompare(b.kode_cabang) || b.baris - a.baris);
    const cabKasir = [...new Set(ks.map(k => k.kode_cabang))];
    plot("chKasir", cabKasir.map(c => { const rows = ks.filter(k => k.kode_cabang === c);
      return { type: "bar", name: short(rows[0].nama_cabang), x: rows.map(k => `${k.kode_karyawan} ${k.nama}`), y: rows.map(k => k.baris),
        marker: { color: state.cabangColor[c], line: { color: "#12102a", width: 2 } },
        customdata: rows.map(k => [rp(k.nilai), num(k.hari_aktif), num(k.baris_per_hari, 1), k.jk_label]),
        hovertemplate: "<b>%{x}</b> (%{customdata[3]})<br>Baris: %{y:,}<br>Nilai: %{customdata[0]}<br>Hari aktif: %{customdata[1]}<br>Baris/hari aktif: %{customdata[2]}<extra></extra>" }; }),
      { xaxis: { tickangle: -50, tickfont: { size: 10, color: INK3 } }, yaxis: { title: { text: "Baris detail", font: { size: 11 } }, tickformat: ",.0f" }, legend: { orientation: "h", y: 1.12 }, margin: { l: 60, r: 10, t: 30, b: 120 } });
    // boxplot dari kuantil yang dihitung backend
    const kmap = Object.fromEntries(d.kasir.map(k => [k.kode_karyawan, k]));
    const bx = d.boxplot.filter(b => kmap[b.kode_kasir]).sort((a, b) => kmap[a.kode_kasir].kode_cabang.localeCompare(kmap[b.kode_kasir].kode_cabang) || a.kode_kasir.localeCompare(b.kode_kasir));
    const boxCabs = [...new Set(bx.map(b => kmap[b.kode_kasir].kode_cabang))];
    plot("chKasirBox", boxCabs.map(c => { const rows = bx.filter(b => kmap[b.kode_kasir].kode_cabang === c);
      return { type: "box", name: short(kmap[rows[0].kode_kasir].nama_cabang), orientation: "h",
        y: rows.map(b => `${b.kode_kasir} ${kmap[b.kode_kasir].nama}`), lowerfence: rows.map(b => b.q[0]), q1: rows.map(b => b.q[1]),
        median: rows.map(b => b.q[2]), q3: rows.map(b => b.q[3]), upperfence: rows.map(b => b.q[4]), mean: rows.map(b => b.mean),
        marker: { color: state.cabangColor[c] }, line: { color: state.cabangColor[c], width: 1.5 }, fillcolor: state.cabangColor[c] + "55" }; }),
      { xaxis: { title: { text: "Baris detail per hari (min–max, Q1–Q3, median)", font: { size: 11 } } }, yaxis: { tickfont: { size: 10, color: INK3 } }, legend: { orientation: "h", y: 1.06 }, margin: { l: 150, r: 10, t: 26, b: 44 } });
    // heatmap kasir x bulan
    const hb = [...new Set(d.heatmap.map(r => r.bulan))].sort();
    const hl = Object.fromEntries(d.heatmap.map(r => [r.bulan, r.label]));
    const kl = [...new Set(d.heatmap.sort((a, b) => b.kode_cabang.localeCompare(a.kode_cabang) || b.kasir_label.localeCompare(a.kasir_label)).map(r => r.kasir_label))];
    const hi = {}; d.heatmap.forEach(r => hi[r.kasir_label + "|" + r.bulan] = r.baris);
    plot("chKasirHeat", [{ type: "heatmap", x: hb.map(b => hl[b]), y: kl, z: kl.map(k => hb.map(b => hi[k + "|" + b] ?? null)), colorscale: SEQ_SCALE, xgap: 2, ygap: 2,
      colorbar: { title: { text: "baris", side: "right" }, tickfont: { color: INK3 }, outlinewidth: 0 }, hovertemplate: "<b>%{y}</b><br>%{x}: %{z:,} baris<extra></extra>" }],
      { yaxis: { tickmode: "array", tickvals: kl, tickfont: { size: 10, color: INK3 } }, margin: { l: 150, r: 10, t: 10, b: 40 } });
    $("karCatatan").innerHTML = d.catatan.map(c => `<li class="data">${esc(c)}</li>`).join("");
    const maxB = Math.max(...d.kasir.map(k => k.baris), 1);
    sortableTable("tblKasir", [
      { k: "kode_karyawan", t: "Kode" }, { k: "nama", t: "Nama" }, { k: "jk_label", t: "JK" },
      { k: "nama_cabang", t: "Cabang", f: (v, r) => `<span class="dot" style="background:${state.cabangColor[r.kode_cabang]}"></span>${esc(short(v))}` },
      { k: "baris", t: "Baris", n: 1, f: v => `<div class="bar-cell"><div class="b" style="width:${v / maxB * 100}%;background:${seqColor(v, 0, maxB)}"></div><span>${num(v)}</span></div>` },
      { k: "nilai", t: "Nilai penjualan", n: 1, f: rp }, { k: "hari_aktif", t: "Hari aktif", n: 1, f: num }, { k: "n_produk", t: "Produk", n: 1, f: num },
      { k: "baris_per_hari", t: "Baris/hari aktif", n: 1, f: v => num(v, 1) }, { k: "nilai_per_baris", t: "Nilai/baris", n: 1, f: rp },
      { k: "share_cabang", t: "Pangsa di cabang", n: 1, f: v => pct(v, 2) },
    ], d.kasir);
  }

  // ================================================================== PENJUALAN
  function renderPenjualan(d) {
    plot("chDaily", [
      { type: "scatter", mode: "lines", name: "Nilai harian", x: d.harian.map(r => r.tanggal), y: d.harian.map(r => r.nilai), line: { color: "rgba(165,148,247,0.45)", width: 1 },
        hovertemplate: "%{x|%d %b %Y}<br>Nilai: Rp %{y:,.0f}<extra></extra>" },
      { type: "scatter", mode: "lines", name: "Rata-rata bergerak 7 hari", x: d.harian.map(r => r.tanggal), y: d.harian.map(r => r.ma7), line: { color: "#FAC3F4", width: 2 },
        hovertemplate: "%{x|%d %b %Y}<br>MA-7: Rp %{y:,.0f}<extra></extra>" }],
      { yaxis: rpAx(d.harian.map(r => r.nilai)), xaxis: { type: "date", rangeslider: { visible: true, bgcolor: "#12102a", thickness: 0.08 } }, legend: { orientation: "h", y: 1.12 }, hovermode: "x unified", margin: { l: 60, r: 16, t: 30, b: 30 } });
    const cabs = [...new Set(d.cabang_bulanan.map(r => r.kode_cabang))].sort();
    plot("chCabMonth", cabs.map(c => { const rows = d.cabang_bulanan.filter(r => r.kode_cabang === c);
      return { type: "scatter", mode: "lines+markers", name: short(rows[0].nama_cabang), x: rows.map(r => r.label), y: rows.map(r => r.nilai),
        line: { color: state.cabangColor[c], width: 2 }, marker: { size: 8, line: { color: "#12102a", width: 2 } }, hovertemplate: "<b>%{fullData.name}</b>: Rp %{y:,.0f}<extra></extra>" }; }),
      { yaxis: rpAx(d.cabang_bulanan.map(r => r.nilai)), hovermode: "x unified" });
    const dv = d.hari_minggu.map(r => r.rata);
    plot("chDow", [{ type: "bar", x: d.hari_minggu.map(r => r.hari_label), y: dv, marker: { color: seqColors(dv, Math.min(...dv) * 0.95), line: { color: "#12102a", width: 2 } },
      customdata: d.hari_minggu.map(r => [rp(r.rata), r.hari]), hovertemplate: "<b>%{x}</b><br>Rata-rata: %{customdata[0]}<br>Jumlah hari: %{customdata[1]}<extra></extra>" }],
      { yaxis: rpBar(dv, { title: { text: "Rata-rata nilai/hari", font: { size: 11 } } }) });
    const kats = [...new Set(d.cabang_kategori.map(r => r.nama_kategori))].sort();
    const cabK = [...new Set(d.cabang_kategori.map(r => r.kode_cabang))].sort();
    const cn = Object.fromEntries(d.cabang_kategori.map(r => [r.kode_cabang, short(r.nama_cabang)]));
    plot("chCabKat", kats.map(k => ({ type: "bar", name: k, x: cabK.map(c => cn[c]), y: cabK.map(c => d.cabang_kategori.find(r => r.kode_cabang === c && r.nama_kategori === k)?.nilai || 0),
      marker: { color: state.katColor[state.meta.kategori.find(x => x.nama_kategori === k)?.kode_kategori], line: { color: "#12102a", width: 2 } },
      hovertemplate: `<b>%{x}</b><br>${k}: Rp %{y:,.0f}<extra></extra>` })), { barmode: "group", yaxis: rpBar(d.cabang_kategori.map(r => r.nilai)) });
    $("tblKota").innerHTML = `<thead><tr><th>Kota</th><th>Provinsi</th><th class="num">Cabang aktif</th><th class="num">Nilai</th><th class="num">Baris</th></tr></thead><tbody>` +
      (d.kota.map(r => `<tr><td>${esc(r.nama_kota)}</td><td>${esc(r.nama_propinsi)}</td><td class="num">${num(r.cabang_aktif)}</td><td class="num">${rp(r.nilai)}</td><td class="num">${num(r.baris)}</td></tr>`).join("") || '<tr><td colspan="5" class="empty">Tidak ada data</td></tr>') + "</tbody>";
    const totReg = d.propinsi.reduce((s, r) => s + r.cabang_terdaftar, 0);
    $("kotaNote").textContent = `Transaksi hanya tercatat di ${d.kota.length} kota, sementara ms_cabang mendaftarkan ${num(totReg)} cabang di ${num(d.propinsi.length)} provinsi.`;
    const pv = [...d.propinsi].sort((a, b) => a.cabang_terdaftar - b.cabang_terdaftar);
    const maxPv = Math.max(...pv.map(r => r.nilai), 0);
    plot("chProv", [{ type: "bar", orientation: "h", y: pv.map(r => r.nama_propinsi), x: pv.map(r => r.cabang_terdaftar),
      marker: { color: pv.map(r => seqColor(r.nilai, 0, maxPv)), line: { color: "#12102a", width: 1 } },
      customdata: pv.map(r => [rp(r.nilai), num(r.cabang_aktif), num(r.kota)]),
      hovertemplate: "<b>%{y}</b><br>Cabang terdaftar: %{x}<br>Kota: %{customdata[2]}<br>Cabang aktif: %{customdata[1]}<br>Nilai penjualan: %{customdata[0]}<extra></extra>" }],
      { xaxis: { title: { text: "Jumlah cabang terdaftar", font: { size: 11 } } }, yaxis: { tickmode: "array", tickvals: pv.map(r => r.nama_propinsi) }, margin: { l: 190, r: 16, t: 24, b: 44 } });
  }
  const DETAIL_COLS = [["tanggal", "Tanggal"], ["cabang", "Cabang"], ["kasir", "Kasir"], ["produk", "Produk"], ["kategori", "Kategori"], ["satuan", "Satuan"],
    ["jumlah", "Jumlah", 1], [null, "Kuantitas satuan", 1], ["harga", "Harga berlaku", 1], [null, "Tgl harga"], ["nilai", "Nilai", 1]];
  async function loadDetail() {
    const s = state.detail;
    try {
      const d = await api("penjualan/detail", { q: s.q, sort: s.sort, order: s.order, page: s.page, size: s.size });
      const tb = $("tblDetail");
      tb.innerHTML = `<thead><tr>${DETAIL_COLS.map(([k, t, n]) => `<th ${k ? `data-sort="${k}"` : ""} class="${n ? "num" : ""} ${s.sort === k ? (s.order === "asc" ? "asc" : "desc") : ""}">${t}</th>`).join("")}</tr></thead><tbody>` +
        (d.rows.map(r => `<tr><td>${esc(r.tanggal)}</td><td>${esc(short(r.nama_cabang))}</td><td>${esc(r.kode_kasir)} · ${esc(r.nama_kasir)}</td><td>${esc(r.nama_produk)}</td><td>${esc(r.nama_kategori)}</td><td><span class="tag">${esc(r.kode_satuan)}</span></td>
          <td class="num">${num(r.jumlah_pembelian)}</td><td class="num">${num(r.qty_satuan)} ${esc(r.kode_satuan)}</td><td class="num">${rp(r.harga)}</td><td>${esc((r.tgl_harga || "").slice(0, 10))}</td><td class="num">${rp(r.nilai_penjualan)}</td></tr>`).join("") ||
          `<tr><td colspan="${DETAIL_COLS.length}" class="empty">Tidak ada baris yang cocok.</td></tr>`) + "</tbody>";
      tb.querySelectorAll("th[data-sort]").forEach(th => th.addEventListener("click", () => {
        const k = th.dataset.sort; s.order = s.sort === k && s.order === "asc" ? "desc" : "asc"; s.sort = k; s.page = 1; loadDetail(); }));
      renderPager(d);
    } catch (e) { toast("Gagal memuat tabel detail: " + e.message); }
  }
  function renderPager(d) {
    const s = state.detail, p = d.page, P = d.pages;
    const pages = new Set([1, P, p - 2, p - 1, p, p + 1, p + 2].filter(x => x >= 1 && x <= P));
    let html = `<span>${num(d.total)} baris · halaman ${num(P ? p : 0)} dari ${num(P)}</span><button data-p="${p - 1}" ${p <= 1 ? "disabled" : ""}>‹ Sebelumnya</button>`;
    let last = 0;
    [...pages].sort((a, b) => a - b).forEach(x => { if (x - last > 1) html += "<span>…</span>"; html += `<button data-p="${x}" class="${x === p ? "on" : ""}">${num(x)}</button>`; last = x; });
    html += `<button data-p="${p + 1}" ${p >= P ? "disabled" : ""}>Berikutnya ›</button>`;
    $("pager").innerHTML = html;
    $("pager").querySelectorAll("button[data-p]").forEach(b => b.addEventListener("click", () => { s.page = +b.dataset.p; loadDetail(); }));
  }

  // ================================================================== INFERENSIA
  const fmtStat = v => v == null ? "–" : Math.abs(v) >= 1000 ? num(v, 1) : num(v, 4);
  const fmtP = p => p == null ? "–" : p < 0.001 ? "< 0,001" : num(p, 4);
  function renderInferensia(d) {
    $("infNotes").innerHTML = d.catatan_umum.map(c => `<li class="data">${esc(c)}</li>`).join("");
    const list = $("infList");
    list.querySelectorAll(".js-plotly-plot").forEach(el => Plotly.purge(el));
    list.innerHTML = d.uji.map((t, i) => {
      if (t.status !== "ok") return `<article class="card inf"><h3>${i + 1}. ${esc(t.judul)}</h3><p class="note warn">Tidak dapat diuji: ${esc(t.alasan_tidak_diuji)}</p></article>`;
      const assum = t.asumsi.map(a => `<tr><td>${esc(a.uji)}</td><td class="num">${fmtStat(a.stat)}</td><td class="num">${fmtP(a.p)}</td>
        <td class="${a.terpenuhi ? "ok-y" : "ok-n"}">${a.terpenuhi == null ? "–" : a.terpenuhi ? "✔ terpenuhi" : "✘ tidak terpenuhi"}</td></tr>`).join("");
      const ph = t.posthoc && t.posthoc.length ? `<div class="sec-t">Uji lanjut: ${esc(t.posthoc_metode)}</div><div class="table-wrap"><table class="tbl"><thead><tr><th>Pasangan</th><th class="num">${t.metode === "Kruskal-Wallis" ? "Selisih rata-rata peringkat" : "Selisih rata-rata"}</th><th class="num">Statistik</th><th class="num">p</th><th>Signifikan</th></tr></thead><tbody>${
        t.posthoc.map(x => `<tr><td>${esc(short(x.a))} vs ${esc(short(x.b))}</td><td class="num">${num(x.selisih, 2)}</td><td class="num">${num(x.stat, 3)}</td><td class="num">${fmtP(x.p)}</td><td>${x.signifikan ? "Ya" : "Tidak"}</td></tr>`).join("")}</tbody></table></div>` : "";
      return `<article class="card inf">
        <div class="card-h"><h3>${i + 1}. ${esc(t.judul)}</h3><span class="badge ${t.signifikan ? "rej" : "acc"}">${esc(t.keputusan)}</span></div>
        <p class="q">${esc(t.pertanyaan)}</p>
        <div class="hyp"><div><b>H0:</b> ${esc(t.H0)}</div><div><b>H1:</b> ${esc(t.H1)}</div></div>
        <div class="stats">
          <div class="stat"><div class="l">Metode</div><div class="v">${esc(t.metode)}</div></div>
          <div class="stat"><div class="l">Statistik uji (${esc(t.stat_nama)})</div><div class="v">${fmtStat(t.stat)}</div></div>
          <div class="stat"><div class="l">df</div><div class="v">${esc(t.df)}</div></div>
          <div class="stat"><div class="l">P-value</div><div class="v">${fmtP(t.p)}</div></div>
          <div class="stat"><div class="l">Alpha (α)</div><div class="v">${num(t.alpha, 2)}</div></div>
          <div class="stat"><div class="l">Ukuran efek ${esc(t.efek_nama)}</div><div class="v">${num(t.efek, t.efek < 0.001 ? 5 : 4)} <small>(${esc(t.efek_label)})</small></div></div>
        </div>
        <div class="inf-body">
          <div>
            <div class="sec-t">Unit analisis</div><p class="txt">${esc(t.unit)} N = ${num(t.N)}.</p>
            <div class="sec-t">Alasan pemilihan metode</div><p class="txt">${esc(t.alasan)}</p>
            <div class="sec-t">Pemeriksaan asumsi</div>
            <div class="table-wrap"><table class="tbl"><thead><tr><th>Uji asumsi</th><th class="num">Statistik</th><th class="num">p</th><th>Status (α = ${num(t.alpha, 2)})</th></tr></thead><tbody>${assum}</tbody></table></div>
            ${ph}
            <div class="sec-t">Interpretasi</div><p class="txt">${esc(t.interpretasi)}</p>
            <div class="sec-t">Implikasi bisnis</div><p class="txt">${esc(t.implikasi)}</p>
            <div class="sec-t">Keterbatasan</div><ul class="lim">${t.keterbatasan.map(k => `<li>${esc(k)}</li>`).join("")}</ul>
          </div>
          <div><div class="sec-t">Visualisasi data uji</div><div class="chart" id="infChart${i}"></div></div>
        </div></article>`;
    }).join("");
    d.uji.forEach((t, i) => {
      if (t.status !== "ok") return;
      if (t.scatter_bin) {
        const s = t.scatter_bin;
        plot(`infChart${i}`, [{ type: "scatter", mode: "markers", x: s.map(r => r.x), y: s.map(r => r.y),
          marker: { size: s.map(r => 8 + 16 * Math.sqrt(r.n / Math.max(...s.map(q => q.n)))), color: seqColors(s.map(r => r.n)), line: { color: "#12102a", width: 2 } },
          customdata: s.map(r => num(r.n)), hovertemplate: "z-harga ≈ %{x:.2f}<br>rata-rata z-kuantitas: %{y:.3f}<br>n = %{customdata}<extra></extra>" }],
          { xaxis: { title: { text: "Harga (z-score dalam produk-cabang), dikelompokkan", font: { size: 11 } }, zeroline: true },
            yaxis: { title: { text: "Rata-rata z kuantitas/baris", font: { size: 11 } }, range: [-1, 1] }, margin: { l: 60, r: 10, t: 10, b: 50 } });
      } else {
        const ds = t.deskriptif;
        const isRp = t.judul.includes("nilai penjualan");
        plot(`infChart${i}`, [{ type: "box", orientation: "v", x: ds.map(g => short(g.kelompok)), q1: ds.map(g => g.q[1]), median: ds.map(g => g.q[2]), q3: ds.map(g => g.q[3]),
          lowerfence: ds.map(g => g.q[0]), upperfence: ds.map(g => g.q[4]), mean: ds.map(g => g.mean), sd: ds.map(g => g.std),
          marker: { color: "#A594F7" }, line: { color: "#A594F7", width: 1.5 }, fillcolor: "rgba(165,148,247,0.25)", boxmean: "sd", name: "" }],
          { yaxis: isRp ? rpAx(ds.map(g => [g.q[0], g.q[4]])) : { title: { text: "jumlah_pembelian / baris", font: { size: 11 } } }, showlegend: false, margin: { l: 60, r: 10, t: 10, b: 50 } });
      }
    });
  }

  // ================================================================== init
  async function init() {
    try {
      const m = state.meta = await api("meta");
      m.cabang.forEach((c, i) => state.cabangColor[c.kode_cabang] = CAT[i % CAT.length]);
      m.kategori.forEach((k, i) => state.katColor[k.kode_kategori] = CAT[i % CAT.length]);
      const st = $("dbStatus");
      st.textContent = m.import.ok ? `Database tervalidasi · ${num(m.import.tables.tr_penjualan.sqlite)} baris penjualan` : "Database belum tervalidasi";
      st.className = "db-status " + (m.import.ok ? "ok" : "bad");
      st.title = Object.entries(m.import.tables).map(([t, v]) => `${t}: sumber ${v.sumber} = SQLite ${v.sqlite}`).join("\n");
      $("srcName").textContent = m.import.source_file;
      $("footImport").textContent = `Diimpor ${m.import.imported_at.replace("T", " ")} · ${m.import.dialect} ${m.import.server_version} → SQLite`;
      ["fStart", "fEnd"].forEach(id => { $(id).min = m.date_range.min; $(id).max = m.date_range.max; $(id).addEventListener("change", onFilterChange); });
      ms.cabang = new MultiSelect($("fCabang"), "Semua cabang", onFilterChange);
      ms.kategori = new MultiSelect($("fKategori"), "Semua kategori", onFilterChange);
      ms.produk = new MultiSelect($("fProduk"), "Semua produk", onFilterChange);
      ms.satuan = new MultiSelect($("fSatuan"), "Semua satuan", onFilterChange);
      ms.cabang.setOptions(m.cabang.map(c => ({ value: c.kode_cabang, label: short(c.nama_cabang), hint: c.nama_propinsi })));
      ms.kategori.setOptions(m.kategori.map(k => ({ value: k.kode_kategori, label: k.nama_kategori })));
      ms.satuan.setOptions(m.satuan.map(s => ({ value: s, label: s, hint: `${m.produk.filter(p => p.kode_satuan === s).length} produk` })));
      refreshProdukOptions();
    } catch (e) { toast("Gagal memuat metadata: " + e.message); $("dbStatus").textContent = "API tidak tersedia"; $("dbStatus").className = "db-status bad"; return; }

    document.querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
    $("btnReset").addEventListener("click", resetFilters);
    document.querySelectorAll("#monthlyMode button").forEach(b => b.addEventListener("click", () => {
      document.querySelectorAll("#monthlyMode button").forEach(x => x.classList.toggle("on", x === b)); state.monthlyMode = b.dataset.v; renderMonthly(); }));
    document.querySelectorAll("#mapLayer button").forEach(b => b.addEventListener("click", () => {
      document.querySelectorAll("#mapLayer button").forEach(x => x.classList.toggle("on", x === b)); state.mapLayer = b.dataset.v;
      state.data.overview && renderMap(state.data.overview.map); }));
    $("satuanFokus").addEventListener("change", e => setSatuanFokus(e.target.value));
    $("hargaProduk").addEventListener("change", e => { state.hargaProduk = e.target.value; renderHarga(); });
    $("alphaSel").addEventListener("change", e => { state.alpha = e.target.value; loadTab("inferensia"); });
    let dt;
    $("detailSearch").addEventListener("input", e => { clearTimeout(dt); dt = setTimeout(() => { state.detail.q = e.target.value.trim(); state.detail.page = 1; loadDetail(); }, 350); });
    $("detailSize").addEventListener("change", e => { state.detail.size = +e.target.value; state.detail.page = 1; loadDetail(); });
    window.addEventListener("resize", () => map && map.invalidateSize());
    const initial = (location.hash || "").replace("#", "");
    showTab(["overview", "produk", "karyawan", "penjualan", "inferensia"].includes(initial) ? initial : "overview");
    document.querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => history.replaceState(null, "", "#" + b.dataset.tab)));
    window.addEventListener("hashchange", () => { const h = location.hash.replace("#", ""); if (h !== state.tab && document.querySelector(`.tab[data-tab="${h}"]`)) showTab(h); });
  }
  document.addEventListener("DOMContentLoaded", init);
})();
