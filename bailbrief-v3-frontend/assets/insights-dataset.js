/**
 * Adds "The original dataset" section to the Insights tab.
 * Reads assets/dataset_insights.json (aggregate counts only, made by
 * `python -m bailbrief.dataset_insights`), so it shows the full
 * IndianBailJudgments-1200 dataset even when the local index has only demo cases.
 */

const fmt = (n) => Number(n).toLocaleString("en-IN");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let data = null;
let loading = null;

function load() {
  loading ||= fetch("./assets/dataset_insights.json").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  return loading;
}

function outcomeBars(rows, note) {
  const max = Math.max(...rows.map((r) => r.cases));
  return `<div class="ds-bars">${rows.map((r) => `
    <div class="ds-row" title="${esc(r.label)}: ${r.cases} cases, ${r.granted} granted, ${r.cases - r.granted} refused">
      <span class="ds-label">${esc(r.label)}</span>
      <span class="ds-track"><span class="ds-fill" style="width:${(100 * r.cases) / max}%">
        <i class="g" style="width:${r.grantedPercent}%"></i><i class="r" style="width:${100 - r.grantedPercent}%"></i></span></span>
      <span class="ds-val">${fmt(r.cases)} <em>${Math.round(r.grantedPercent)}% granted</em></span>
    </div>`).join("")}</div>${note ? `<p class="ds-note">${note}</p>` : ""}`;
}

function card(title, sub, body, wide = false) {
  return `<figure class="chart-card ds-card${wide ? " wide" : ""}"><figcaption><h2>${title}</h2><p>${sub}</p></figcaption>${body}</figure>`;
}

function render(d) {
  const t = d.totals;
  const legend = `<div class="legend ds-legend"><span><i class="g"></i>Granted</span><span><i class="r"></i>Refused</span><span>Bar length = number of judgments</span></div>`;
  const maxYear = Math.max(...d.byYear.map((y) => y.cases));
  const years = `<div class="ds-years">${d.byYear.map((y) => `
      <span class="ds-col" title="${y.year}: ${y.cases} judgments"><i style="height:${(100 * y.cases) / maxYear}%"></i><b>${String(y.year).slice(2)}</b></span>`).join("")}</div>
    <p class="ds-note">${fmt(d.before2000)} more judgments are from before 2000, going back to ${t.firstYear}.</p>`;
  const maxIpc = d.topIpc[0]?.cases || 1;
  const ipc = `<ol class="ds-ipc">${d.topIpc.map((s) => `
      <li><strong>IPC ${esc(s.section)}</strong><span>${esc(s.meaning)}</span><i style="width:${(100 * s.cases) / maxIpc}%"></i><em>${fmt(s.cases)}</em></li>`).join("")}</ol>`;
  const fields = `<div class="ds-fields">${d.fieldGroups.map((g) => `
      <div><h3>${esc(g.group)}</h3><ul>${g.fields.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>`).join("")}</div>`;
  const split = (rows) => rows.filter((r) => r.cases >= 5);

  return `
  <section class="ds" aria-labelledby="ds-title">
    <div class="ds-head">
      <p class="eyebrow">The original dataset</p>
      <h2 class="ds-title" id="ds-title">${esc(d.name)}</h2>
      <p class="ds-sub">Every number below comes from the full original dataset of ${fmt(t.judgments)} Indian bail judgments that BailBrief is built on. Each judgment has ${t.fields} recorded fields. Counts describe past decisions only and do not predict any future case.</p>
    </div>
    <div class="kpis ds-kpis">
      <div class="kpi"><strong>${fmt(t.judgments)}</strong><span>judgments in the dataset</span></div>
      <div class="kpi"><strong>${t.grantedPercent}%</strong><span>bail granted (${fmt(t.granted)} granted, ${fmt(t.rejected)} refused)</span></div>
      <div class="kpi"><strong>${t.courts}</strong><span>courts, across ${t.states} states and UTs</span></div>
      <div class="kpi"><strong>${t.firstYear}–${t.lastYear}</strong><span>years covered</span></div>
      <div class="kpi"><strong>${fmt(t.landmark)}</strong><span>landmark judgments</span></div>
      <div class="kpi"><strong>${fmt(t.cancellation)}</strong><span>bail-cancellation cases</span></div>
      <div class="kpi"><strong>${fmt(t.parity)}</strong><span>used the parity argument (a co-accused already got bail)</span></div>
      <div class="kpi"><strong>${fmt(Math.round(t.words / 1000))}k</strong><span>words of facts, reasoning and summaries</span></div>
    </div>
    <div class="chart-grid ds-grid">
      ${card("Bail granted by type of crime", "How many judgments involve each crime, and the share where bail was granted.", legend + outcomeBars(d.byCrime), true)}
      ${card("Courts with the most judgments", "Top 10 courts (HC = High Court; benches counted under their High Court).", outcomeBars(d.byCourt.map((r) => ({ ...r, label: r.label.replace(/ High Court$/, " HC") }))))}
      ${card("States and regions", "Top 10 places the cases came from.", outcomeBars(d.byRegion))}
      ${card("Judgments by year", "Decisions per year since 2000. Hover a bar for the count.", years, true)}
      ${card("Kind of bail", "Regular bail is after arrest; anticipatory bail is before arrest.", outcomeBars(split(d.byBailType)))}
      ${card("About the accused", "Gender, and whether the accused had earlier criminal cases (where the judgment says so).",
        `<h3 class="ds-sub-h">Gender</h3>${outcomeBars(split(d.byGender))}<h3 class="ds-sub-h">Prior criminal cases</h3>${outcomeBars(d.byPriorCases)}`)}
      ${card("Most cited IPC sections", "The offence sections that appear most often, with what they mean.", ipc, true)}
      ${card("What each judgment record contains", `The ${t.fields} fields BailBrief reads, searches and explains. Names of accused persons are never shown.`, fields, true)}
    </div>
    <p class="ds-credit">Source: <a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.name)}</a> by ${esc(d.credit)}.</p>
  </section>`;
}

async function attach() {
  const view = document.querySelector('.route[data-view="insights"]');
  const sheet = view?.querySelector(".sheet-inner");
  if (!sheet || sheet.querySelector(".ds")) return;
  data ||= await load();
  if (!data || sheet.querySelector(".ds")) return;
  const tip = sheet.querySelector(".tip");
  const holder = document.createElement("div");
  holder.innerHTML = render(data);
  sheet.insertBefore(holder.firstElementChild, tip || null);
}

const observer = new MutationObserver(() => { attach(); });
function start() {
  const view = document.querySelector('.route[data-view="insights"]');
  if (view) observer.observe(view, { childList: true, subtree: true });
  window.addEventListener("hashchange", () => setTimeout(attach, 50));
  attach();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();
