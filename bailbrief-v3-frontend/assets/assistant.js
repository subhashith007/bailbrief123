/**
 * Nyra — BailBrief's voice assistant and AI agent panel.
 *
 * Voice out: the browser's speechSynthesis with a friendly female voice.
 * Voice in:  the browser's SpeechRecognition (Chrome and Edge).
 * Commands such as "open the case library" switch tabs directly; questions such as
 * "explain anticipatory bail" are answered from the glossary; anything bigger is sent
 * to the agent (/api/agent), whose plan and tool calls are shown step by step.
 * No API key is needed in the browser.
 */

const NAME = "Nyra";
const $ = (sel, root = document) => root.querySelector(sel);

const PAGES = {
  home: { route: "#/", label: "Home", words: ["home", "home page", "main page", "start", "landing"] },
  explain: { route: "#/explain", label: "Explain", words: ["explain", "explain page", "explainer", "ask", "upload"] },
  library: { route: "#/library", label: "Case library", words: ["library", "case library", "cases", "all cases", "judgments", "judgements"] },
  compare: { route: "#/compare", label: "Compare", words: ["compare", "comparison", "compare page"] },
  insights: { route: "#/insights", label: "Insights", words: ["insights", "insight", "statistics", "stats", "numbers", "charts", "dashboard"] },
  guide: { route: "#/guide", label: "Bail guide", words: ["guide", "bail guide", "glossary", "terms", "kinds of bail", "types of bail"] },
};

const PAGE_HELP = {
  home: "This is the BailBrief welcome page. Scroll down to learn what BailBrief is, how RAG, the language model and the AI agent work, and what you can do here. At the end, keep scrolling or press Enter BailBrief to go inside.",
  explain: "This is the Explain page. Type a question like why was bail refused in case 245, or upload a judgment, and BailBrief explains it in nine short sections, each linked to its source passage.",
  library: "This is the Case library. Part one, your recent searches, keeps the cases, questions and comparisons you opened on this device. Part two lists every case in our dataset. You can search both by case number, court or IPC section code.",
  case: "This is a case page. It shows the court, year, outcome and summary of one judgment. You can explain it in full or compare it with another case.",
  compare: "This is the Compare page. It puts two decisions side by side so you can see how the facts and reasons differ.",
  insights: "This is the Insights page. The top part counts the judgments loaded in the index. Below it, the original dataset section describes all 1,200 judgments: about 61 percent were granted bail, they come from 55 courts between 1975 and 2025, and there are charts by crime type, court, state, year, kind of bail and the most cited IPC sections.",
  guide: "This is the Bail guide. It explains regular, anticipatory, default, interim, medical and special act bail, plus key legal terms.",
};

const GLOSSARY = [
  [["bailbrief", "bail brief", "this website", "this site", "this app"], "BailBrief is an educational website that explains Indian bail judgments in plain language. It uses RAG to find the right judgment, an AI model to explain it, and an AI agent that plans and uses tools for bigger questions. Every point links back to the original passage. It is not legal advice."],
  [["anticipatory bail", "pre arrest bail", "pre-arrest bail"], "Anticipatory bail is bail asked for before an arrest. If a person fears being arrested for a non-bailable offence, they can ask the Sessions Court or High Court for a direction that they be released on bail if arrested. It is now under Section 482 of the BNSS."],
  [["default bail", "statutory bail"], "Default bail is a right to bail when the police do not finish the investigation and file the charge sheet within the time limit, usually 60 or 90 days. If the deadline passes and the accused applies, the court must grant bail."],
  [["interim bail"], "Interim bail is temporary bail for a short period, given while the main bail application is still being decided, or for urgent reasons like a family emergency."],
  [["medical bail"], "Medical bail is bail given mainly because the accused needs medical treatment that cannot properly be given in custody. Courts look at medical records and how serious the condition is."],
  [["regular bail"], "Regular bail is release from custody after arrest while the case continues. The court looks at how serious the accusation is, the risk of running away or tampering with evidence, and whether conditions can manage those risks."],
  [["non bailable", "non-bailable"], "A non-bailable offence is a more serious offence where bail is not automatic. The accused has to ask the court, and the court decides whether to grant bail."],
  [["bailable"], "A bailable offence is a less serious offence where the accused has a right to be released on bail, usually by the police or the magistrate, once a bond is given."],
  [["surety"], "A surety is a person who promises the court that the accused will attend court. If the accused does not appear, the surety can lose the amount promised."],
  [["bail bond", "bond"], "A bail bond is a written promise by the accused to appear in court when called, often for a fixed amount of money that can be forfeited if they do not appear."],
  [["charge sheet", "chargesheet"], "A charge sheet is the final police report filed in court after investigation, listing the accusations and the evidence collected."],
  [["fir", "f i r", "first information report"], "An FIR, or First Information Report, is the first written record the police make when they learn about a cognizable offence. It starts the criminal case."],
  [["remand", "police custody", "judicial custody", "custody"], "Custody means the accused is held by the State. Police custody means the police hold the person for questioning. Judicial custody means the person is held in jail under the court's order."],
  [["bnss", "crpc", "code of criminal procedure"], "The CrPC, the Code of Criminal Procedure, was the main law on arrest and bail. From July 2024 it was replaced by the BNSS, the Bharatiya Nagarik Suraksha Sanhita. Bail is now mainly under Sections 478 to 483 of the BNSS."],
  [["rag", "retrieval augmented generation"], "RAG means retrieval augmented generation. BailBrief first searches its index of real bail judgments for the right passages, then gives only those passages to the AI, so the explanation stays grounded in the actual judgment."],
  [["agent", "agentic ai", "agentic", "ai agent"], "The agent is the part of BailBrief that plans. For a bigger question it decides which tools to use, like searching judgments, reading a case, comparing two cases, counting outcomes or opening a page. It runs them one step at a time and shows you each step."],
  [["bail"], "Bail is the release of a person accused of a crime from custody while their case is going on, usually with conditions such as giving a bond, attending court and not tampering with evidence. Getting bail does not mean the person is innocent. It only means they do not have to stay in custody during the case."],
];

const SUGGESTIONS = [
  "Explain anticipatory bail",
  "Open the case library",
  "Compare case 245 and case 118",
  "How often is bail granted in Delhi?",
  "Find a case about medical bail",
  "What is this page?",
];

const TOOL_LABELS = {
  search_cases: "Search judgments (RAG)",
  get_case: "Read case record",
  explain_case: "Explain with RAG + LLM",
  compare_cases: "Compare cases",
  case_stats: "Count outcomes",
  bail_guide: "Read bail guide",
  open_page: "Open page",
};

// ---------------------------------------------------------------- voice out

const synth = window.speechSynthesis;
let voice = null;
let voiceOn = localStorage.getItem("nyra-voice") !== "off";

function pickVoice() {
  if (!synth) return null;
  const voices = synth.getVoices();
  if (!voices.length) return null;
  const female = /(female|woman|neerja|heera|swara|kalpana|aria|jenny|zira|samantha|karen|moira|tessa|veena|fiona|victoria|susan|hazel|libby|sonia|natasha|ava|allison|emma|michelle|google uk english female|google us english)/i;
  const male = /(male\b|david|mark|guy|ravi|hemant|prabhat|george|daniel|alex|fred|ryan|thomas|james)/i;
  const english = voices.filter((v) => /^en/i.test(v.lang));
  const pool = english.length ? english : voices;
  const score = (v) => {
    let s = 0;
    if (female.test(v.name)) s += 10;
    if (male.test(v.name) && !/female/i.test(v.name)) s -= 20;
    if (/en[-_]IN/i.test(v.lang)) s += 4;
    if (/natural|neural|online/i.test(v.name)) s += 3;
    if (/google/i.test(v.name)) s += 1;
    return s;
  };
  return [...pool].sort((a, b) => score(b) - score(a))[0] || null;
}
if (synth) {
  voice = pickVoice();
  synth.addEventListener?.("voiceschanged", () => { voice = pickVoice(); });
}

function speak(text) {
  if (!synth || !voiceOn || !text) return;
  synth.cancel();
  const clean = String(text).replace(/https?:\/\/\S+/g, "").replace(/[#*_`>]/g, "").slice(0, 1500);
  // Long text is split so Chrome does not cut speech off after ~15 seconds.
  const parts = clean.match(/[^.!?]+[.!?]*/g) || [clean];
  parts.forEach((part, i) => {
    const u = new SpeechSynthesisUtterance(part.trim());
    voice = voice || pickVoice();
    if (voice) { u.voice = voice; u.lang = voice.lang; } else { u.lang = "en-IN"; }
    u.pitch = 1.35; // a little higher and brighter
    u.rate = 1.02;
    if (i === 0) u.onstart = () => ui.root.classList.add("is-speaking");
    if (i === parts.length - 1) u.onend = u.onerror = () => ui.root.classList.remove("is-speaking");
    synth.speak(u);
  });
}

function stopSpeaking() {
  synth?.cancel();
  ui.root.classList.remove("is-speaking");
}

// ----------------------------------------------------------------- voice in

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognizer = null;
let listening = false;

function startListening() {
  if (!Recognition) {
    say("Voice input works in Chrome or Microsoft Edge. You can type to me here instead.");
    return;
  }
  if (listening) { recognizer?.stop(); return; }
  stopSpeaking();
  recognizer = new Recognition();
  recognizer.lang = "en-IN";
  recognizer.interimResults = true;
  recognizer.maxAlternatives = 1;
  let finalText = "";
  recognizer.onstart = () => { listening = true; ui.root.classList.add("is-listening"); ui.live.textContent = "Listening…"; };
  recognizer.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const r = event.results[i];
      if (r.isFinal) finalText += r[0].transcript; else interim += r[0].transcript;
    }
    ui.live.textContent = (finalText + interim).trim() || "Listening…";
  };
  recognizer.onerror = (event) => {
    if (event.error === "not-allowed" || event.error === "service-not-allowed") {
      say("I can't hear you because microphone access is blocked. Allow the microphone in the address bar and try again.");
    } else if (event.error === "no-speech") {
      ui.live.textContent = "I didn't hear anything. Tap the mic and try again.";
    }
  };
  recognizer.onend = () => {
    listening = false;
    ui.root.classList.remove("is-listening");
    const text = finalText.trim();
    ui.live.textContent = "";
    if (text) handle(text, { spoken: true });
  };
  recognizer.start();
}

// ------------------------------------------------------------------- the UI

const ui = {};

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const child of children) if (child != null) node.append(child);
  return node;
}

function face() {
  const wrap = el("span", { class: "nyra-face", "aria-hidden": "true" });
  wrap.innerHTML = `<svg viewBox="0 0 64 64"><defs><radialGradient id="nyra-g" cx="35%" cy="30%" r="75%"><stop offset="0" stop-color="#ffe3c4"/><stop offset=".55" stop-color="#f3b77a"/><stop offset="1" stop-color="#d98a52"/></radialGradient></defs>
    <circle cx="32" cy="32" r="30" fill="url(#nyra-g)"/>
    <path d="M8 26c2-14 14-22 26-21 13 1 22 10 23 22-6-6-13-9-22-9-11 0-20 3-27 8z" fill="#3a2418"/>
    <circle cx="51" cy="13" r="5" fill="#ff8fab"/><circle cx="47" cy="10" r="2.4" fill="#ffc2d1"/>
    <g class="nyra-eyes" fill="#2a1a12"><ellipse cx="23" cy="33" rx="3.2" ry="4"/><ellipse cx="41" cy="33" rx="3.2" ry="4"/></g>
    <circle cx="24.2" cy="31.6" r="1.1" fill="#fff"/><circle cx="42.2" cy="31.6" r="1.1" fill="#fff"/>
    <ellipse cx="17" cy="41" rx="4" ry="2.4" fill="#ff8f8f" opacity=".45"/><ellipse cx="47" cy="41" rx="4" ry="2.4" fill="#ff8f8f" opacity=".45"/>
    <path class="nyra-mouth" d="M26 43q6 5 12 0" fill="none" stroke="#7a2e22" stroke-width="2.2" stroke-linecap="round"/></svg>`;
  return wrap;
}

function build() {
  ui.root = el("div", { class: "nyra", id: "nyra" });
  ui.log = el("div", { class: "nyra-log", "aria-live": "polite" });
  ui.live = el("div", { class: "nyra-live" });
  ui.input = el("input", { type: "text", placeholder: "Ask me, or tap the mic…", "aria-label": `Message ${NAME}`, autocomplete: "off" });
  ui.voiceBtn = el("button", { class: "nyra-icon", type: "button", title: "Turn my voice on or off", onclick: toggleVoice });
  ui.agentBtn = el("button", { class: "nyra-mode", type: "button", title: "Send everything to the AI agent", onclick: toggleAgentMode });
  const mic = el("button", { class: "nyra-mic", type: "button", "aria-label": "Speak", title: "Speak (Alt + V)", onclick: startListening });
  mic.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`;
  const form = el("form", { class: "nyra-form", onsubmit: (e) => { e.preventDefault(); const v = ui.input.value.trim(); ui.input.value = ""; if (v) handle(v); } },
    ui.input, mic, el("button", { class: "nyra-send", type: "submit", "aria-label": "Send" }, "➤"));
  const chips = el("div", { class: "nyra-chips" }, ...SUGGESTIONS.map((s) => el("button", { type: "button", onclick: () => handle(s) }, s)));
  ui.panel = el("section", { class: "nyra-panel", role: "dialog", "aria-label": `${NAME}, BailBrief assistant`, hidden: "" },
    el("header", { class: "nyra-head" }, face(),
      el("div", { class: "nyra-title" }, el("strong", {}, NAME), el("span", {}, "Voice assistant · RAG + LLM + Agent")),
      ui.agentBtn, ui.voiceBtn,
      el("button", { class: "nyra-icon", type: "button", "aria-label": "Close", onclick: () => toggle(false) }, "✕")),
    ui.log, chips, ui.live, form);
  // Only the "Ask Nyra" button in the header opens the panel (no floating corner button).
  ui.root.append(ui.panel);
  document.body.append(ui.root);

  // A header button so the agent is easy to find.
  const navBtn = el("button", { class: "nav-nyra", type: "button", onclick: () => toggle(true) }, face(), el("span", {}, `Ask ${NAME}`));
  const nav = $("#nav");
  if (nav) nav.insertBefore(navBtn, $(".nav-cta", nav) || $("#nav-menu", nav) || null);

  refreshButtons();
  document.addEventListener("keydown", (e) => {
    if (e.altKey && (e.key === "v" || e.key === "V")) { e.preventDefault(); toggle(true); startListening(); }
    if (e.key === "Escape" && !ui.panel.hidden) toggle(false);
  });
}

let agentMode = localStorage.getItem("nyra-agent") === "on";
let greeted = false;

function refreshButtons() {
  ui.voiceBtn.textContent = voiceOn ? "🔊" : "🔈";
  ui.voiceBtn.setAttribute("aria-pressed", String(voiceOn));
  ui.agentBtn.textContent = agentMode ? "Agent: on" : "Agent: auto";
  ui.agentBtn.classList.toggle("is-on", agentMode);
}
function toggleVoice() {
  voiceOn = !voiceOn;
  localStorage.setItem("nyra-voice", voiceOn ? "on" : "off");
  if (!voiceOn) stopSpeaking();
  refreshButtons();
}
function toggleAgentMode() {
  agentMode = !agentMode;
  localStorage.setItem("nyra-agent", agentMode ? "on" : "off");
  refreshButtons();
  say(agentMode ? "Agent mode is on. I'll plan and use tools for every question." : "Agent mode is on auto. I'll answer simple things myself and call the agent for research.");
}

function toggle(force) {
  const open = force ?? ui.panel.hidden;
  ui.panel.hidden = !open;
  ui.root.classList.toggle("is-open", open);
  if (open) {
    ui.input.focus({ preventScroll: true });
    if (!greeted) {
      greeted = true;
      say(`Hi, I'm ${NAME}! I can explain bail in simple words, open any tab for you, and research judgments with my AI agent. Tap the mic and say something like, open the case library, or explain anticipatory bail.`);
    }
  } else {
    stopSpeaking();
    recognizer?.stop();
  }
}

function bubble(who, text) {
  const b = el("div", { class: `nyra-msg ${who}` }, text);
  ui.log.append(b);
  ui.log.scrollTop = ui.log.scrollHeight;
  return b;
}
function say(text) {
  bubble("bot", text);
  speak(text);
}

// ------------------------------------------------------------- understanding

const norm = (t) => ` ${String(t).toLowerCase().replace(/[^a-z0-9\s-]/g, " ").replace(/\s+/g, " ").trim()} `;

function currentView() {
  return document.body.dataset.view || (location.hash.slice(2).split(/[/?]/)[0] || "home");
}

function go(route) {
  if (location.hash === route) window.dispatchEvent(new HashChangeEvent("hashchange"));
  else location.hash = route;
}

function findPage(text) {
  let best = null;
  for (const [key, page] of Object.entries(PAGES)) {
    for (const w of page.words) {
      if (text.includes(` ${w} `) && (!best || w.length > best.len)) best = { key, len: w.length };
    }
  }
  return best && best.key;
}

function lookupTerm(text) {
  for (const [keys, answer] of GLOSSARY) {
    if (keys.some((k) => text.includes(` ${k} `))) return answer;
  }
  return null;
}

function readCurrentPage() {
  const view = document.querySelector(".route:not([hidden])");
  if (!view) return "There is nothing to read here yet.";
  const parts = [...view.querySelectorAll("h1, h2, h3, p, li")]
    .filter((n) => n.offsetParent !== null && !n.closest(".nyra"))
    .map((n) => n.textContent.trim().replace(/\s+/g, " "))
    .filter((t) => t.length > 2);
  const text = [...new Set(parts)].join(". ").slice(0, 1400);
  return text || "This page is still loading. Ask me again in a moment.";
}

function handle(raw, { spoken = false } = {}) {
  bubble("me", raw);
  const t = norm(raw);

  if (/ (stop|quiet|silence|shut up|be quiet|pause) /.test(t) && t.trim().split(" ").length <= 4) { stopSpeaking(); bubble("bot", "Okay, I'll be quiet."); return; }
  if (/^ (hi|hello|hey|namaste|hii+)( nyra)? $/.test(t)) return say(`Hello! I'm ${NAME}. What would you like to understand about bail today?`);
  if (/ (thank|thanks|thank you) /.test(t)) return say("You're welcome! Happy to help anytime.");
  if (/ (help|what can you do|how do i use|commands) /.test(t)) {
    return say("You can say: open the case library, go to compare, or show insights. Ask me to explain bail, anticipatory bail or default bail. Say read this page, or what is this page. Or give me a research task like, compare two medical bail cases, and my agent will plan it step by step.");
  }
  if (/ (go back|previous page) /.test(t)) { history.back(); return say("Going back."); }
  if (/ scroll (down|up)| (go to|back to) (the )?top /.test(t)) {
    const up = / up | top /.test(t);
    window.scrollBy({ top: up ? -window.innerHeight * 0.8 : window.innerHeight * 0.8, behavior: "smooth" });
    if (/ top /.test(t)) window.scrollTo({ top: 0, behavior: "smooth" });
    return bubble("bot", up ? "Scrolling up." : "Scrolling down.");
  }
  if (/ (read|read out|read aloud) (this|the|my)? ?(page|brief|screen|it) /.test(t) || / read this /.test(t)) {
    return say(readCurrentPage());
  }
  if (/ (what is this page|where am i|explain this page|which page|what page|about this page|this page) /.test(t)) {
    return say(PAGE_HELP[currentView()] || PAGE_HELP.home);
  }

  if (!agentMode) {
    // "open case 245" / "show case 245"
    const caseMatch = t.match(/ (?:open|show|go to|take me to) (?:the )?case (?:number )?(\d{1,5}) /);
    if (caseMatch && !/ compare /.test(t)) { go(`#/case/${caseMatch[1]}`); return say(`Opening case ${caseMatch[1]}.`); }

    // "open the library tab", "go to insights", "show me the bail guide"
    if (/ (open|go to|goto|show|show me|take me to|navigate to|switch to|move to|visit) /.test(t) && !/ case \d/.test(t)
        && !/ (about|where|which|with|for|from|that|between) /.test(t) && t.trim().split(" ").length <= 8) {
      const page = findPage(t);
      if (page) {
        go(PAGES[page].route);
        return say(`Opening ${PAGES[page].label}. ${PAGE_HELP[page].split(". ").slice(1, 2).join("")}`.trim());
      }
    }

    // "explain bail", "what is anticipatory bail", "meaning of surety"
    if (!/ case \d/.test(t) && / (what is|what s|whats|what are|explain|meaning|define|tell me about|what does) /.test(t)) {
      const answer = lookupTerm(t);
      if (answer) return say(answer);
    }
  }
  return runAgent(raw);
}

// ------------------------------------------------------------------ the agent

function summarise(step) {
  const r = step.result || {};
  if (r.error) return r.error;
  switch (step.tool) {
    case "search_cases": return r.matches?.length ? `Found ${r.matches.length} case(s) by ${r.route} search: ${r.matches.map((m) => m.reference).join(", ")}` : (r.note || "No matches");
    case "get_case": return `${r.reference} · ${r.court} · ${r.year} · ${r.outcome}`;
    case "explain_case": return r.brief ? `Brief with ${r.brief.length} sections${r.verified_by_llm ? ", verified against source passages" : ""}` : (r.note || "Stored summary");
    case "compare_cases": return `Case ${r.case_a?.case_id} vs case ${r.case_b?.case_id}: differ in ${(r.different || []).join(", ").replace(/_/g, " ") || "nothing listed"}`;
    case "case_stats": return `${r.cases} case(s) · ${r.granted_percent ?? "–"}% granted`;
    case "bail_guide": return (r.entries || []).map((e) => e.title).join(", ");
    case "open_page": return `Opened ${r.opened}`;
    default: return "Done";
  }
}

async function runAgent(goal) {
  window.dispatchEvent(new CustomEvent("bb:history", { detail: { type: "agent", q: goal } }));
  const card = el("div", { class: "nyra-agent" });
  const head = el("div", { class: "nyra-agent-head" }, el("span", { class: "nyra-dot" }), "Agent is planning…");
  const list = el("ol", { class: "nyra-steps" });
  card.append(head, list);
  ui.log.append(card);
  ui.log.scrollTop = ui.log.scrollHeight;
  if (voiceOn) speak("Let me work on that.");

  let data;
  try {
    const lang = (document.cookie.match(/(?:^|; )bb_lang=([^;]+)/) || [])[1];
    const res = await fetch("/api/agent", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(lang ? { goal, lang } : { goal }),
    });
    data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.message || `Request failed (${res.status})`);
  } catch (error) {
    head.textContent = "Agent unavailable";
    card.classList.add("is-error");
    return say(`Sorry, I couldn't reach the agent. ${error.message}`);
  }

  if (data.kind === "declined" || data.kind === "empty") {
    head.textContent = "Agent declined";
    return say(data.answer || data.message);
  }

  const planner = data.planner === "llm" ? "AI planner (Groq tool calling)" : "built-in planner";
  head.innerHTML = "";
  head.append(el("span", { class: "nyra-dot is-done" }), `Agent · ${planner} · ${(data.elapsed_ms / 1000).toFixed(1)}s`);

  const steps = data.steps || [];
  for (const step of steps) {
    await new Promise((r) => setTimeout(r, 320));
    if (step.type === "note") { list.append(el("li", { class: "is-note" }, step.thought)); continue; }
    const li = el("li", { class: step.ok ? "" : "is-bad" },
      el("div", { class: "nyra-step-tool" }, `${step.n}. ${TOOL_LABELS[step.tool] || step.tool}`, el("small", {}, ` ${step.ms} ms`)),
      step.thought ? el("div", { class: "nyra-step-thought" }, step.thought) : null,
      el("div", { class: "nyra-step-result" }, summarise(step)));
    list.append(li);
    ui.log.scrollTop = ui.log.scrollHeight;
  }
  say(data.answer || "I finished, but have nothing to add.");
  const action = (data.actions || [])[0];
  if (action?.type === "navigate" && action.route) {
    const link = el("a", { class: "nyra-go", href: action.route }, "Open the page again →");
    card.append(link);
    setTimeout(() => go(action.route), 900);
  }
  if (data.disclaimer) card.append(el("p", { class: "nyra-disclaimer" }, data.disclaimer));
}

// ------------------------------------------------------------------- start

function start() {
  build();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();

// Small hook for testing from the browser console.
window.nyra = { handle, speak, open: () => toggle(true) };
