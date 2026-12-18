"""Flask entry point for BailBrief static UI, RAG endpoints, and temporary PDF uploads."""

import json
from pathlib import Path
import secrets

from flask import Flask, g, jsonify, request, send_from_directory
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from .agent import TOOL_SPECS, BailBriefAgent
from .config import Config
from .languages import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES, pick_language
from .ratelimit import RateLimiter
from .service import DISCLAIMER, BailBriefService, format_answer
from .upload import UploadValidationError, extract_text_from_upload


# Only these file types are ever served from the frontend folder. Source code,
# dotfiles (.env), data files and anything else are refused.
STATIC_EXTENSIONS = {
    ".html", ".css", ".js", ".mjs", ".map", ".json", ".txt", ".md",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".ico",
    ".woff", ".woff2", ".ttf", ".otf", ".glb", ".gltf", ".mp4", ".webm",
}
BLOCKED_PARTS = {"bailbrief_python", "node_modules", "__pycache__", "data", "artifacts", "tests"}
SESSION_COOKIE = "bb_sid"
LANG_COOKIE = "bb_lang"


def resolve_static(root: Path, filename: str) -> Path | None:
    """Return a file inside root for a public asset path, or None if it must not be served."""
    if not filename or "\\" in filename or "\x00" in filename:
        return None
    parts = filename.split("/")
    if any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        return None
    if any(part.lower() in BLOCKED_PARTS for part in parts[:-1]):
        return None
    if Path(parts[-1]).suffix.lower() not in STATIC_EXTENSIONS:
        return None
    try:
        base = root.resolve(strict=True)
        target = (base / filename).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return target


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config.from_object(Config)
    app.config.from_prefixed_env(prefix="BAILBRIEF")
    if test_config:
        app.config.update(test_config)
    app.logger.setLevel(app.config["LOG_LEVEL"])
    if app.config.get("TRUSTED_PROXIES", 0):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=int(app.config["TRUSTED_PROXIES"]), x_proto=1)

    frontend_dir = Path(app.config["FRONTEND_DIR"])
    builtin_static = Path(__file__).resolve().parent / "static"
    service = BailBriefService.from_config(app.config)
    app.extensions["bailbrief_service"] = service
    agent = BailBriefAgent(service)
    app.extensions["bailbrief_agent"] = agent
    limiter = RateLimiter(
        per_minute=int(app.config["RATE_LIMIT_PER_MINUTE"]),
        per_day=int(app.config["RATE_LIMIT_PER_DAY"]),
    )
    app.extensions["bailbrief_limiter"] = limiter

    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_error):
        return jsonify({"error": "Uploaded file exceeds the 5 MB limit."}), 413

    @app.before_request
    def identify_visitor():
        # A random, unguessable per-browser ID keeps each visitor's uploads private.
        sid = request.cookies.get(SESSION_COOKIE, "")
        g.new_sid = None
        if not (16 <= len(sid) <= 64 and sid.replace("-", "").replace("_", "").isalnum()):
            sid = secrets.token_urlsafe(24)
            g.new_sid = sid
        g.visitor = sid

    @app.after_request
    def harden_response(response):
        if getattr(g, "new_sid", None):
            response.set_cookie(
                SESSION_COOKIE, g.new_sid, max_age=60 * 60 * 24, httponly=True,
                samesite="Lax", secure=bool(app.config.get("SECURE_COOKIES")),
            )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        return response

    def rate_limited():
        allowed, retry_after = limiter.check(request.remote_addr or "unknown")
        if allowed:
            return None
        response = jsonify({
            "kind": "rate_limited",
            "error": "Too many requests. Please wait a moment and try again.",
            "message": "Too many requests. Please wait a moment and try again.",
        })
        response.status_code = 429
        response.headers["Retry-After"] = str(max(1, int(retry_after)))
        return response

    def requested_language(payload: dict | None = None) -> str:
        value = None
        if isinstance(payload, dict):
            value = payload.get("lang") or payload.get("language")
        value = value or request.form.get("lang") or request.args.get("lang") or request.cookies.get(LANG_COOKIE)
        return pick_language(value)

    @app.get("/")
    def index():
        if (frontend_dir / "index.html").is_file():
            return send_from_directory(frontend_dir, "index.html")
        return send_from_directory(builtin_static, "index.html")

    @app.get("/health")
    def health():
        report = service.health()
        code = 503 if report["status"] == "unavailable" and app.config.get("REQUIRE_INDEX") else 200
        return jsonify(report), code

    @app.get("/api/languages")
    def languages():
        # Always offer every language: the server translates with Groq when a key is set, and
        # otherwise the browser translates the English answer itself where it can.
        return jsonify({"default": DEFAULT_LANGUAGE, "languages": SUPPORTED_LANGUAGES,
                        "translation_ready": True, "server_translation": service.translator.ready})

    @app.get("/api/cases")
    def list_cases():
        limit = request.args.get("limit", default=100, type=int)
        limit = max(1, min(limit or 100, 10000))
        records = service.list_cases(limit=limit, owner=g.visitor)
        if request.args.get("view") == "summary":
            # Library and insights only need the list fields; leave out the long section text.
            dropped = ("sections", "sources", "comparisonFacts")
            records = [{k: v for k, v in record.items() if k not in dropped} for record in records]
        return jsonify(records)

    @app.get("/api/cases/<case_id>")
    def get_case(case_id: str):
        record = service.get_case(case_id, owner=g.visitor)
        if record is None:
            return jsonify({"error": "Case not found."}), 404
        return jsonify(record)

    @app.get("/api/bail-books")
    def list_bail_books():
        return jsonify(service.get_bail_books())

    @app.post("/api/ask")
    def ask():
        if limited := rate_limited():
            return limited
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Expected a JSON request body."}), 400
        question = payload.get("question", "")
        mode = payload.get("mode", "plain")
        return jsonify(service.ask(question, mode, owner=g.visitor, lang=requested_language(payload)))

    @app.post("/api/agent")
    def run_agent():
        """Agentic AI: plan, call tools (search, read, explain, compare, stats, guide) and answer."""
        if limited := rate_limited():
            return limited
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Expected a JSON request body."}), 400
        goal = payload.get("goal") or payload.get("question") or ""
        if not isinstance(goal, str):
            return jsonify({"error": "goal must be text."}), 400
        return jsonify(agent.run(goal, owner=g.visitor, lang=requested_language(payload)))

    @app.get("/api/agent/tools")
    def agent_tools():
        return jsonify([{"name": spec["name"], "description": spec["description"]} for spec in TOOL_SPECS])

    @app.post("/api/upload")
    def upload_judgment():
        if limited := rate_limited():
            return limited
        mode = "plain"
        payload = None
        try:
            if "file" in request.files:
                uploaded = request.files["file"]
                mode = request.form.get("mode", "plain")
                raw_text = extract_text_from_upload(uploaded.filename or "", uploaded.stream)
            else:
                payload = request.get_json(silent=True)
                if not isinstance(payload, dict) or "text" not in payload:
                    raise UploadValidationError("Upload a .pdf or .txt file, or provide judgment text.")
                mode = payload.get("mode", "plain")
                raw_text = payload["text"]

            record = service.uploads.add(raw_text, owner=g.visitor)
        except UploadValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        answer = format_answer(record, mode)
        return jsonify(service.localize(answer, requested_language(payload))), 201

    @app.get("/api/evaluation")
    def evaluation():
        # Published accuracy for the About page, written by `python -m bailbrief.evaluate`.
        path = Path(app.config.get("EVALUATION_FILE") or Path(__file__).resolve().parent.parent / "evaluation_results.json")
        if not path.is_file():
            return jsonify({"available": False}), 200
        data = json.loads(path.read_text(encoding="utf-8"))
        results = data.get("results", [])
        return jsonify({
            "available": True,
            "passed": sum(1 for row in results if row.get("passed")),
            "total": len(results),
            "name_leaks": sum(row.get("leaks", 0) for row in results),
            **data.get("meta", {}),
        })

    @app.get("/api/disclaimer")
    def disclaimer():
        return jsonify({"text": DISCLAIMER})

    @app.get("/<path:filename>")
    def frontend_assets(filename: str):
        if filename.startswith("api/"):
            return jsonify({"error": "Not found."}), 404
        for root in (frontend_dir, builtin_static):
            target = resolve_static(root, filename) if root.is_dir() else None
            if target is not None:
                return send_from_directory(target.parent, target.name)
        return jsonify({"error": "Not found."}), 404

    return app
