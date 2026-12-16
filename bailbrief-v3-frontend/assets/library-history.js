/**
 * Case library, split in two:
 *   1. "Your recent searches": cases, questions, comparisons and Nyra requests this
 *      browser opened (saved in localStorage, never sent to the server).
 *   2. "Cases in our dataset": the existing full table of judgments.
 * Both can be searched by case number, court, IPC section code, kind of bail, etc.
 */

const KEY = "bb-history";
const MAX = 60;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const read = () => { try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch { return []; } };
const write = (list) => { try { localStorage.setItem(KEY, JSON.stringify(list.slice(0, MAX))); } catch {} };

function remember(entry) {
  const list = read().filter((e) => e.key !== entry.key);
  const old = read().find((e) => e.key === entry.key);
  list.unshift({ ...(old || {}), ...entry, at: Date.now(), count: (old?.count || 0) + 1 });
  write(list);
  if (entry.caseId && !old?.info) enrich(entry.key, entry.caseId);
  renderHistory();
}

async function enrich(key, caseId) {
  try {
    const r = await fetch(`/api/cases/${encodeURIComponent(caseId)}`);
    if (!r.ok) return;
    const c = await r.json();
    const list = read();
    const e = list.find((x) => x.key === key);
    if (!e) return;
    e.info = { reference: c.reference, court: c.court, year: c.year, outcome: c.outcome, bailType: c.bailType,
               statute: c.statutorySection, summary: (c.summary || "").slice(0, 180) };
    write(list);
    renderHistory();
  } catch {}
}

const caseIn = (text) => (String(text).match(/\b(?:case\s*#?\s*)(\d{1,5})\b/i) || String(text).match(/^\s*(\d{1,5})\s*$/) || [])[1];

function track() {
  const h = location.hash || "";
  const [path, query = ""] = h.slice(2).split("?");
  const params = new URLSearchParams(query);
  const [view, id] = path.split("/");
  if (view === "case" && id) {
    const cid = decodeURIComponent(id);
    remember({ key: `case:${cid}`, type: "case", label: /^\d+$/.test(cid) ? `Case ${cid}` : cid, route: `#/case/${encodeURIComponent(cid)}`, caseId: cid });
  } else if (view === "explain" && params.get("q")) {
    const q = params.get("q");
    remember({ key: `q:${q.toLowerCase()}`, type: "question", label: q, route: `#/explain?q=${encodeURIComponent(q)}`, caseId: caseIn(q) });
  } else if (view === "compare" && params.get("a") && params.get("b")) {
    const a = params.get("a"), b = params.get("b");
    remember({ key: `cmp:${a}:${b}`, type: "compare", label: `Compare case ${a} and case ${b}`, route: `#/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}` });
  }
}
window.addEventListener("hashchange", track);
window.addEventListener("bb:history", (e) => {
  const q = String(e.detail?.q || "").trim();
  if (q) remember({ key: `agent:${q.toLowerCase()}`, type: "agent", label: q, route: "", caseId: caseIn(q) });
});

// Questions typed into the Explain page's own box (it may not change the URL).
document.addEventListener("submit", (e) => {
  const form = e.target;
  if (!(form instanceof HTMLFormElement) || form.closest(".nyra")) return;
  const input = form.querySelector('input[type="text"], input[type="search"], textarea');
  const q = input?.value?.trim();
  if (q && form.closest('.route[data-view="explain"]')) {
    remember({ key: `q:${q.toLowerCase()}`, type: "question", label: q, route: `#/explain?q=${encodeURIComponent(q)}`, caseId: caseIn(q) });
  }
}, true);

const TYPE = { case: "Case opened", question: "Question asked", compare: "Comparison", agent: "Asked Nyra" };
let filter = "";

function ago(t) {
  const m = Math.round((Date.now() - t) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} h ago`;
  return `${Math.round(h / 24)} d ago`;
}

function haystack(e) {
  const i = e.info || {};
  return [e.label, e.caseId && `case ${e.caseId}`, TYPE[e.type], i.reference, i.court, i.year, i.outcome, i.bailType, i.statute, i.summary]
    .filter(Boolean).join(" ").toLowerCase();
}

function renderHistory() {
  const box = document.querySelector(".hist-list");
  if (!box) return;
  const all = read();
  const words = filter.split(/\s+/).filter(Boolean);
  const list = all.filter((e) => words.every((w) => haystack(e).includes(w)));
  document.querySelector(".hist-count").textContent = all.length ? `${all.length} saved on this device` : "";
  document.querySelector(".hist-clear").hidden = !all.length;
  if (!all.length) {
    box.innerHTML = `<p class="hist-empty">Nothing yet. Cases you open, questions you ask and comparisons you make will appear here, so you can find them again.</p>`;
    return;
  }
  if (!list.length) { box.innerHTML = `<p class="hist-empty">No recent search matches “${esc(filter)}”.</p>`; return; }
  box.innerHTML = list.map((e) => {
    const i = e.info || {};
    const outcome = i.outcome ? `<span class="hist-badge ${/grant/i.test(i.outcome) ? "g" : /reject|refus/i.test(i.outcome) ? "r" : ""}">${esc(i.outcome)}</span>` : "";
    const meta = [i.court, i.year, i.bailType, i.statute && i.statute !== "As recorded in source" ? `IPC/Act: ${i.statute}` : ""].filter(Boolean).map(esc).join(" · ");
    const tag = e.route ? "a" : "button";
    const attrs = e.route ? `href="${esc(e.route)}"` : `type="button" data-ask="${esc(e.label)}"`;
    return `<${tag} class="hist-item t-${e.type}" ${attrs}>
      <span class="hist-type">${TYPE[e.type] || "Search"}<em>${ago(e.at)}</em></span>
      <strong>${esc(e.label)}</strong>
      ${meta ? `<span class="hist-meta">${meta}</span>` : ""}${outcome}
    </${tag}>`;
  }).join("");
}

function mount() {
  const view = document.querySelector('.route[data-view="library"]');
  const bar = view?.querySelector(".lib-bar");
  if (!bar || view.querySelector(".hist")) return;

  const section = document.createElement("section");
  section.className = "hist";
  section.setAttribute("aria-labelledby", "hist-title");
  section.innerHTML = `
    <div class="hist-head">
      <div><p class="eyebrow">Part 1</p><h2 id="hist-title" class="hist-title">Your recent searches</h2></div>
      <span class="hist-count"></span>
    </div>
    <div class="hist-tools">
      <label class="search hist-search"><svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="9" cy="9" r="5.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m13.2 13.2 3.8 3.8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
        <span class="sr-only">Search your recent searches</span><input type="search" placeholder="Search your history: case number, court, IPC code (e.g. 420)…"></label>
      <button type="button" class="link hist-clear" hidden>Clear history</button>
    </div>
    <div class="hist-list"></div>`;
  const dataHead = document.createElement("div");
  dataHead.className = "hist-head hist-data-head";
  dataHead.innerHTML = `<div><p class="eyebrow">Part 2</p><h2 class="hist-title">Cases in our dataset</h2></div>
    <span class="hist-count-data">Every judgment in the index. Search by case number, court, IPC section code, kind of bail or summary.</span>`;
  bar.before(section, dataHead);

  const q = view.querySelector("#lib-q");
  if (q) q.placeholder = "Search case no., court, IPC code (e.g. 302)…";
  section.querySelector(".hist-search input").addEventListener("input", (e) => { filter = e.target.value.trim().toLowerCase(); renderHistory(); });
  section.querySelector(".hist-clear").addEventListener("click", () => { write([]); renderHistory(); });
  section.querySelector(".hist-list").addEventListener("click", (e) => {
    const b = e.target.closest("[data-ask]");
    if (b) window.nyra?.open?.(), window.nyra?.handle?.(b.dataset.ask);
  });
  renderHistory();
}

const observer = new MutationObserver(() => mount());
function start() {
  const view = document.querySelector('.route[data-view="library"]');
  if (view) observer.observe(view, { childList: true, subtree: true });
  window.addEventListener("hashchange", () => setTimeout(mount, 50));
  track();
  mount();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();
