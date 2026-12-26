"""Authentication, strict Origin validation, and canonical path-traversal jail for TensorLang Web IDE."""

from __future__ import annotations

import functools
import json
import os
import secrets
from typing import Callable, Optional, Tuple
from urllib.parse import urlparse

from flask import current_app, jsonify, request

AUTH_HEADER = "X-TL-Auth-Token"

# Per-server-boot cryptographic session token (256-bit URL-safe entropy)
SESSION_TOKEN: str = secrets.token_urlsafe(32)


def get_session_token(app=None) -> str:
    """Return the active session token for the given Flask app (or module boot token)."""
    target_app = app
    if target_app is None:
        try:
            target_app = current_app._get_current_object()
        except RuntimeError:
            target_app = None
    if target_app is not None:
        configured = target_app.config.get("TL_SESSION_TOKEN")
        if isinstance(configured, str) and configured:
            return configured
    return SESSION_TOKEN


def inject_auth_token_html(html: str, token: Optional[str] = None) -> str:
    """Safely inject ``window.__TL_AUTH_TOKEN__`` into the served ``index.html`` document."""
    tok = token if token is not None else get_session_token()
    safe_json = json.dumps(tok).replace("</", "<\\/")
    bootstrap_tag = (
        f'<script id="tl-auth-bootstrap">window.__TL_AUTH_TOKEN__ = {safe_json};</script>'
    )
    if 'id="tl-auth-bootstrap"' in html:
        return html
    head_idx = html.find("<head>")
    if head_idx != -1:
        insert_at = head_idx + len("<head>")
        return html[:insert_at] + "\n  " + bootstrap_tag + html[insert_at:]
    return bootstrap_tag + "\n" + html


def _normalize_host_port(netloc: str, scheme: str = "http") -> str:
    host_port = (netloc or "").strip().lower()
    if scheme == "http" and host_port.endswith(":80"):
        return host_port[:-3]
    if scheme == "https" and host_port.endswith(":443"):
        return host_port[:-4]
    return host_port


def validate_origin_request(req) -> Tuple[bool, str]:
    """Validate ``Origin`` header against ``Host`` when ``Origin`` is present."""
    origin = (req.headers.get("Origin") or "").strip()
    if not origin:
        return True, ""
    if origin.lower() == "null":
        return False, "Cross-origin 'null' Origin is forbidden"

    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False, "Malformed Origin header"

    req_scheme = (req.scheme or parsed.scheme or "http").lower()
    expected_host = _normalize_host_port(req.host or "", req_scheme)
    actual_origin_host = _normalize_host_port(parsed.netloc, parsed.scheme.lower())

    if not expected_host or actual_origin_host != expected_host:
        return False, f"Cross-origin request forbidden (Origin {origin!r} != Host {req.host!r})"
    return True, ""


def check_request_auth(req=None, app=None) -> Optional[Tuple[dict, int]]:
    """Verify Origin/Host match and ``X-TL-Auth-Token`` header.

    Returns ``None`` if authorized, or ``(error_dict, http_status)`` on failure.
    """
    req_obj = req if req is not None else request
    app_obj = app
    if app_obj is None:
        try:
            app_obj = current_app._get_current_object()
        except RuntimeError:
            app_obj = None

    origin_ok, origin_err = validate_origin_request(req_obj)
    if not origin_ok:
        return {"ok": False, "error": origin_err}, 403

    if app_obj is not None and app_obj.config.get("TESTING_DISABLE_AUTH") is True:
        return None

    provided = req_obj.headers.get(AUTH_HEADER, "")
    if not provided:
        return {"ok": False, "error": f"Authentication required: missing {AUTH_HEADER}"}, 401

    expected = get_session_token(app_obj)
    if not secrets.compare_digest(str(provided), str(expected)):
        return {"ok": False, "error": f"Invalid {AUTH_HEADER} token"}, 403

    return None


def require_auth(func: Callable) -> Callable:
    """Flask route decorator enforcing strict Origin check + ``X-TL-Auth-Token``."""

    @functools.wraps(func)
    def _wrapped(*args, **kwargs):
        failure = check_request_auth(request, current_app)
        if failure is not None:
            payload, status = failure
            return jsonify(payload), status
        return func(*args, **kwargs)

    return _wrapped


def resolve_jailed_path(
    root_dir: str,
    rel_path: str,
    *,
    allow_root: bool = False,
) -> Tuple[Optional[str], Optional[str], int]:
    """Resolve ``rel_path`` strictly inside ``root_dir`` using ``os.path.commonpath``.

    Returns ``(full_path, normalized_rel_path, 200)`` on success, or
    ``(None, error_message, status_code)`` when invalid or escaping the workspace jail.
    """
    if not isinstance(rel_path, str) or "\x00" in rel_path:
        return None, "Invalid path parameter", 400

    raw = rel_path.strip()
    real_root = os.path.realpath(os.path.abspath(root_dir))

    if not raw:
        if allow_root:
            return real_root, "", 200
        return None, "Missing path parameter", 400

    drive, _ = os.path.splitdrive(raw)
    if drive or ":" in raw:
        return None, "Drive-qualified or colon path is forbidden", 403

    if raw.startswith(("/", "\\")):
        return None, "Absolute path is forbidden", 403

    slash_norm = raw.replace("\\", "/")
    raw_parts = slash_norm.split("/")
    if any(part == ".." for part in raw_parts):
        return None, "Path traversal ('..') is forbidden", 403

    clean_parts = [part for part in raw_parts if part not in ("", ".")]
    if not clean_parts:
        if allow_root:
            return real_root, "", 200
        return None, "Empty relative path", 400

    cand_abs = os.path.abspath(os.path.join(real_root, *clean_parts))
    real_cand = os.path.realpath(cand_abs)

    try:
        common_abs = os.path.commonpath([real_root, cand_abs])
        common_real = os.path.commonpath([real_root, real_cand])
    except ValueError:
        return None, "Cross-drive path traversal is forbidden", 403

    if common_abs != real_root or common_real != real_root:
        return None, "Access outside workspace root is forbidden", 403

    if not allow_root and (cand_abs == real_root or real_cand == real_root):
        return None, "Targeting workspace root directly is forbidden", 400

    clean_rel = os.path.relpath(cand_abs, real_root).replace("\\", "/")
    if clean_rel == ".":
        clean_rel = ""
    return cand_abs, clean_rel, 200
