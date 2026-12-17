/**
 * Answer language without a server key: when the server could not translate an answer
 * (no GROQ_API_KEY), translate it in the browser with Chrome's built-in on-device
 * Translator, where available. Source passages stay in English, as on the server.
 */
const realFetch = window.fetch.bind(window);
const translators = new Map();

async function translator(lang) {
  if (!("Translator" in self)) return null;
  if (translators.has(lang)) return translators.get(lang);
  const make = (async () => {
    try {
      const availability = await self.Translator.availability({ sourceLanguage: "en", targetLanguage: lang });
      if (availability === "unavailable") return null;
      return await self.Translator.create({ sourceLanguage: "en", targetLanguage: lang });
    } catch { return null; }
  })();
  translators.set(lang, make);
  return make;
}

async function localize(data) {
  const lang = data.requestedLang;
  const t = lang && await translator(lang);
  if (!t) return data;
  const tr = async (s) => (typeof s === "string" && s.trim() ? t.translate(s) : s);
  try {
    const out = { ...data };
    for (const key of ["title", "message", "disclaimer", "notice"]) out[key] = await tr(out[key]);
    if (Array.isArray(out.sections)) {
      out.sections = await Promise.all(out.sections.map(async (s) => ({ ...s, label: await tr(s.label), text: await tr(s.text) })));
    }
    out.lang = lang;
    out.translationUnavailable = false;
    out.translationNote = "Translated in your browser from the verified English explanation. Source passages are shown in the original English.";
    return out;
  } catch { return data; }
}

window.fetch = async (input, init) => {
  const response = await realFetch(input, init);
  const url = typeof input === "string" ? input : input?.url || "";
  if (!/\/api\/(ask|upload)\b/.test(url) || !response.ok) return response;
  let data;
  try { data = await response.clone().json(); } catch { return response; }
  if (!data?.translationUnavailable || !data.requestedLang) return response;
  const out = await localize(data);
  if (out === data) return response;
  return new Response(JSON.stringify(out), { status: response.status, headers: { "Content-Type": "application/json" } });
};
