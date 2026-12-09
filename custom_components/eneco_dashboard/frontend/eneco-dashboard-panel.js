/* =====================================================================
 * Eneco Dashboard: zijbalk-paneel voor Home Assistant
 * Kosten van een Eneco dynamisch stroomcontract per dag, week, maand en
 * afrekenperiode, plus de afrekenperiode tot nu opgebouwd als de jaarnota.
 * Alle data komt van de integratie via de websocket (eneco_dashboard/data).
 * ===================================================================== */

const POSTEN = [
  { k: "levering", naam: "Stroom (marktprijs)", kleur: "#ff922b", kleur2: "#e8590c" },
  { k: "teruglevering", naam: "Teruglevering (marktprijs)", kleur: "#38d9a9", kleur2: "#0ca678" },
  { k: "inkoopvergoeding", naam: "Inkoopvergoeding", kleur: "#ffd43b", kleur2: "#f59f00" },
  { k: "verkoopvergoeding", naam: "Verkoopvergoeding", kleur: "#e599f7", kleur2: "#ae3ec9" },
  { k: "energiebelasting", naam: "Energiebelasting", kleur: "#74c0fc", kleur2: "#1c7ed6" },
  { k: "vast", naam: "Vaste kosten", kleur: "#ced4da", kleur2: "#868e96" },
  { k: "vermindering", naam: "Vermindering energiebelasting", kleur: "#a9e34b", kleur2: "#5c940d" },
];
const ACCENT = "var(--eneco-accent, #d8f553)";
const TERUG = "#fab005";   // kleur van de terugleverprijs
const MAANDEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli",
  "augustus", "september", "oktober", "november", "december"];
const WEEKDAGEN = ["zondag", "maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag"];
const VERVERS_MS = 5 * 60 * 1000;

const euro = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" });
const euro5 = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR", minimumFractionDigits: 5, maximumFractionDigits: 5 });
const getal = (n, d = 0) => new Intl.NumberFormat("nl-NL", { minimumFractionDigits: d, maximumFractionDigits: d }).format(n);

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const datum = (iso) => { const [j, m, d] = iso.slice(0, 10).split("-").map(Number); return new Date(j, m - 1, d); };
const isoDag = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const kort = (iso) => { const d = datum(iso); return `${d.getDate()} ${MAANDEN[d.getMonth()].slice(0, 3)}`; };
const lang = (iso) => { const d = datum(iso); return `${d.getDate()} ${MAANDEN[d.getMonth()]} ${d.getFullYear()}`; };
const nlDatum = (iso) => { const d = datum(iso); return `${String(d.getDate()).padStart(2, "0")}-${String(d.getMonth() + 1).padStart(2, "0")}-${d.getFullYear()}`; };
const maandKort = (iso) => { const d = datum(iso); return `${MAANDEN[d.getMonth()].slice(0, 3)} ${d.getFullYear()}`; };
const dagErvoor = (iso) => { const d = datum(iso); d.setDate(d.getDate() - 1); return isoDag(d); };

function isoWeek(d) {
  const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
  const dag = t.getUTCDay() || 7;
  t.setUTCDate(t.getUTCDate() + 4 - dag);
  const jaarStart = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
  return [t.getUTCFullYear(), Math.ceil(((t - jaarStart) / 86400000 + 1) / 7)];
}

function postenVan(dag) {
  const p = dag.posten;
  return {
    levering: p.levering, teruglevering: p.teruglevering, inkoopvergoeding: p.inkoopvergoeding,
    verkoopvergoeding: p.verkoopvergoeding, energiebelasting: p.energiebelasting,
    vast: p.vaste_levering + p.systeembeheer, vermindering: p.vermindering,
  };
}

function groepeer(dagen, sleutel, label, titel = label) {
  const groepen = new Map();
  for (const dag of dagen) {
    const k = sleutel(dag);
    if (!groepen.has(k)) {
      groepen.set(k, { sleutel: k, label: label(dag), titel: titel(dag), van: dag.datum, tot: dag.datum, totaal: 0, afname: 0, terug: 0,
        posten: Object.fromEntries(POSTEN.map((p) => [p.k, 0])) });
    }
    const g = groepen.get(k);
    g.tot = dag.datum;
    g.totaal += dag.totaal;
    g.afname += dag.afname;
    g.terug += dag.terug;
    const p = postenVan(dag);
    for (const k2 of Object.keys(p)) g.posten[k2] += p[k2];
  }
  return [...groepen.values()];
}

const CSS = `
:host{display:block;min-height:100%;background:var(--primary-background-color);color:var(--primary-text-color);
  font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif)}
.balk{display:flex;align-items:center;gap:8px;height:56px;padding:0 12px;background:var(--app-header-background-color, var(--primary-color));
  color:var(--app-header-text-color, #fff);position:sticky;top:0;z-index:2}
.balk h1{font-size:20px;font-weight:400;margin:0;flex:1}
.balk button{background:none;border:1px solid currentColor;color:inherit;border-radius:16px;padding:4px 12px;cursor:pointer;font:inherit}
main{max-width:1200px;margin:0 auto;padding:16px;display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
main>*{min-width:0}
.kaart{background:var(--card-background-color);border-radius:var(--ha-card-border-radius,16px);box-shadow:var(--ha-card-box-shadow,none);
  border:1px solid var(--divider-color);padding:16px}
.kaart h2{font-size:16px;font-weight:500;margin:0 0 12px}
.sub{color:var(--secondary-text-color);font-size:13px}
main{container-type:inline-size}
.tegels{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
@container (min-width:560px){.tegels{grid-template-columns:repeat(4,minmax(0,1fr))}}
@container (min-width:940px){.tegels{grid-template-columns:repeat(var(--aantal,8),minmax(0,1fr))}}
@container (min-width:940px) and (max-width:1080px){.tegel .waarde{font-size:19px}}
.tegel{position:relative;overflow:hidden;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:14px;padding:11px 12px 11px 14px}
.tegel::before{content:"";position:absolute;inset:0 auto 0 0;width:4px;background:var(--tint,var(--divider-color))}
.tegel::after{content:"";position:absolute;inset:0;pointer-events:none;background:radial-gradient(120% 90% at 100% 0%,var(--tint,transparent),transparent 60%);opacity:.14}
.tegel .naam{font-size:12px;line-height:1.3;color:var(--secondary-text-color);letter-spacing:.2px;overflow-wrap:anywhere;hyphens:auto}
.tegel .waarde{font-size:21px;font-weight:600;margin-top:4px;font-variant-numeric:tabular-nums;letter-spacing:-.3px;white-space:nowrap}
.tegel .extra{font-size:11px;line-height:1.35;color:var(--secondary-text-color);margin-top:3px}
.tegel.terug .waarde{color:#2fb344} .tegel.bij .waarde{color:#f03e3e}
.knoppen{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:12px}
.knoppen button{border:1px solid var(--divider-color);background:none;color:var(--primary-text-color);border-radius:999px;padding:5px 14px;cursor:pointer;font:inherit;transition:background .2s,border-color .2s}
.knoppen button.actief{background:${ACCENT};border-color:transparent;color:#1b1b1b;font-weight:500}
.knoppen .nav{margin-left:auto;display:flex;align-items:center;gap:6px;white-space:nowrap}
svg{width:100%;height:auto;display:block}
svg text{fill:var(--secondary-text-color);font-size:11px}
.legenda{display:flex;flex-wrap:wrap;gap:6px 8px;font-size:12px;margin:12px 0 4px;color:var(--secondary-text-color)}
.legenda span{display:inline-flex;align-items:center;gap:6px;padding:3px 10px 3px 6px;border-radius:999px;background:var(--secondary-background-color)}
.legenda i{display:inline-block;width:10px;height:10px;border-radius:50%}
.tabel{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:6px 8px;border-bottom:1px solid var(--divider-color);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{font-weight:500;color:var(--secondary-text-color)}
tr.som td{font-weight:500;border-top:2px solid var(--divider-color)}
.nota h3{font-size:14px;font-weight:500;margin:16px 0 4px}
.nota td.oms{white-space:normal;text-align:left}
.melding{border-left:4px solid var(--warning-color,#f59f00);padding:8px 12px;background:var(--secondary-background-color);border-radius:4px;font-size:13px}
.uitleg{font-size:13px;color:var(--secondary-text-color);line-height:1.5}
details summary{cursor:pointer;font-weight:500}
.staaf{cursor:pointer;outline:none;-webkit-tap-highlight-color:transparent}
.staaf .vlak{fill:transparent}
.staaf:hover .seg{filter:brightness(1.12)}
.staaf:focus-visible .vlak{fill:${ACCENT};fill-opacity:.12}
.kader{fill:${ACCENT};fill-opacity:.07;stroke:${ACCENT};stroke-width:2}
.raster{stroke:var(--divider-color);stroke-dasharray:3 5}
.nul{stroke:${ACCENT};stroke-width:1.5;stroke-opacity:.9}
.punt{fill:var(--primary-text-color);stroke:var(--card-background-color);stroke-width:2}
.anim .seg{transform-box:fill-box;animation:groei .6s cubic-bezier(.2,.8,.2,1) both}
.anim .seg.pos{transform-origin:50% 100%} .anim .seg.neg{transform-origin:50% 0%}
.anim .punt{animation:verschijn .4s .45s both}
@keyframes groei{from{transform:scaleY(0)}to{transform:scaleY(1)}}
@keyframes verschijn{from{opacity:0}to{opacity:1}}
@media (prefers-reduced-motion:reduce){.anim .seg,.anim .punt{animation:none}}
.markt-kop{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:4px 12px;margin:4px 0 8px}
.markt-kop b{font-size:16px;font-weight:500} .markt-kop span{color:var(--secondary-text-color);font-size:13px}
.knoppen button:disabled{opacity:.4;cursor:default}
.gem{stroke:var(--secondary-text-color);stroke-dasharray:6 5;stroke-width:1.2;opacity:.8}
.kerncijfers{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:12px}
.kerncijfers div{border:1px solid var(--divider-color);border-radius:12px;padding:8px 10px;font-size:12px;color:var(--secondary-text-color)}
.kerncijfers b{display:block;font-size:16px;font-weight:600;color:var(--primary-text-color);font-variant-numeric:tabular-nums}
tr[data-sleutel]{cursor:pointer} tr.gekozen td{background:color-mix(in srgb,${ACCENT} 14%,transparent)}
.detail .balk{height:6px;border-radius:3px;margin-top:4px;background:var(--secondary-background-color);overflow:hidden}
.detail .balk b{display:block;height:100%;border-radius:3px}
.detail .post{flex:1;min-width:0}
.detail{max-width:640px;margin-top:12px;border:1px solid var(--divider-color);border-radius:16px;padding:14px 16px;background:linear-gradient(160deg,color-mix(in srgb,${ACCENT} 7%,transparent),transparent 55%)}
.detail .kop{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-bottom:8px}
.detail .kop b{font-size:15px;font-weight:500}
.detail .kop span{font-size:18px;font-weight:500;font-variant-numeric:tabular-nums}
.detail .rij{display:flex;justify-content:space-between;gap:8px;padding:5px 0;border-top:1px solid var(--divider-color);font-size:14px;font-variant-numeric:tabular-nums}
.detail .rij i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.detail .sub{margin-bottom:4px}
.detail .hint{font-size:12px;color:var(--secondary-text-color);margin-top:6px}
.detail .sectie{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-top:10px;padding:8px 0 4px;border-top:1px solid var(--divider-color);font-weight:600;font-size:14px;font-variant-numeric:tabular-nums}
.detail .sectie i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.terug-lijn{fill:none;stroke:${TERUG};stroke-width:2.2;stroke-linejoin:round;stroke-linecap:round}
.terug-punt{fill:${TERUG};stroke:var(--card-background-color);stroke-width:1.5}
.anim .terug-lijn,.anim .terug-punt{animation:verschijn .4s .4s both}
.kc-titel{display:flex;align-items:center;gap:6px;margin:14px 0 -4px;font-size:13px;font-weight:600;color:var(--secondary-text-color)}
.kc-titel i{display:inline-block;width:10px;height:10px;border-radius:3px}
`;

class EnecoDashboardPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._fout = null;
    this._weergave = "maand";
    this._maand = null;   // geselecteerde maand (YYYY-MM) in de dagweergave
    this._selectie = null; // aangetikte staaf (sleutel van de groep); leeg = meest recente
    this._animeer = true;  // staven laten groeien bij laden en wisselen van weergave
    this._marktDag = "vandaag"; // markt-tab: vandaag of morgen
    this._marktUur = null;      // aangetikt uur in de markt-tab
    this._bezig = false;
  }

  set hass(h) {
    const eerste = !this._hass;
    this._hass = h;
    if (this._menu) this._menu.hass = h;
    if (eerste) this._laad(false);
  }

  set narrow(n) { this._narrow = n; if (this._menu) this._menu.narrow = n; }
  set panel(p) { this._panel = p; }

  connectedCallback() {
    this._timer = setInterval(() => this._laad(false), VERVERS_MS);
    if (this._hass && !this._data) this._laad(false);
  }

  disconnectedCallback() { clearInterval(this._timer); }

  async _laad(vernieuwen) {
    if (!this._hass || this._bezig) return;
    this._bezig = true;
    this._teken();
    try {
      this._data = await this._hass.callWS({ type: "eneco_dashboard/data", vernieuwen });
      this._fout = null;
    } catch (err) {
      this._fout = err?.message || String(err);
    }
    this._bezig = false;
    this._teken();
  }

  /* ------------------------------------------------------------ tekenen */

  _teken() {
    const root = this.shadowRoot;
    if (!root.querySelector(".balk")) {
      root.innerHTML = `<style>${CSS}</style><div class="balk"><span class="menu"></span><h1>Eneco</h1>
        <button class="ververs">Vernieuwen</button></div><main></main>`;
      this._menu = document.createElement("ha-menu-button");
      this._menu.hass = this._hass;
      this._menu.narrow = this._narrow;
      root.querySelector(".menu").appendChild(this._menu);
      root.querySelector(".ververs").addEventListener("click", () => this._laad(true));
    }
    root.querySelector(".ververs").textContent = this._bezig ? "Bezig…" : "Vernieuwen";
    const main = root.querySelector("main");
    if (this._fout) { main.innerHTML = `<div class="kaart melding">Kon de gegevens niet ophalen: ${esc(this._fout)}</div>`; return; }
    if (!this._data || !this._data.dagen) { main.innerHTML = `<div class="kaart">Gegevens laden…</div>`; return; }
    main.innerHTML = this._kop() + this._tegels() + this._grafiekKaart() + this._nota() + this._happypower() + this._kwaliteit() + this._toelichting();
    main.querySelectorAll("[data-weergave]").forEach((b) => b.addEventListener("click", () => { this._weergave = b.dataset.weergave; this._selectie = null; this._animeer = true; this._teken(); }));
    main.querySelectorAll("[data-maand]").forEach((b) => b.addEventListener("click", () => { this._maand = b.dataset.maand; this._selectie = null; this._animeer = true; this._teken(); }));
    this._animeer = false;
    main.querySelectorAll("[data-marktdag]").forEach((b) => b.addEventListener("click", () => {
      if (b.disabled) return;
      this._marktDag = b.dataset.marktdag; this._marktUur = null; this._animeer = true; this._teken();
    }));
    main.querySelectorAll("[data-uur]").forEach((el) => {
      const kies = () => { const y = window.scrollY; this._marktUur = el.dataset.uur; this._teken(); window.scrollTo(0, y); };
      el.addEventListener("click", kies);
      el.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); kies(); } });
    });
    main.querySelectorAll("[data-sleutel]").forEach((el) => {
      const kies = () => {
        const y = window.scrollY;
        this._selectie = el.dataset.sleutel;
        this._teken();
        window.scrollTo(0, y);
        this.shadowRoot.querySelector(".detail")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
      };
      el.addEventListener("click", kies);
      el.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); kies(); } });
    });
  }

  _kop() {
    const p = this._data.periode;
    const bijgewerkt = this._data.bijgewerkt ? new Date(this._data.bijgewerkt).toLocaleString("nl-NL", { dateStyle: "short", timeStyle: "short" }) : "";
    const v = this._data.verbruik;
    return `<div class="kaart"><h2>Afrekenperiode ${lang(p.begin)} t/m ${lang(dagErvoor(p.eind))}</h2>
      <div class="sub">Bijgewerkt ${esc(bijgewerkt)} · afname ${getal(v.afname_kwh)} kWh · teruglevering ${getal(v.terug_kwh)} kWh
      · systeembeheer: ${esc(this._data.systeembeheerder || "")}</div></div>`;
  }

  _tegels() {
    const dagen = this._data.dagen;
    const vandaag = isoDag(new Date());
    const [wj, wn] = isoWeek(new Date());
    const maand = vandaag.slice(0, 7);
    const som = (f) => dagen.filter(f).reduce((s, d) => s + d.totaal, 0);
    const t = this._data.termijnen;
    const res = this._data.resultaat;
    const hp = this._data.happypower || { aan: false };
    const tegel = (naam, waarde, extra = "", klasse = "", tint = "#74c0fc") =>
      `<div class="tegel ${klasse}" style="--tint:${tint}"><div class="naam">${naam}</div><div class="waarde">${waarde}</div><div class="extra">${extra}</div></div>`;
    const aantal = hp.aan ? 8 : 6;
    return `<div class="tegels" style="--aantal:${aantal}">
      ${tegel("Vandaag", euro.format(som((d) => d.datum === vandaag)), "tot nu", "", "#ff922b")}
      ${tegel("Deze week", euro.format(som((d) => { const [j, n] = isoWeek(datum(d.datum)); return j === wj && n === wn; })), `week ${wn}`, "", "#ffd43b")}
      ${tegel("Deze maand", euro.format(som((d) => d.datum.startsWith(maand))), MAANDEN[new Date().getMonth()], "", "#74c0fc")}
      ${tegel("Periode tot nu", euro.format(this._data.nota.totaal), "zoals de jaarnota", "", "#d8f553")}
      ${hp.aan ? tegel("HappyPower-uren", `${getal(hp.uren, 1)} uur`,
        `${hp.gebruikt}/${hp.momenten} momenten · ${getal(hp.kwh_korting, 1)} kWh`, "", "#f783ac") : ""}
      ${hp.aan ? tegel("HappyPower-korting", euro.format(hp.korting),
        `op de jaarnota · ${maandKort(hp.nota_maanden.van)} – ${maandKort(hp.nota_maanden.tot)}`, "terug", "#f783ac") : ""}
      ${tegel("Termijnen betaald", euro.format(t.betaald), `${t.aantal} × ${euro.format(t.bedrag)}`, "", "#ced4da")}
      ${tegel(res >= 0 ? "Je krijgt terug" : "Je betaalt bij", euro.format(Math.abs(res)), "als de periode nu eindigt", res >= 0 ? "terug" : "bij", res >= 0 ? "#51cf66" : "#ff6b6b")}
    </div>`;
  }

  _groepen() {
    const dagen = this._data.dagen;
    if (this._weergave === "dag") {
      const maanden = [...new Set(dagen.map((d) => d.datum.slice(0, 7)))];
      if (!this._maand || !maanden.includes(this._maand)) this._maand = maanden[maanden.length - 1];
      const selectie = dagen.filter((d) => d.datum.startsWith(this._maand));
      return { maanden, groepen: groepeer(selectie, (d) => d.datum, (d) => kort(d.datum), (d) => `${WEEKDAGEN[datum(d.datum).getDay()]} ${lang(d.datum)}`) };
    }
    if (this._weergave === "week") {
      return { groepen: groepeer(dagen, (d) => isoWeek(datum(d.datum)).join("-"), (d) => `wk ${isoWeek(datum(d.datum))[1]}`, (d) => `Week ${isoWeek(datum(d.datum))[1]}`) };
    }
    return { groepen: groepeer(dagen, (d) => d.datum.slice(0, 7), (d) => { const x = datum(d.datum); return `${MAANDEN[x.getMonth()].slice(0, 3)} ${String(x.getFullYear()).slice(2)}`; },
      (d) => { const x = datum(d.datum); return `${MAANDEN[x.getMonth()][0].toUpperCase()}${MAANDEN[x.getMonth()].slice(1)} ${x.getFullYear()}`; }) };
  }

  _grafiekKaart() {
    const knop = (w, naam) => `<button data-weergave="${w}" class="${this._weergave === w ? "actief" : ""}">${naam}</button>`;
    const knoppen = `${knop("dag", "Dag")}${knop("week", "Week")}${knop("maand", "Maand")}${knop("markt", "Markt")}`;
    if (this._weergave === "markt") return this._marktKaart(knoppen);
    const { maanden, groepen } = this._groepen();
    let nav = "";
    if (maanden) {
      const i = maanden.indexOf(this._maand);
      const naamMaand = (m) => `${MAANDEN[Number(m.slice(5)) - 1]} ${m.slice(0, 4)}`;
      nav = `<span class="nav">
        ${i > 0 ? `<button data-maand="${maanden[i - 1]}">‹</button>` : ""}
        <span>${naamMaand(this._maand)}</span>
        ${i < maanden.length - 1 ? `<button data-maand="${maanden[i + 1]}">›</button>` : ""}</span>`;
    }
    return `<div class="kaart"><div class="knoppen">${knoppen}${nav}</div>
      ${this._grafiek(groepen)}
      ${this._detail(groepen)}
      <div class="legenda">${POSTEN.map((p) => `<span><i style="background:${p.kleur}"></i>${p.naam}</span>`).join("")}
        <span><i style="background:var(--primary-text-color);box-shadow:0 0 0 2px var(--card-background-color) inset"></i>Totaal</span></div>
      ${this._tabel(groepen)}</div>`;
  }

  _grafiek(groepen) {
    if (!groepen.length) return `<div class="sub">Nog geen gegevens in deze periode.</div>`;
    const B = Math.round(Math.max(340, Math.min(900, (this.clientWidth || 900) - 64))), H = 280, L = 56, R = 8, T = 16, O = 30;
    let max = 0, min = 0;
    for (const g of groepen) {
      let pos = 0, neg = 0;
      for (const p of POSTEN) { const v = g.posten[p.k]; if (v > 0) pos += v; else neg += v; }
      max = Math.max(max, pos, g.totaal); min = Math.min(min, neg, g.totaal);
    }
    if (max === min) max = min + 1;
    const stap = this._stap((max - min) / 5);
    max = Math.ceil(max / stap) * stap; min = Math.floor(min / stap) * stap;
    const y = (v) => T + (max - v) / (max - min) * (H - T - O);
    const bw = (B - L - R) / groepen.length;
    const y0 = y(0);
    const defs = POSTEN.map((p) => `<linearGradient id="kl-${p.k}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="${p.kleur}"/><stop offset="1" stop-color="${p.kleur2}"/></linearGradient>`).join("")
      + `<filter id="gloed" x="-40%" y="-20%" width="180%" height="140%"><feGaussianBlur stdDeviation="4" result="b"/>
         <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>`;
    let raster = "", staven = "", labels = "";
    for (let v = min; v <= max + 1e-9; v += stap) {
      if (Math.abs(v) > 1e-9) raster += `<line class="raster" x1="${L}" x2="${B - R}" y1="${y(v)}" y2="${y(v)}"/>`;
      raster += `<text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${euro.format(v).replace(",00", "")}</text>`;
    }
    const elke = Math.ceil(groepen.length / Math.max(4, Math.floor(B / 56)));
    const gekozenSleutel = this._gekozen(groepen);
    let kader = "";
    groepen.forEach((g, i) => {
      const w = Math.min(bw * 0.62, 44), x = L + i * bw + (bw - w) / 2;
      let pos = 0, neg = 0, segs = "";
      for (const p of POSTEN) {
        const v = g.posten[p.k];
        if (Math.abs(v) < 1e-6) continue;
        const van = v > 0 ? pos : neg, tot = van + v;
        if (v > 0) pos = tot; else neg = tot;
        segs += `<rect class="seg ${v > 0 ? "pos" : "neg"}" x="${x}" width="${w}" y="${Math.min(y(van), y(tot))}"
          height="${Math.max(0.6, Math.abs(y(van) - y(tot)))}" fill="url(#kl-${p.k})" style="animation-delay:${Math.min(i * 18, 360)}ms"/>`;
      }
      const top = y(pos), bodem = y(neg);
      const tip = [`${g.titel}: ${euro.format(g.totaal)}`, ...POSTEN.map((p) => `${p.naam}: ${euro.format(g.posten[p.k])}`)].join("\n");
      // alleen de buitenste boven- en onderkant van de hele staaf licht afronden (vaste verhouding,
      // zodat smalle en brede staven er hetzelfde uitzien); geen afronding bij de nullijn of tussen posten
      const rx = Math.min(w * 0.14, 5, (bodem - top) / 2);
      const clip = `<clipPath id="cp-${i}"><rect x="${x}" y="${top}" width="${w}" height="${Math.max(0, bodem - top)}" rx="${rx}"/></clipPath>`;
      if (g.sleutel === gekozenSleutel) {
        const pad = Math.min(8, (bw - w) / 2 + 2);
        kader = `<rect class="kader" filter="url(#gloed)" x="${x - pad}" y="${Math.min(top, y(g.totaal)) - 8}" width="${w + 2 * pad}"
          height="${Math.max(bodem, y(g.totaal)) - Math.min(top, y(g.totaal)) + 16}" rx="${Math.min(w * 0.14, 5) + pad}"/>`;
      }
      staven += `<g class="staaf${g.sleutel === gekozenSleutel ? " gekozen" : ""}" data-sleutel="${esc(g.sleutel)}" role="button" tabindex="0" aria-label="${esc(g.titel)}: ${euro.format(g.totaal)}">
        <title>${esc(tip)}</title><defs>${clip}</defs>
        <rect class="vlak" x="${L + i * bw}" y="${T}" width="${bw}" height="${H - T - O}" rx="6"/>
        <g clip-path="url(#cp-${i})">${segs}</g>
        <circle class="punt" cx="${x + w / 2}" cy="${y(g.totaal)}" r="${Math.max(3, Math.min(5, w / 5))}"/></g>`;
      if (i % elke === 0) labels += `<text x="${x + w / 2}" y="${H - 9}" text-anchor="middle">${esc(g.label)}</text>`;
    });
    const anim = this._animeer ? " anim" : "";
    return `<svg class="grafiek${anim}" viewBox="0 0 ${B} ${H}" role="img" aria-label="Kosten per periode">
      <defs>${defs}</defs>${raster}${kader}
      <line class="nul" x1="${L}" x2="${B - R}" y1="${y0}" y2="${y0}"/>${staven}${labels}</svg>`;
  }

  _marktKaart(knoppen) {
    const m = this._data.markt || { vandaag: [], morgen: [] };
    const heeftMorgen = (m.morgen || []).length > 0;
    if (this._marktDag === "morgen" && !heeftMorgen) this._marktDag = "vandaag";
    const uren = m[this._marktDag] || [];
    const iso = this._marktDag === "morgen" ? m.datum_morgen : m.datum_vandaag;
    const dagknop = (k, naam, uit = false) =>
      `<button data-marktdag="${k}" class="${this._marktDag === k ? "actief" : ""}" ${uit ? "disabled" : ""}>${naam}</button>`;
    const sub = `<span class="nav">${dagknop("vandaag", "Vandaag")}${dagknop("morgen", "Morgen", !heeftMorgen)}</span>`;
    const hint = heeftMorgen ? "" : `<div class="sub">De prijzen van morgen verschijnen meestal rond 13:00.</div>`;
    if (!uren.length) {
      return `<div class="kaart"><div class="knoppen">${knoppen}${sub}</div>${hint}
        <div class="sub">Nog geen uurprijzen voor deze dag.</div></div>`;
    }
    const gem = uren.reduce((a, u) => a + u.totaal, 0) / uren.length;
    const tijd = (u) => `${u.uur}:00 – ${String((Number(u.uur) + 1) % 24).padStart(2, "0")}:00`;
    const cijfers = (veld, titel, kleur, laagNaam, hoogNaam) => {
      const laag = uren.reduce((a, u) => (u[veld] < a[veld] ? u : a));
      const hoog = uren.reduce((a, u) => (u[veld] > a[veld] ? u : a));
      const g = uren.reduce((a, u) => a + u[veld], 0) / uren.length;
      return `<div class="kc-titel"><i style="background:${kleur}"></i>${titel}</div><div class="kerncijfers">
        <div>${laagNaam}<b>${euro5.format(laag[veld])}</b>${tijd(laag)}</div>
        <div>Gemiddeld<b>${euro5.format(g)}</b>${uren.length} uur</div>
        <div>${hoogNaam}<b>${euro5.format(hoog[veld])}</b>${tijd(hoog)}</div></div>`;
    };
    const allesGesaldeerd = uren.every((u) => this._terugInfo(u).salderen);
    const kern = allesGesaldeerd
      ? cijfers("totaal", "Afname en teruglevering (salderen)", "#20c997", "Laagste", "Hoogste")
      : cijfers("totaal", "Afname", "#20c997", "Goedkoopst", "Duurst") + cijfers("terug", "Teruglevering", TERUG, "Laagste", "Hoogste");
    return `<div class="kaart"><div class="knoppen">${knoppen}${sub}</div>
      <div class="markt-kop"><b>${WEEKDAGEN[datum(iso).getDay()]} ${lang(iso)}</b></div>
      ${hint}${this._marktGrafiek(uren, gem)}${this._marktDetail(uren)}
      ${kern}</div>`;
  }

  _terugInfo(u) {
    const salderen = u.salderen ?? (!!this._data.saldering_tot && u.start.slice(0, 10) < this._data.saldering_tot);
    const verkoop = u.verkoopvergoeding ?? (salderen ? 0 : u.markt_incl - u.terug);
    return { salderen, verkoop };
  }

  _marktGekozen(uren) {
    if (this._marktUur && uren.some((u) => u.start === this._marktUur)) return this._marktUur;
    if (this._marktDag === "vandaag") {
      const nu = Date.now();
      const huidig = uren.find((u) => { const t = new Date(u.start).getTime(); return t <= nu && nu < t + 3600e3; });
      if (huidig) return huidig.start;
    }
    return uren.reduce((a, u) => (u.totaal < a.totaal ? u : a)).start;   // morgen: goedkoopste uur
  }

  _marktGrafiek(uren, gem) {
    const B = Math.round(Math.max(340, Math.min(900, (this.clientWidth || 900) - 64))), H = 236, L = 56, R = 8, T = 16, O = 22;
    const waarden = uren.flatMap((u) => [u.totaal, u.terug]);
    let max = Math.max(0, ...waarden), min = Math.min(0, ...waarden);
    if (max === min) max = min + 0.1;
    const stap = this._stap((max - min) / 4);
    max = Math.ceil(max / stap) * stap; min = Math.floor(min / stap) * stap;
    const y = (v) => T + (max - v) / (max - min) * (H - T - O);
    const bw = (B - L - R) / uren.length;
    const gesorteerd = [...uren].sort((a, b) => a.totaal - b.totaal);
    const duur = new Set(gesorteerd.slice(-5).map((u) => u.start));
    const gekozen = this._marktGekozen(uren);
    const nu = Date.now();
    let raster = "", staven = "", labels = "", lijn = "", punten = "";
    const allesGesaldeerd = uren.every((u) => this._terugInfo(u).salderen);
    for (let v = min; v <= max + 1e-9; v += stap) {
      raster += `<line class="${Math.abs(v) < 1e-9 ? "nul" : "raster"}" x1="${L}" x2="${B - R}" y1="${y(v)}" y2="${y(v)}"/>
        <text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${euro.format(v)}</text>`;
    }
    const elke = Math.ceil(uren.length / Math.max(6, Math.floor(B / 34)));
    uren.forEach((u, i) => {
      const w = Math.min(bw * 0.64, 30), x = L + i * bw + (bw - w) / 2;
      const top = y(Math.max(u.totaal, 0)), bodem = y(Math.min(u.totaal, 0));
      const rx = Math.min(w * 0.14, 5, (bodem - top) / 2);
      const kleur = u.start === gekozen ? "grijs" : duur.has(u.start) ? "rood" : "groen";
      const lopend = new Date(u.start).getTime() <= nu && nu < new Date(u.start).getTime() + 3600e3;
      const tip = `${u.uur}:00 · afname ${euro5.format(u.totaal)}/kWh · teruglevering ${euro5.format(u.terug)}/kWh\nMarktprijs (incl. btw): ${euro5.format(u.markt_incl)}\nOverheidsheffingen: ${euro5.format(u.energiebelasting)}\nInkoopvergoeding: ${euro5.format(u.inkoopvergoeding)}`;
      staven += `<g class="staaf" data-uur="${esc(u.start)}" role="button" tabindex="0" aria-label="${u.uur}:00 ${euro5.format(u.totaal)} per kWh">
        <title>${esc(tip)}</title><rect class="vlak" x="${L + i * bw}" y="${T}" width="${bw}" height="${H - T - O}" rx="4"/>
        <rect class="seg ${u.totaal >= 0 ? "pos" : "neg"}" x="${x}" y="${top}" width="${w}" height="${Math.max(0.8, bodem - top)}" rx="${rx}"
          fill="url(#kl-${kleur})" style="animation-delay:${Math.min(i * 15, 360)}ms"/>
        ${lopend ? `<circle class="punt" cx="${x + w / 2}" cy="${top - 7}" r="3"/>` : ""}</g>`;
      if (i % elke === 0) labels += `<text x="${x + w / 2}" y="${H - O + 16}" text-anchor="middle">${u.uur}</text>`;
      // terugleverprijs als trap: een streepje over de breedte van het uur, verbonden met het volgende uur
      const ty = y(u.terug).toFixed(1), x0 = (L + i * bw + 1).toFixed(1), x1 = (L + (i + 1) * bw - 1).toFixed(1);
      lijn += `${i ? "L" : "M"}${x0},${ty} L${x1},${ty} `;
      if (!allesGesaldeerd) punten += `<circle class="terug-punt" cx="${x + w / 2}" cy="${ty}" r="2.6"/>`;
    });
    const terugLaag = allesGesaldeerd ? ""
      : `<path class="terug-lijn" d="${lijn}"/>${punten}`;
    const defs = `<linearGradient id="kl-groen" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#38d9a9"/><stop offset="1" stop-color="#0ca678"/></linearGradient>
      <linearGradient id="kl-rood" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ff6b6b"/><stop offset="1" stop-color="#c92a2a"/></linearGradient>
      <linearGradient id="kl-grijs" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ced4da"/><stop offset="1" stop-color="#868e96"/></linearGradient>`;
    return `<svg class="grafiek${this._animeer ? " anim" : ""}" viewBox="0 0 ${B} ${H}" role="img" aria-label="Uurprijzen">
      <defs>${defs}</defs>${raster}<line class="gem" x1="${L}" x2="${B - R}" y1="${y(gem)}" y2="${y(gem)}"/>${staven}${terugLaag}${labels}</svg>
      <div class="legenda"><span><i style="background:#20c997"></i>Afname</span><span><i style="background:#f03e3e"></i>Duurste uren</span>
        <span><i style="background:${TERUG};border-radius:2px;height:3px"></i>${allesGesaldeerd ? "Teruglevering = afname (salderen)" : "Teruglevering"}</span>
        <span><i style="background:#adb5bd"></i>Gekozen uur</span>
        <span><i style="background:transparent;border:1.5px dashed var(--secondary-text-color)"></i>Gemiddelde afname</span>
        <span><i style="background:var(--primary-text-color)"></i>Nu</span></div>`;
  }

  _marktDetail(uren) {
    const u = uren.find((x) => x.start === this._marktGekozen(uren));
    if (!u) return "";
    const eind = String((Number(u.uur) + 1) % 24).padStart(2, "0");
    const delen = [
      { naam: "Marktprijs (incl. btw)", v: u.markt_incl, kleur: "#38d9a9", kleur2: "#0ca678", extra: `excl. btw ${euro5.format(u.markt)}` },
      { naam: "Overheidsheffingen", v: u.energiebelasting, kleur: "#74c0fc", kleur2: "#1c7ed6" },
      { naam: "Inkoopvergoeding", v: u.inkoopvergoeding, kleur: "#ffd43b", kleur2: "#f59f00" },
    ];
    const { salderen, verkoop } = this._terugInfo(u);
    const terugDelen = salderen ? [] : [
      { naam: "Marktprijs (incl. btw)", v: u.markt_incl, kleur: "#38d9a9", kleur2: "#0ca678" },
      { naam: "Verkoopvergoeding", v: -verkoop, kleur: "#ffa8a8", kleur2: "#e03131" },
    ];
    const grootste = Math.max(...delen.concat(terugDelen).map((d) => Math.abs(d.v)), 0.0001);
    const rij = (d) => `<div class="rij"><span class="post"><i style="background:${d.kleur}"></i>${d.naam}
        ${d.extra ? `<span class="sub"> · ${d.extra}</span>` : ""}
        <div class="balk"><b style="width:${(Math.abs(d.v) / grootste * 100).toFixed(1)}%;background:linear-gradient(90deg,${d.kleur},${d.kleur2})"></b></div></span>
        <span>${euro5.format(d.v)}</span></div>`;
    return `<div class="detail" aria-live="polite">
      <div class="kop"><b>${u.uur}:00 – ${eind}:00</b><span></span></div>
      <div class="sectie"><span><i style="background:#20c997"></i>Afname</span><span>${euro5.format(u.totaal)}/kWh</span></div>
      ${delen.map(rij).join("")}
      <div class="sectie"><span><i style="background:${TERUG}"></i>Teruglevering</span><span>${euro5.format(u.terug)}/kWh</span></div>
      ${terugDelen.map(rij).join("")}
      <div class="hint">${salderen ? "Tot 1 januari 2027 krijg je voor teruglevering hetzelfde uurtarief als voor afname (salderen)."
        : "Teruglevering: marktprijs incl. btw min verkoopvergoeding. Zonder salderen krijg je geen energiebelasting terug."} Tik of klik op een staaf voor een ander uur.</div>
    </div>`;
  }

  _gekozen(groepen) {
    if (this._selectie && groepen.some((g) => g.sleutel === this._selectie)) return this._selectie;
    return groepen.length ? groepen[groepen.length - 1].sleutel : null;
  }

  _detail(groepen) {
    const g = groepen.find((x) => x.sleutel === this._gekozen(groepen));
    if (!g) return "";
    const periode = g.van === g.tot ? "" : `${lang(g.van)} t/m ${lang(g.tot)}`;
    const zichtbaar = POSTEN.filter((p) => Math.abs(g.posten[p.k]) >= 0.005);
    const grootste = Math.max(...zichtbaar.map((p) => Math.abs(g.posten[p.k])), 0.01);
    const rijen = zichtbaar.map((p) => `<div class="rij"><span class="post"><i style="background:${p.kleur}"></i>${p.naam}
        <div class="balk"><b style="width:${(Math.abs(g.posten[p.k]) / grootste * 100).toFixed(1)}%;background:linear-gradient(90deg,${p.kleur},${p.kleur2})"></b></div></span>
        <span>${euro.format(g.posten[p.k])}</span></div>`).join("");
    return `<div class="detail" aria-live="polite">
      <div class="kop"><b>${esc(g.titel)}</b><span>${euro.format(g.totaal)}</span></div>
      ${periode ? `<div class="sub">${periode}</div>` : ""}
      <div class="rij"><span>Afname</span><span>${getal(g.afname, 2)} kWh</span></div>
      <div class="rij"><span>Teruglevering</span><span>${getal(g.terug, 2)} kWh</span></div>
      ${rijen}
      <div class="hint">Tik of klik op een staaf voor een andere ${this._weergave === "dag" ? "dag" : this._weergave === "week" ? "week" : "maand"}.</div>
    </div>`;
  }

  _stap(ruw) {
    const macht = Math.pow(10, Math.floor(Math.log10(Math.max(ruw, 0.01))));
    for (const f of [1, 2, 2.5, 5, 10]) if (f * macht >= ruw) return f * macht;
    return 10 * macht;
  }

  _tabel(groepen) {
    const som = groepeer(this._data.dagen.filter((d) => groepen.some((g) => d.datum >= g.van && d.datum <= g.tot)), () => "x", () => "Totaal")[0];
    const gekozen = this._gekozen(groepen);
    const rij = (g, klasse = "") => `<tr class="${klasse}${klasse ? "" : g.sleutel === gekozen ? " gekozen" : ""}"${klasse ? "" : ` data-sleutel="${esc(g.sleutel)}"`}><td>${esc(g.label)}</td><td>${getal(g.afname, 1)}</td><td>${getal(g.terug, 1)}</td>
      ${POSTEN.map((p) => `<td>${euro.format(g.posten[p.k])}</td>`).join("")}<td><b>${euro.format(g.totaal)}</b></td></tr>`;
    return `<div class="tabel"><table><thead><tr><th>Periode</th><th>Afname kWh</th><th>Terug kWh</th>
      ${POSTEN.map((p) => `<th>${p.naam}</th>`).join("")}<th>Totaal</th></tr></thead>
      <tbody>${[...groepen].reverse().map((g) => rij(g)).join("")}${som ? rij(som, "som") : ""}</tbody></table></div>`;
  }

  _nota() {
    const n = this._data.nota;
    const t = this._data.termijnen;
    const regel = (r) => {
      const aantal = r.eenheid === "kWh" ? `${getal(r.aantal, Number.isInteger(r.aantal) ? 0 : 2)} kWh` : r.eenheid === "maand" ? `${getal(r.aantal, 3)} maand`
        : r.eenheid === "jaar" ? `${getal(r.aantal, 3)} jaar` : `${getal(r.aantal, 2)} dagen`;
      return `<tr><td class="oms">${esc(r.omschrijving)}</td><td>${nlDatum(r.van)} tot ${nlDatum(r.tot)}</td><td>${aantal}</td>
        <td>× ${euro5.format(r.tarief)}</td><td>${euro.format(r.bedrag)}</td></tr>`;
    };
    const secties = n.secties.map((s) => `<h3>${esc(s.naam)}</h3><div class="tabel"><table><tbody>
      ${s.regels.filter((r) => r.aantal || r.bedrag).map(regel).join("")}
      <tr class="som"><td colspan="4">Totaal ${esc(s.naam.toLowerCase())}</td><td>${euro.format(s.totaal)}</td></tr></tbody></table></div>`).join("");
    const res = this._data.resultaat;
    return `<div class="kaart nota"><details open><summary>Afrekenperiode tot nu, opgebouwd als de jaarnota</summary>
      ${secties}
      <div class="tabel"><table><tbody>
        <tr class="som"><td>Totale kosten (incl. btw)</td><td>${euro.format(n.totaal)}</td></tr>
        <tr><td>In rekening gebrachte termijnbedragen (${t.aantal} × ${euro.format(t.bedrag)})</td><td>${euro.format(-t.betaald)}</td></tr>
        <tr class="som"><td>${res >= 0 ? "Teveel betaald, je krijgt terug" : "Te weinig betaald, je betaalt bij"}</td><td>${euro.format(Math.abs(res))}</td></tr>
      </tbody></table></div>
      <p class="uitleg">Som van de dagoverzichten: ${euro.format(n.som_dagen)} · verschil met de nota: ${euro.format(n.correctie)}.
      De dagoverzichten rekenen teruglevering tijdens het salderen tegen het volledige uurtarief. De nota verdeelt overschotten
      oudste-eerst over de maanden en rondt af op hele kWh, zoals Eneco dat doet.${n.netto_teruglevering_kwh > 0 ? ` Netto teruglevering in de salderingsperiode: ${getal(n.netto_teruglevering_kwh)} kWh.` : ""}</p>
      </details></div>`;
  }

  _happypower() {
    const hp = this._data.happypower;
    if (!hp || !hp.aan) return "";
    const rijen = [...hp.per_maand].reverse().map((m) => `<tr><td>${esc(m.naam)}${m.voorlopig ? " <span class=\"sub\">(loopt nog)</span>" : ""}</td>
      <td>${m.gebruikt}/${m.momenten}</td><td>${getal(m.kwh, 2)} kWh</td><td>${getal(m.kwh_korting, 2)} kWh</td>
      <td>${euro5.format(m.tarief)}</td><td><b>${euro.format(m.korting)}</b></td></tr>`).join("");
    const v = hp.volgende;
    const bron = hp.bron === "agenda" ? `uit de agenda${hp.agenda ? ` (${esc(hp.agenda)})` : ""}` : "vast moment uit de instellingen";
    const volgende = v ? `<p class="uitleg">Volgende moment: <b>${WEEKDAGEN[datum(v.start).getDay()]} ${lang(v.start)}, ${v.start.slice(11, 16)}–${v.eind.slice(11, 16)}</b> · ${bron}.</p>`
      : `<p class="uitleg">Geen HappyPower-moment in de komende twee weken gevonden (${bron}).</p>`;
    const agendaFout = hp.agenda_fout === "niet_bereikbaar"
      ? `<div class="melding">De HappyPower-agenda is nu niet te lezen; het dashboard rekent met de momenten die het eerder uit de agenda heeft bewaard.</div>`
      : hp.agenda_fout === "geen_agenda" ? `<div class="melding">HappyPower staat op 'Volg de agenda', maar er is geen agenda gekozen. Kies die via Configureren.</div>` : "";
    const schatting = hp.schattingen
      ? `<p class="uitleg">${hp.schattingen} moment(en) zijn geschat uit uurtotalen, omdat de kwartierdata van toen niet meer beschikbaar was.
         Nieuwe momenten worden per kwartier gemeten en bewaard.</p>` : "";
    const klokuur = hp.per_klokuur
      ? `<p class="uitleg">${hp.per_klokuur} moment(en) zijn per klokuur getoetst (tot 2,5 kWh per uur): ze zijn
         gemeten vóór het dashboard per kwartier rekende, of alleen uit uurtotalen bekend. Eneco toetst per kwartier,
         dus bij ongelijk verbruik binnen een uur kan de werkelijke korting daar iets lager uitvallen.</p>` : "";
    return `<div class="kaart"><details><summary>HappyPower per maand</summary>
      ${volgende}${agendaFout}
      <div class="tabel"><table><thead><tr><th>Maand</th><th>Momenten</th><th>Afname</th><th>Met korting</th><th>Gem. tarief</th><th>Korting</th></tr></thead>
      <tbody>${rijen}<tr class="som"><td>Totaal</td><td>${hp.gebruikt}/${hp.momenten}</td><td>${getal(hp.kwh, 2)} kWh</td>
      <td>${getal(hp.kwh_korting, 2)} kWh</td><td></td><td>${euro.format(hp.korting)}</td></tr></tbody></table></div>
      <p class="uitleg">Korting op de stroom die je tijdens je HappyPower-moment van het net haalt, tot 0,625 kWh per kwartier (2,5 kWh per uur), tegen het
      gemiddelde stroomtarief van die maand (marktprijs incl. btw en inkoopvergoeding). Op de jaarnota komen de maanden
      ${maandKort(hp.nota_maanden.van)} t/m ${maandKort(hp.nota_maanden.tot)}. De korting staat niet in de dag-, week- en
      maandoverzichten, omdat Eneco hem pas op de jaarnota verrekent.</p>${schatting}${klokuur}</details></div>`;
  }

  _kwaliteit() {
    const k = this._data.kwaliteit || {};
    const meldingen = [];
    if (k.uren_zonder_prijs) meldingen.push(`${getal(k.uren_zonder_prijs)} uur met verbruik heeft nog geen marktprijs. De Nord Pool-actie geeft alleen prijzen van de afgelopen twee maanden; voeg voor oudere dagen EnergyZero of een prijs-sensor toe via Configureren.`);
    if (k.dagen_zonder_data?.length) meldingen.push(`Geen meterdata op ${k.dagen_zonder_data.length} dag(en), bijvoorbeeld ${k.dagen_zonder_data.slice(0, 3).map(nlDatum).join(", ")}.`);
    if (k.ontbrekende_tarieven?.length) meldingen.push(`Ontbrekende tarieven: ${k.ontbrekende_tarieven.slice(0, 5).map(esc).join(", ")}${k.ontbrekende_tarieven.length > 5 ? " …" : ""}.`);
    return meldingen.map((m) => `<div class="melding">${m}</div>`).join("");
  }

  _toelichting() {
    const sal = this._data.saldering_tot;
    return `<div class="kaart uitleg"><details><summary>Hoe wordt er gerekend?</summary>
      <p>Afname en teruglevering worden per uur verrekend tegen de marktprijs inclusief btw. Tot ${lang(dagErvoor(sal))} geldt de
      salderingsregeling: inkoopvergoeding en energiebelasting worden alleen berekend over het netto verbruik, en
      verkoopvergoeding alleen over netto teruglevering. Daarna gelden ze over alle afname en alle teruglevering.</p>
      <p>Vaste leveringskosten, systeembeheerkosten en de vermindering energiebelasting tellen per dag mee, per kalenderjaar
      met het tarief van dat jaar. Het termijnbedrag telt één keer per maand na het begin van de afrekenperiode.</p>
      <p>Tarieven komen uit het tarievenbestand van de integratie, aangevuld met je eigen tarieven uit de opties. Pas je een
      tarief aan, dan rekent het dashboard de hele periode opnieuw uit.</p></details></div>`;
  }
}

if (!customElements.get("eneco-dashboard-panel")) customElements.define("eneco-dashboard-panel", EnecoDashboardPanel);
