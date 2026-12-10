"""Configuration defaults for the BailBrief Flask application.

Every value can be overridden with an environment variable prefixed with
BAILBRIEF_, for example BAILBRIEF_RATE_LIMIT_PER_MINUTE=10.
"""

from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = BACKEND_ROOT.parent.parent
# Prefer the v3 redesign when it is installed next to the backend, else the original UI.
_FRONTEND_CANDIDATES = (
    WORKSPACE_ROOT / "bailbrief-v3-frontend",
    WORKSPACE_ROOT / "bailbrief-frontend" / "BB" / "BAILBRIF",
)
DEFAULT_FRONTEND_DIR = next((path for path in _FRONTEND_CANDIDATES if (path / "index.html").is_file()),
                            _FRONTEND_CANDIDATES[-1])


class Config:
    LOG_LEVEL = "INFO"
    BUNDLE_DIR = str(BACKEND_ROOT / "artifacts" / "bundle")
    MODEL_DIR = str(BACKEND_ROOT / "artifacts" / "models" / "bge-small-en-v1.5")
    FRONTEND_DIR = str(DEFAULT_FRONTEND_DIR)
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024
    # Per-visitor limits on /api/ask and /api/upload (the routes that can call Groq).
    RATE_LIMIT_PER_MINUTE = 8
    RATE_LIMIT_PER_DAY = 200
    # Number of reverse proxies in front of the app (Render uses one) so the
    # visitor's real IP is used for rate limiting.
    TRUSTED_PROXIES = 0
    SECURE_COOKIES = False
    # In production, report unhealthy (HTTP 503) instead of serving sample data.
    REQUIRE_INDEX = False
