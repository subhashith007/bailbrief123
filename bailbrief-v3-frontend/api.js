/**
 * Client-side API adapter for BailBrief.
 *
 * Thin wrappers around the Flask backend endpoints. The response shapes are
 * passed through unchanged.
 */

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || data.message || `Request failed (${response.status}).`);
    error.status = response.status;
    if (response.status === 429 || data.kind === "rate_limited") {
      error.kind = "rate_limited";
      const wait = parseInt(response.headers.get("Retry-After") || "", 10);
      error.retryAfter = Number.isFinite(wait) ? wait : null;
    }
    throw error;
  }
  return data;
}

/** Optional answer language ("en", "hi", …). Servers without translation ignore it. */
const withLang = (body, lang) => (lang && lang !== "en" ? { ...body, lang } : body);

/** Validate, anonymize, and temporarily index an uploaded judgment via /api/upload. */
export async function indexUploadedJudgment(rawTextOrFile, mode = "plain", lang = "") {
  if (typeof File !== "undefined" && rawTextOrFile instanceof File) {
    const form = new FormData();
    form.append("file", rawTextOrFile);
    form.append("mode", mode === "student" ? "student" : "plain");
    if (lang && lang !== "en") form.append("lang", lang);
    return requestJson("/api/upload", { method: "POST", body: form });
  }
  return requestJson("/api/upload", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(withLang({
      text: String(rawTextOrFile ?? ""),
      mode: mode === "student" ? "student" : "plain"
    }, lang))
  });
}

/** Ask a question against the Flask RAG / guardrail backend. */
export async function askQuestion(question, mode = "plain", lang = "") {
  const query = String(question || "").trim();
  if (!query) {
    return { kind: "empty", message: "Add a question to get started." };
  }
  return requestJson("/api/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(withLang({
      question: query,
      mode: mode === "student" ? "student" : "plain"
    }, lang))
  });
}

/**
 * Return indexed dataset cases (plus any temporary session uploads).
 * `limit` caps the list (server maximum 1200). `view: "summary"` asks the
 * server to leave out the long section text; older servers ignore it.
 */
export async function getCases({ limit, view } = {}) {
  const params = new URLSearchParams();
  if (limit) params.set("limit", String(limit));
  if (view) params.set("view", view);
  const query = params.toString();
  return requestJson(`/api/cases${query ? `?${query}` : ""}`);
}

/** Return a single case record by ID or reference, or null when not found. */
export async function getCase(idOrNumber) {
  const value = String(idOrNumber ?? "").trim();
  if (!value) return null;
  const response = await fetch(`/api/cases/${encodeURIComponent(value)}`);
  if (response.status === 404) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || `Request failed (${response.status}).`);
  }
  return data;
}

/** Return the six educational bail-law volumes shown in the Bail Compendium. */
export async function getBailBooks() {
  return requestJson("/api/bail-books");
}

/** Return backend readiness from /health. */
export async function getHealth() {
  // read the body even on 503, which a production server returns when its index is missing
  const response = await fetch("/health");
  const data = await response.json().catch(() => null);
  if (!data) throw new Error(`Health check failed (${response.status}).`);
  return data;
}

/** Languages the server can answer in: {default, languages:[{code,name,native}], translation_ready}. Null on older servers. */
export async function getLanguages() {
  return requestJson("/api/languages").catch(() => null);
}

/** Results of the backend's evaluation run, for the Method page. Null when unavailable. */
export async function getEvaluation() {
  return requestJson("/api/evaluation").catch(() => null);
}
