"""Agentic layer on top of BailBrief's RAG + LLM pipeline.

The agent takes a goal in plain words ("compare two anticipatory bail cases from
Delhi"), plans which tools to use, calls them one step at a time, reads each
result and then writes a short final answer. Every step is returned so the
website can show the agent "thinking" and acting.

Two planners share the same tools:

* ``llm``   - Groq tool calling. The model chooses the next tool after reading
              the previous results (a ReAct-style loop, at most MAX_STEPS).
* ``rules`` - a deterministic planner used when no Groq key is configured or
              Groq fails, so the agent still works offline and in tests.

The agent never gives personal legal advice: the same guardrails as /api/ask
run before any tool is called, and the explain tool goes through the verified
RAG pipeline (``BailBriefService.ask``).
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from time import perf_counter

from .guardrails import decline_sensitive_request

MAX_STEPS = 6
MAX_GOAL_CHARS = 600
MAX_OBSERVATION_CHARS = 2500

ROUTES = {"home": "#/", "explain": "#/explain", "library": "#/library",
          "compare": "#/compare", "insights": "#/insights", "guide": "#/guide"}

BAIL_TOPICS = {
    "anticipatory": "anticipatory", "pre-arrest": "anticipatory", "pre arrest": "anticipatory",
    "default": "default", "statutory": "default", "interim": "interim",
    "medical": "medical", "health": "medical", "special act": "special-act", "ndps": "special-act",
    "uapa": "special-act", "pmla": "special-act", "regular": "regular",
}

TOOL_SPECS = [
    {
        "name": "search_cases",
        "description": "Semantic search (RAG retrieval) over the indexed Indian bail judgments. "
                       "Returns the closest matching cases with court, year, outcome and a short summary.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What to look for, in plain words."},
        }, "required": ["query"]},
    },
    {
        "name": "get_case",
        "description": "Fetch one case record by its number: court, year, outcome, bail type, statute, summary, facts, reasoning.",
        "parameters": {"type": "object", "properties": {
            "case_id": {"type": "string", "description": "Case number, for example 245."},
        }, "required": ["case_id"]},
    },
    {
        "name": "explain_case",
        "description": "Run the full verified RAG + LLM explanation for one case and return its brief "
                       "(summary, facts, issues, reasoning, outcome). Slow; use once per goal.",
        "parameters": {"type": "object", "properties": {
            "case_id": {"type": "string"},
            "question": {"type": "string", "description": "Optional focus, e.g. why bail was refused."},
        }, "required": ["case_id"]},
    },
    {
        "name": "compare_cases",
        "description": "Compare two cases side by side: outcome, court, year, bail type, statute and facts.",
        "parameters": {"type": "object", "properties": {
            "case_a": {"type": "string"}, "case_b": {"type": "string"},
        }, "required": ["case_a", "case_b"]},
    },
    {
        "name": "case_stats",
        "description": "Count outcomes (granted / rejected) across the index, optionally filtered by a court "
                       "name or bail type keyword.",
        "parameters": {"type": "object", "properties": {
            "court": {"type": "string", "description": "Optional court keyword, e.g. Delhi."},
            "bail_type": {"type": "string", "description": "Optional bail type keyword, e.g. anticipatory."},
        }},
    },
    {
        "name": "bail_guide",
        "description": "Look up the plain-English bail guide: regular, anticipatory, default, interim, medical or special-act bail.",
        "parameters": {"type": "object", "properties": {
            "topic": {"type": "string"},
        }, "required": ["topic"]},
    },
    {
        "name": "open_page",
        "description": "Open a page of the BailBrief website for the user: home, explain, library, compare, "
                       "insights, guide, or case (with case_id), or compare with case_id and case_b.",
        "parameters": {"type": "object", "properties": {
            "page": {"type": "string", "enum": ["home", "explain", "library", "compare", "insights", "guide", "case"]},
            "case_id": {"type": "string"}, "case_b": {"type": "string"},
        }, "required": ["page"]},
    },
]

SYSTEM_PROMPT = """You are the BailBrief research agent, an educational assistant for Indian bail judgments.
Work in steps: think about what you need, call ONE tool, read the result, then decide the next tool.
Use search_cases to find cases, get_case / explain_case for details, compare_cases to compare,
case_stats for numbers, bail_guide for kinds of bail, and open_page to show the most useful page.
Rules:
- Use only facts returned by the tools. Never invent a case, a number or a court.
- Never give personal legal advice or predict what a court will do in someone's own matter.
- Do not name accused persons.
- Use at most 5 tool calls. Call open_page once near the end when a page would help.
- Final answer: 2-5 short sentences in simple English, mention case numbers you used, no markdown tables."""


def _clip(value, limit: int = MAX_OBSERVATION_CHARS) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _case_number(value) -> str | None:
    match = re.search(r"\d+", str(value or ""))
    if match:
        return str(int(match.group(0)))
    text = str(value or "").strip().lower()
    return text if text.startswith("upload-") else None


def _said(outcome) -> str:
    text = str(outcome or "").lower()
    if "granted" in text:
        return "bail was granted"
    if "rejected" in text or "refused" in text:
        return "bail was refused"
    return "the outcome is in the source"


def _brief(record: dict) -> dict:
    return {
        "case_id": record.get("id"), "reference": record.get("reference"), "court": record.get("court"),
        "year": record.get("year"), "outcome": record.get("outcome"), "bail_type": record.get("bailType"),
        "statute": record.get("statutorySection"), "summary": record.get("summary"),
    }


class BailBriefAgent:
    """Plan, call tools and summarise. Stateless; one instance is shared by all requests."""

    def __init__(self, service, *, client=None, time_budget: float | None = None):
        self.service = service
        self.client = client
        self.time_budget = time_budget if time_budget is not None else float(
            os.environ.get("BAILBRIEF_AGENT_SECONDS", "40"))

    # ------------------------------------------------------------------ tools

    def _all_cases(self, owner: str) -> list[dict]:
        return self.service.list_cases(limit=10000, owner=owner)

    def tool_search_cases(self, owner: str, query: str = "", **_) -> dict:
        query = str(query or "").strip()[:300]
        if not query:
            return {"error": "Give a search query."}
        found: list[dict] = []
        route = "keyword"
        retriever = getattr(self.service, "retriever", None)
        if retriever is not None:
            try:
                result = retriever.retrieve(query)
            except Exception:  # noqa: BLE001 - fall back to keyword search
                result = {}
            if result.get("status") == "ok" and result.get("case_reference"):
                route = "semantic"
                ids = [result["case_reference"]["case_id"], *(result.get("related_case_ids") or [])]
                for case_id in ids[:5]:
                    record = self.service.get_case(case_id, owner)
                    if record is not None:
                        found.append(_brief(record))
        if not found:
            words = {w for w in re.findall(r"[a-z]{4,}", query.lower())} - {
                "case", "cases", "bail", "court", "show", "find", "about", "with", "from", "that", "which", "where"}
            scored = []
            for record in self._all_cases(owner):
                hay = " ".join(str(record.get(k, "")) for k in (
                    "court", "outcome", "bailType", "statutorySection", "summary", "comparisonFacts")).lower()
                score = sum(hay.count(word) for word in words)
                if score:
                    scored.append((score, record))
            scored.sort(key=lambda pair: -pair[0])
            found = [_brief(record) for _, record in scored[:5]]
        return {"route": route, "query": query, "matches": found,
                "note": None if found else "No indexed case matched. Try different words or a case number."}

    def tool_get_case(self, owner: str, case_id: str = "", **_) -> dict:
        number = _case_number(case_id)
        record = self.service.get_case(number, owner) if number else None
        if record is None:
            return {"error": f"Case {case_id} is not in the index."}
        sections = record.get("sections") or {}
        return {**_brief(record), "facts": _clip(sections.get("facts", ""), 700),
                "issues": _clip(sections.get("issues", ""), 400),
                "reasoning": _clip(sections.get("reasoning", ""), 700)}

    def tool_explain_case(self, owner: str, case_id: str = "", question: str = "", lang: str = "en",
                          deadline: float = 0.0, **_) -> dict:
        number = _case_number(case_id)
        if not number:
            return {"error": "Give a case number to explain."}
        settings = getattr(self.service, "settings", None)
        needed = (getattr(settings, "timeout", 5.0) or 5.0) + 3
        if deadline and deadline - perf_counter() < needed:
            info = self.tool_get_case(owner, number)
            info["note"] = "Not enough time left for the full AI explanation, so this is the stored case summary."
            return info
        focus = str(question or "").strip()
        prompt = f"{focus} (case {number})" if focus and number not in focus else (focus or f"Explain case {number}")
        answer = self.service.ask(prompt, "plain", owner=owner, lang="en")
        if answer.get("kind") != "answer":
            return {"error": answer.get("message") or "The case could not be explained."}
        pages = [{"label": page.get("label"), "text": _clip(page.get("text", ""), 450)}
                 for page in (answer.get("sections") or [])[:9]]
        return {"case_id": number, "verified_by_llm": bool(answer.get("verified")),
                "notice": answer.get("notice"), "brief": pages, "explain_link": f"#/explain?q=Explain%20case%20{number}"}

    def tool_compare_cases(self, owner: str, case_a: str = "", case_b: str = "", **_) -> dict:
        a, b = self.tool_get_case(owner, case_a), self.tool_get_case(owner, case_b)
        if "error" in a or "error" in b:
            return {"error": a.get("error") or b.get("error")}
        keys = ("court", "year", "outcome", "bail_type", "statute")
        return {
            "case_a": a, "case_b": b,
            "same": [k for k in keys if a.get(k) == b.get(k)],
            "different": [k for k in keys if a.get(k) != b.get(k)],
            "compare_link": f"#/compare?a={a['case_id']}&b={b['case_id']}",
        }

    def tool_case_stats(self, owner: str, court: str = "", bail_type: str = "", **_) -> dict:
        court_kw, type_kw = str(court or "").lower().strip(), str(bail_type or "").lower().strip()
        rows = [r for r in self._all_cases(owner) if not str(r.get("id", "")).startswith("upload-")]
        if court_kw:
            rows = [r for r in rows if court_kw in str(r.get("court", "")).lower()]
        if type_kw:
            rows = [r for r in rows if type_kw in str(r.get("bailType", "")).lower()]
        outcomes = Counter(r.get("outcome", "Unknown") for r in rows)
        total = len(rows)
        granted = outcomes.get("Bail Granted", 0)
        return {
            "filters": {"court": court or None, "bail_type": bail_type or None}, "cases": total,
            "outcomes": dict(outcomes),
            "granted_percent": round(100 * granted / total, 1) if total else None,
            "top_courts": Counter(r.get("court") for r in rows).most_common(5),
            "note": "Counts describe the index only; they do not predict any future decision.",
        }

    def tool_bail_guide(self, owner: str, topic: str = "", **_) -> dict:
        text = str(topic or "").lower()
        wanted = next((book_id for key, book_id in BAIL_TOPICS.items() if key in text), None)
        books = self.service.get_bail_books()
        if wanted:
            books = [book for book in books if book["id"] == wanted] or books
        return {"entries": [{k: book.get(k) for k in ("title", "statutory_provision", "plain_english", "key_factors")}
                            for book in books[:6]], "guide_link": "#/guide"}

    def tool_open_page(self, owner: str, page: str = "", case_id: str = "", case_b: str = "", **_) -> dict:
        page = str(page or "").lower().strip()
        a, b = _case_number(case_id), _case_number(case_b)
        if page == "case" and a:
            route = f"#/case/{a}"
        elif page == "compare" and a and b:
            route = f"#/compare?a={a}&b={b}"
        elif page == "explain" and a:
            route = f"#/explain?q=Explain%20case%20{a}"
        elif page in ROUTES:
            route = ROUTES[page]
        else:
            return {"error": f"Unknown page {page!r}."}
        return {"opened": route}

    def call(self, name: str, args: dict, owner: str, lang: str, deadline: float) -> dict:
        handler = getattr(self, f"tool_{name}", None)
        if handler is None or name not in {spec["name"] for spec in TOOL_SPECS}:
            return {"error": f"Unknown tool {name}."}
        try:
            safe_args = {k: v for k, v in (args or {}).items() if isinstance(k, str) and k not in ("owner", "deadline")}
            return handler(owner, lang=lang, deadline=deadline, **safe_args)
        except TypeError:
            return {"error": f"Bad arguments for {name}."}

    # --------------------------------------------------------------- planners

    def run(self, goal: str, owner: str = "local", lang: str = "en") -> dict:
        started = perf_counter()
        deadline = started + self.time_budget
        goal = " ".join(str(goal or "").split())[:MAX_GOAL_CHARS]
        if not goal:
            return {"kind": "empty", "message": "Tell the agent what you want to find out."}
        if refusal := decline_sensitive_request(goal):
            return {"kind": "declined", "goal": goal, "planner": "guardrail", "steps": [],
                    "answer": refusal + " I can explain how courts decided recorded cases instead.",
                    "actions": [], "elapsed_ms": 0}

        steps: list[dict] = []
        planner = "rules"
        answer = None
        if self._llm_ready():
            try:
                answer = self._run_llm(goal, owner, lang, deadline, steps)
                planner = "llm"
            except Exception as error:  # noqa: BLE001 - any Groq failure falls back to rules
                steps.append({"type": "note", "thought": f"The AI planner is unavailable ({type(error).__name__}), "
                                                         "so I switched to the built-in planner."})
                answer = None
        if answer is None:
            answer = self._run_rules(goal, owner, lang, deadline, steps)
            if planner == "llm":
                planner = "rules"

        actions = [{"type": "navigate", "route": s["result"]["opened"]} for s in steps
                   if s.get("tool") == "open_page" and isinstance(s.get("result"), dict) and s["result"].get("opened")]
        return {
            "kind": "agent", "goal": goal, "planner": planner,
            "plan": [s["thought"] for s in steps if s.get("type") == "tool" and s.get("thought")],
            "steps": steps, "answer": answer, "actions": actions[-1:],
            "elapsed_ms": round((perf_counter() - started) * 1000),
            "disclaimer": "Educational explanation of recorded judgments, not legal advice.",
        }

    def _step(self, steps: list, name: str, args: dict, thought: str, owner: str, lang: str, deadline: float) -> dict:
        began = perf_counter()
        result = self.call(name, args, owner, lang, deadline)
        steps.append({"type": "tool", "n": len([s for s in steps if s.get("type") == "tool"]) + 1,
                      "tool": name, "args": args, "thought": thought, "result": result,
                      "ok": "error" not in result, "ms": round((perf_counter() - began) * 1000)})
        return result

    # ---- rule-based planner (offline fallback)

    def _run_rules(self, goal: str, owner: str, lang: str, deadline: float, steps: list) -> str:
        low = goal.lower()
        ids = [str(int(n)) for n in re.findall(r"(?:\bcase|#|\bno\.?)\s*(\d{1,5})", low)]
        if not ids and re.search(r"\bcompare\b", low):
            ids = [str(int(n)) for n in re.findall(r"\b(\d{1,5})\b", low)]
        topic = next((book for key, book in BAIL_TOPICS.items() if re.search(rf"\b{re.escape(key)}\b", low)), None)
        wants_stats = re.search(r"\b(how many|how often|percent|percentage|statistic|stats|rate|ratio|count|trend|most)\b", low)
        wants_compare = re.search(r"\b(compare|comparison|versus|vs\.?|difference)\b", low)
        wants_guide = re.search(r"\b(what is|what's|meaning|define|explain)\b", low) and topic and not ids
        court = next((m for m in ("supreme", "delhi", "bombay", "madras", "calcutta", "allahabad", "kerala",
                                   "karnataka", "punjab", "gujarat", "rajasthan", "patna", "orissa", "telangana")
                      if m in low), "")
        s = lambda *a: self._step(steps, *a, owner, lang, deadline)  # noqa: E731
        parts: list[str] = []

        if wants_stats:
            stats = s("case_stats", {"court": court, "bail_type": topic or ""},
                      "The goal asks for numbers, so I will count outcomes in the index.")
            if stats.get("cases"):
                where = " ".join(x for x in (topic and f"{topic} bail", court and f"{court.title()} court") if x)
                parts.append(f"I counted {stats['cases']} indexed case{'' if stats['cases'] == 1 else 's'}{(' for ' + where) if where else ''}. "
                             f"Bail was granted in about {stats['granted_percent']}% of them. "
                             "These numbers describe the index only and do not predict any decision.")
            s("open_page", {"page": "insights"}, "The Insights page has charts for these numbers.")
            return " ".join(parts) or "I could not find matching cases to count."

        if wants_guide:
            guide = s("bail_guide", {"topic": topic}, f"This is a question about {topic} bail, so I will read the bail guide.")
            entry = (guide.get("entries") or [{}])[0]
            parts.append(f"{entry.get('title')}: {entry.get('plain_english')} It falls under {entry.get('statutory_provision')}.")
            found = s("search_cases", {"query": f"{topic} bail"}, "Next I will find a real case about it as an example.")
            example = (found.get("matches") or [None])[0]
            if example:
                parts.append(f"For an example, see {example['reference']} from the {example['court']}, where "
                             f"{_said(example['outcome'])}.")
            s("open_page", {"page": "guide"}, "The Bail guide page explains this in more detail.")
            return " ".join(parts)

        if wants_compare:
            if len(ids) < 2:
                found = s("search_cases", {"query": goal}, "I need two cases to compare, so I will search for matching ones.")
                ids = (ids + [str(m["case_id"]) for m in found.get("matches", []) if str(m["case_id"]) not in ids])[:2]
            if len(ids) >= 2:
                cmp = s("compare_cases", {"case_a": ids[0], "case_b": ids[1]},
                        f"Now I will compare case {ids[0]} with case {ids[1]}.")
                if "error" not in cmp:
                    a, b = cmp["case_a"], cmp["case_b"]
                    parts.append(f"In case {a['case_id']} ({a['court']}, {a['year']}) {_said(a['outcome'])}, "
                                 f"while in case {b['case_id']} ({b['court']}, {b['year']}) {_said(b['outcome'])}.")
                    if cmp["different"]:
                        parts.append("They differ in " + ", ".join(k.replace("_", " ") for k in cmp["different"]) + ".")
                    s("open_page", {"page": "compare", "case_id": ids[0], "case_b": ids[1]},
                      "I will open the Compare page with both cases side by side.")
                else:
                    parts.append(cmp["error"])
            else:
                parts.append("I could not find two matching cases to compare. Try giving two case numbers.")
            return " ".join(parts)

        if not ids:
            found = s("search_cases", {"query": goal}, "First I will search the judgment index for the closest case.")
            ids = [str(m["case_id"]) for m in found.get("matches", [])][:1]
            if not ids:
                s("open_page", {"page": "library"}, "Nothing matched, so I will open the Case library to browse.")
                return "I could not find a matching case. I opened the Case library so you can browse or filter."
        case_id = ids[0]
        info = s("get_case", {"case_id": case_id}, f"I will read the record of case {case_id}.")
        if "error" in info:
            return info["error"]
        brief = s("explain_case", {"case_id": case_id, "question": goal},
                  "Then I will run the verified RAG + LLM explanation for it.")
        parts.append(f"The closest case is {info['reference']} from the {info['court']} ({info['year']}). "
                     f"There, {_said(info['outcome'])}.")
        summary = info.get("summary") or ""
        if summary:
            parts.append(summary.rstrip(".") + ".")
        if "error" not in brief:
            s("open_page", {"page": "explain", "case_id": case_id}, "I will open the full explained brief for you.")
        else:
            s("open_page", {"page": "case", "case_id": case_id}, "I will open the case page for you.")
        return " ".join(parts)

    # ---- LLM tool-calling planner

    def _llm_ready(self) -> bool:
        settings = getattr(self.service, "settings", None)
        return bool(self.client is not None or (settings and settings.api_key))

    def _client(self):
        if self.client is None:
            from groq import Groq
            self.client = Groq(api_key=self.service.settings.api_key, base_url="https://api.groq.com", max_retries=0)
        return self.client

    def _budget_ok(self) -> bool:
        explainer = getattr(self.service, "explainer", None)
        budget = getattr(explainer, "budget", None) or getattr(getattr(self.service, "translator", None), "budget", None)
        return budget.take() if budget is not None else True

    def _run_llm(self, goal: str, owner: str, lang: str, deadline: float, steps: list) -> str:
        settings = self.service.settings
        model = getattr(settings, "model", None) or "openai/gpt-oss-120b"
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": goal}]
        tools = [{"type": "function", "function": spec} for spec in TOOL_SPECS]
        for _ in range(MAX_STEPS):
            remaining = deadline - perf_counter()
            if remaining < 4:
                break
            if not self._budget_ok():
                raise RuntimeError("groq_budget_exhausted")
            completion = self._client().with_options(timeout=min(remaining, 20), max_retries=0).chat.completions.create(
                model=model, messages=messages, tools=tools, tool_choice="auto",
                max_completion_tokens=900, temperature=0.2,
            )
            message = completion.choices[0].message
            calls = getattr(message, "tool_calls", None) or []
            if not calls:
                text = (message.content or "").strip()
                if not text:
                    raise RuntimeError("empty_answer")
                return text
            messages.append({"role": "assistant", "content": message.content or "",
                             "tool_calls": [{"id": c.id, "type": "function",
                                             "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                            for c in calls]})
            thought = (message.content or "").strip()
            for call in calls[:2]:
                try:
                    args = json.loads(call.function.arguments or "{}")
                except ValueError:
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                result = self._step(steps, call.function.name, args,
                                    thought or f"Calling {call.function.name}.", owner, lang, deadline)
                thought = ""
                messages.append({"role": "tool", "tool_call_id": call.id, "content": _clip(result)})
            for call in calls[2:]:
                messages.append({"role": "tool", "tool_call_id": call.id, "content": '{"error": "One or two tools per turn."}'})
        # Out of steps or time: ask once for the final answer without tools.
        if deadline - perf_counter() > 3 and self._budget_ok():
            messages.append({"role": "user", "content": "Write the final answer now from the tool results."})
            completion = self._client().with_options(timeout=max(1, deadline - perf_counter()), max_retries=0)\
                .chat.completions.create(model=model, messages=messages, max_completion_tokens=500, temperature=0.2)
            text = (completion.choices[0].message.content or "").strip()
            if text:
                return text
        raise RuntimeError("agent_out_of_time")
