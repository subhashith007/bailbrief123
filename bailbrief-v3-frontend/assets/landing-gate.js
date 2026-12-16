/**
 * Landing page = a short animated introduction only.
 * One two-finger touchpad swipe, mouse-wheel turn, phone swipe or arrow key
 * plays an "enter the court" transition and opens the main page (Explain).
 */

const MAIN_ROUTE = "#/explain";
let leaving = false;
let touchY = null;

const onLanding = () => document.body.classList.contains("is-landing") && !document.body.classList.contains("gate-leaving");
const insideWidget = (t) => t instanceof Element && t.closest(".nyra, dialog, .mobile-menu, input, textarea, select");

function addHint() {
  const hero = document.querySelector(".hero-pin");
  if (!hero || hero.querySelector(".gate-hint")) return;
  const hint = document.createElement("button");
  hint.type = "button";
  hint.className = "gate-hint";
  hint.setAttribute("aria-label", "Enter BailBrief");
  hint.innerHTML = `<span class="gate-pad" aria-hidden="true"><i></i><i></i></span><span>Swipe or scroll to enter</span>`;
  hint.addEventListener("click", leave);
  hero.append(hint);

  const veil = document.createElement("div");
  veil.className = "gate-veil";
  veil.setAttribute("aria-hidden", "true");
  veil.innerHTML = `<div class="gate-ring"></div><div class="gate-ring r2"></div>
    <div class="gate-mark"><svg viewBox="0 0 48 48"><path d="M24 6v32M12 12h24M12 12l-6 12h12zM36 12l-6 12h12zM17 42h14" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
    <p>Entering BailBrief</p></div>`;
  document.body.append(veil);
}

function leave() {
  if (leaving || !onLanding()) return;
  leaving = true;
  const body = document.body;
  body.classList.add("gate-leaving");
  // 1) the intro lifts away and the court photo pushes in, 2) a gold ring opens,
  // 3) the main page loads behind the veil, 4) the veil fades.
  setTimeout(() => body.classList.add("gate-veiled"), 650);
  setTimeout(() => { location.hash = MAIN_ROUTE; }, 1250);
  setTimeout(() => {
    body.classList.add("gate-reveal");
    setTimeout(() => {
      body.classList.remove("gate-leaving", "gate-veiled", "gate-reveal");
      leaving = false;
    }, 900);
  }, 2100);
}

window.addEventListener("wheel", (e) => {
  if (!onLanding() || insideWidget(e.target)) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  if (Math.abs(e.deltaY) + Math.abs(e.deltaX) > 6) leave();
}, { capture: true, passive: false });

window.addEventListener("touchstart", (e) => { touchY = e.touches[0]?.clientY ?? null; }, { capture: true, passive: true });
window.addEventListener("touchmove", (e) => {
  if (!onLanding() || insideWidget(e.target) || touchY == null) return;
  e.preventDefault();
  if (Math.abs((e.touches[0]?.clientY ?? touchY) - touchY) > 30) leave();
}, { capture: true, passive: false });

window.addEventListener("keydown", (e) => {
  if (!onLanding() || insideWidget(e.target)) return;
  if (["ArrowDown", "PageDown", " ", "End"].includes(e.key)) { e.preventDefault(); e.stopImmediatePropagation(); leave(); }
}, true);

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", addHint);
else addHint();
