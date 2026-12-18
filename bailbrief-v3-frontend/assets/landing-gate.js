/**
 * Landing page: an animated introduction plus information sections about BailBrief.
 * Scrolling (two-finger touchpad, mouse wheel, phone swipe) moves down through them.
 * The entry animation plays, then the main page (Explain) opens, when the visitor:
 *   - keeps scrolling at the very end of the landing page,
 *   - swipes up on a phone at the end of the page, or
 *   - clicks the "Enter BailBrief" button in the last section, or presses Enter at the end.
 * (Browsers cannot see three-finger touchpad gestures: Windows keeps them for itself.)
 */

const MAIN_ROUTE = "#/explain";
const LOGO = "./assets/logo/bailbrief-logo-512.webp";
let leaving = false;

const onLanding = () => document.body.classList.contains("is-landing") && !document.body.classList.contains("gate-leaving");
const insideWidget = (t) => t instanceof Element && t.closest(".nyra, dialog, .mobile-menu, input, textarea, select");
const atEnd = () => window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 8;

const SECTIONS = `
<section class="lp lp-what" aria-labelledby="lp-what">
  <div class="wrap lp-split">
    <div><p class="eyebrow light">What is BailBrief</p>
      <h2 class="display light lp-h" id="lp-what">A plain-language guide to Indian bail judgments.</h2></div>
    <div class="lp-copy">
      <p>BailBrief reads real bail orders from Indian High Courts and the Supreme Court and explains them the way a patient teacher would: what happened, what the court had to decide, what each side argued, and why bail was granted or refused.</p>
      <p>Every sentence is linked to the passage of the judgment it came from, so nothing is made up and you can always check the original words.</p>
    </div>
  </div>
</section>

<section class="lp lp-problem" aria-labelledby="lp-problem">
  <div class="wrap">
    <p class="eyebrow light">The problem</p>
    <h2 class="display light lp-h" id="lp-problem">Bail orders decide liberty, but they are hard to read.</h2>
    <div class="lp-cards three">
      <article><strong>Long and technical</strong><p>A single order can run to dozens of pages of legal language, citations and Latin phrases.</p></article>
      <article><strong>Families are left guessing</strong><p>Relatives of an accused person often cannot tell why bail was refused or what the court will look at next time.</p></article>
      <article><strong>Students lack worked examples</strong><p>Law students learn the sections, but rarely see how courts actually weigh custody, evidence and risk.</p></article>
    </div>
  </div>
</section>

<section class="lp lp-how" aria-labelledby="lp-how">
  <div class="wrap">
    <p class="eyebrow light">How it works</p>
    <h2 class="display light lp-h" id="lp-how">RAG + LLM + agentic AI, checked at every step.</h2>
    <ol class="lp-steps">
      <li><span>01</span><strong>Guardrails</strong><p>Your question is checked first. Personal legal advice is declined and names of accused persons stay hidden.</p></li>
      <li><span>02</span><strong>RAG retrieval</strong><p>Judgments are split into passages and turned into embeddings. The closest passages to your question are found in the index.</p></li>
      <li><span>03</span><strong>LLM explanation</strong><p>Only those passages go to the language model, which explains them in nine short sections in plain English.</p></li>
      <li><span>04</span><strong>Verification</strong><p>Every quote is matched against the real judgment. Anything the model cannot prove is rejected.</p></li>
      <li><span>05</span><strong>AI agent</strong><p>For bigger tasks the agent plans, uses tools (search, read, compare, count) step by step and shows each step.</p></li>
    </ol>
  </div>
</section>

<section class="lp lp-features" aria-labelledby="lp-features">
  <div class="wrap">
    <p class="eyebrow light">What you can do</p>
    <h2 class="display light lp-h" id="lp-features">Six ways to understand a bail decision.</h2>
    <div class="lp-cards three">
      <article><em>Explain</em><p>Ask about a case or upload a judgment and get a sourced, nine-section brief.</p></article>
      <article><em>Case library</em><p>Search every judgment by case number, court, IPC section or kind of bail, and see your recent searches.</p></article>
      <article><em>Compare</em><p>Put two decisions side by side to see how facts and reasons differed.</p></article>
      <article><em>Insights</em><p>Charts on the full dataset: outcomes by crime, court, state, year and IPC section.</p></article>
      <article><em>Bail guide</em><p>Kinds of bail and a glossary of 70 legal terms in simple words.</p></article>
      <article><em>Nyra</em><p>A voice assistant that explains terms aloud, opens tabs when you ask, and runs the AI agent.</p></article>
    </div>
  </div>
</section>

<section class="lp lp-nyra" aria-labelledby="lp-nyra">
  <div class="wrap lp-split">
    <div><p class="eyebrow light">Meet Nyra</p>
      <h2 class="display light lp-h" id="lp-nyra">Just say it.</h2>
      <p class="lp-copy">Tap “Ask Nyra” at the top and speak. She answers in a friendly voice and moves around the site for you.</p></div>
    <ul class="lp-quotes">
      <li>“Open the case library”</li>
      <li>“Explain anticipatory bail”</li>
      <li>“Compare case 245 and case 118”</li>
      <li>“How often is bail granted in Delhi?”</li>
    </ul>
  </div>
</section>

<section class="lp lp-numbers" aria-labelledby="lp-numbers">
  <div class="wrap">
    <p class="eyebrow light">Built on real judgments</p>
    <h2 class="display light lp-h" id="lp-numbers">IndianBailJudgments-1200</h2>
    <div class="lp-stats">
      <div><strong>1,200</strong><span>bail judgments</span></div>
      <div><strong>61%</strong><span>ended with bail granted</span></div>
      <div><strong>55</strong><span>courts across 28 states</span></div>
      <div><strong>1975–2025</strong><span>fifty years of decisions</span></div>
    </div>
    <p class="lp-fine">Dataset: IndianBailJudgments-1200 by Sneha Deshmukh and Prathmesh Kamble, CC BY 4.0.</p>
  </div>
</section>

<section class="lp lp-who" aria-labelledby="lp-who">
  <div class="wrap">
    <p class="eyebrow light">Who it is for</p>
    <h2 class="display light lp-h" id="lp-who">For anyone who needs to understand a bail order.</h2>
    <div class="lp-cards four">
      <article><strong>Citizens and families</strong><p>Understand what the court said, in simple words.</p></article>
      <article><strong>Law students</strong><p>Study how courts reason, with every point sourced.</p></article>
      <article><strong>Journalists</strong><p>Read decisions accurately before reporting on them.</p></article>
      <article><strong>Legal aid volunteers</strong><p>Explain past decisions clearly to the people they help.</p></article>
    </div>
    <p class="lp-fine">BailBrief is educational. It does not give personal legal advice or predict outcomes. For your own matter, contact a lawyer or the free legal aid helpline 15100 (NALSA).</p>
  </div>
</section>

<section class="lp lp-enter" aria-labelledby="lp-enter">
  <div class="wrap">
    <img src="./assets/logo/bailbrief-logo-128.png" alt="" width="96" height="96">
    <h2 class="display light lp-h" id="lp-enter">Ready to read a judgment?</h2>
    <button type="button" class="btn btn-gold lp-enter-btn">Enter BailBrief</button>
  </div>
</section>`;

function build() {
  const hero = document.querySelector('.route[data-view="home"] .hero');
  if (!hero || document.querySelector(".lp")) return;
  hero.insertAdjacentHTML("afterend", SECTIONS);

  // Hero: only the Supreme Court photo with the BailBrief name in the middle.
  const brand = document.createElement("div");
  brand.className = "lp-brand";
  brand.innerHTML = `<img src="./assets/logo/bailbrief-logo-128.png" alt="" width="88" height="88"><h1>BailBrief</h1><span class="lp-brand-rule"></span>`;
  document.querySelector(".hero-pin")?.append(brand);

  // The Supreme Court photo is the hero and stays behind the information sections as a dark watermark.
  const bg = document.createElement("div");
  bg.className = "lp-bg";
  bg.setAttribute("aria-hidden", "true");
  document.body.prepend(bg);
  const fade = () => {
    // Always the Supreme Court on the landing page: bright on the hero, darker behind the sections.
    bg.classList.toggle("is-on", document.body.classList.contains("is-landing"));
    bg.classList.toggle("is-dark", window.scrollY > window.innerHeight * 0.35);
  };
  window.addEventListener("scroll", fade, { passive: true });
  window.addEventListener("hashchange", fade);
  fade();

  const veil = document.createElement("div");
  veil.className = "gate-veil";
  veil.setAttribute("aria-hidden", "true");
  veil.innerHTML = `
    <div class="gate-glow"></div>
    <div class="gate-stage">
      <div class="gate-logo"><img src="${LOGO}" alt=""><i class="gate-sheen"></i></div>
      <span class="gate-ripple"></span><span class="gate-ripple r2"></span>
      <svg class="gate-gavel" viewBox="0 0 120 120"><defs><linearGradient id="gv" x1="0" x2="1"><stop offset="0" stop-color="#f3d39a"/><stop offset=".5" stop-color="#d9a55b"/><stop offset="1" stop-color="#8f6229"/></linearGradient></defs>
        <g fill="url(#gv)"><rect x="18" y="20" width="58" height="26" rx="6"/><rect x="14" y="17" width="8" height="32" rx="3"/><rect x="72" y="17" width="8" height="32" rx="3"/>
        <rect x="44" y="44" width="7" height="66" rx="3.5"/></g></svg>
    </div>
    <p class="gate-motto" lang="hi">सत्यमेव जयते</p>
    <p class="gate-sub">Truth alone triumphs</p>`;
  document.body.append(veil);

  document.addEventListener("click", (e) => { if (e.target.closest(".lp-enter-btn")) leave(); });

  const io = new IntersectionObserver((entries) => entries.forEach((en) => {
    if (en.isIntersecting) { en.target.classList.add("is-in"); io.unobserve(en.target); }
  }), { threshold: 0.18 });
  document.querySelectorAll(".lp").forEach((s) => io.observe(s));
}

function leave() {
  if (leaving || !onLanding()) return;
  leaving = true;
  const body = document.body;
  body.classList.add("gate-leaving");
  setTimeout(() => body.classList.add("gate-veiled"), 350);
  setTimeout(() => body.classList.add("gate-strike"), 1650);
  setTimeout(() => { location.hash = MAIN_ROUTE; }, 2900);
  setTimeout(() => {
    body.classList.add("gate-reveal");
    setTimeout(() => {
      body.classList.remove("gate-leaving", "gate-veiled", "gate-strike", "gate-reveal");
      leaving = false;
    }, 900);
  }, 4300);
}

// Keep scrolling at the end of the landing page = enter.
let push = 0, pushTimer = null;
window.addEventListener("wheel", (e) => {
  if (!onLanding() || insideWidget(e.target)) return;
  if (e.deltaY > 0 && atEnd()) {
    push += e.deltaY;
    clearTimeout(pushTimer);
    pushTimer = setTimeout(() => { push = 0; }, 600);
    if (push > 220) { push = 0; leave(); }
  } else if (e.deltaY < 0) push = 0;
}, { passive: true });

let touchY = null;
window.addEventListener("touchstart", (e) => { touchY = e.touches[0]?.clientY ?? null; }, { passive: true });
window.addEventListener("touchend", (e) => {
  if (!onLanding() || touchY == null || insideWidget(e.target)) return;
  const dy = touchY - (e.changedTouches[0]?.clientY ?? touchY);
  if (dy > 70 && atEnd()) leave(); // finger moved up at the end of the page
}, { passive: true });

window.addEventListener("keydown", (e) => {
  if (!onLanding() || insideWidget(e.target)) return;
  if ((e.key === "Enter" || e.key === "PageDown" || e.key === "ArrowDown" || e.key === " ") && atEnd()) leave();
});

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build);
else build();
