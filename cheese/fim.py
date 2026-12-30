import html
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    import sublime
except ImportError:
    sublime = None  # type: ignore[assignment]

from . import bridge

SETTINGS_FILE = "Cheese.sublime-settings"
PHANTOM_KEY = "cheese_fim"
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DEFAULT_INFILL_SAMPLERS: Tuple[str, ...] = ("top_p", "temperature", "infill")


def _normalize_exts(extensions: Sequence[str]) -> Set[str]:
    result: Set[str] = set()
    for ext in extensions:
        cleaned = ext.strip().lower()
        if cleaned:
            result.add(cleaned if cleaned.startswith(".") else f".{cleaned}")
    return result


def resolve_fim_mode(
    file_path: Optional[str],
    auto_extensions: Sequence[str],
    manual_extensions: Sequence[str],
    content: Optional[str] = None,
) -> str:
    """Return 'manual', 'auto', or 'disabled' using extension policy + content sniffing."""
    manual_set = _normalize_exts(manual_extensions)
    auto_set = _normalize_exts(auto_extensions)

    if file_path:
        p = Path(file_path)
        suffix = p.suffix.lower()
        if suffix in manual_set:
            return "manual"
        if p.name.lower().startswith("in.") and ".lmp" in manual_set:
            return "manual"
        if suffix in auto_set:
            return "auto"

    if bridge.detect_input_program(file_path, content=content) is not None:
        return "manual"
    return "disabled"


def validate_loopback_endpoint(endpoint: str) -> str:
    """Enforce 127.0.0.1 loopback-only HTTP endpoint policy."""
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        raise ValueError(
            f"Endpoint must target http://127.0.0.1 loopback only, got: {endpoint!r}"
        )
    return endpoint


def build_stop_sequences(mode: str, suffix: str, line_after: str = "") -> List[str]:
    """Build 2-stage dynamic stop sequences for FIM completions."""
    stops: List[str] = []
    if mode == "inline":
        stops.append("\n")
    else:
        for line in suffix.splitlines():
            if line.strip():
                stops.append("\n" + line)
                break
        stops.append("\n\n")

    trimmed_after = line_after.strip()
    if trimmed_after and len(trimmed_after) <= 16 and trimmed_after not in stops:
        stops.append(trimmed_after)
    return stops


def postprocess_infill_content(
    content: str,
    stop_type: str = "",
    suffix: str = "",
    line_after: str = "",
) -> str:
    """Trim incomplete limit lines, duplicate boundary newlines, and suffix overlap."""
    if not content:
        return ""
    text = content.replace("\r\n", "\n")
    if stop_type == "limit" and "\n" in text:
        text = text.rsplit("\n", 1)[0]
    if suffix.startswith("\n") and text.endswith("\n"):
        text = text[:-1]
    if line_after and text.endswith(line_after):
        text = text[: -len(line_after)]
    if not text or not text.strip():
        return ""
    return text


def build_infill_payload(
    prefix: str,
    suffix: str,
    input_extra: Optional[List[Dict[str, str]]] = None,
    n_predict: int = 128,
    max_prefix_chars: int = 12000,
    max_suffix_chars: int = 4000,
    temperature: float = 0.0,
    samplers: Optional[Sequence[str]] = DEFAULT_INFILL_SAMPLERS,
    stop: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Build llama-server /infill request JSON payload."""
    clipped_prefix = prefix[-max_prefix_chars:] if max_prefix_chars > 0 else ""
    clipped_suffix = suffix[:max_suffix_chars] if max_suffix_chars > 0 else ""
    payload: Dict[str, Any] = {
        "input_prefix": clipped_prefix,
        "input_suffix": clipped_suffix,
        "n_predict": int(n_predict),
        "temperature": float(temperature),
        "cache_prompt": True,
        "stream": False,
    }
    if samplers:
        payload["samplers"] = list(samplers)
    if stop:
        payload["stop"] = list(stop)
    if input_extra:
        payload["input_extra"] = input_extra
    return payload


def extract_infill_content(response_data: Any) -> str:
    """Extract completion text from a llama-server /infill JSON response."""
    if not isinstance(response_data, dict):
        return ""
    content = response_data.get("content", "")
    return content if isinstance(content, str) else ""


def format_phantom_html(suggestion: str) -> str:
    """Render FIM ghost text as dim gray Sublime minihtml preserving whitespace."""
    escaped = html.escape(suggestion).replace("\t", "    ").replace(" ", "&nbsp;")
    escaped = escaped.replace("\r\n", "\n").replace("\n", "<br>")
    return (
        "<body id='cheese-fim-ghost'>"
        "<style>"
        "body { margin: 0; padding: 0; }"
        ".ghost { color: color(var(--foreground) alpha(0.45)); font-style: italic; }"
        "</style>"
        f"<span class='ghost'>{escaped}</span>"
        "</body>"
    )


class RequestTracker:
    """Thread-safe per-view request generation tracker preventing stale FIM races."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counter = 0
        self._active: Dict[int, Tuple[int, int]] = {}

    def begin(self, view_id: int, cursor_pt: int) -> int:
        with self._lock:
            self._counter += 1
            req_id = self._counter
            self._active[view_id] = (req_id, cursor_pt)
            return req_id

    def cancel(self, view_id: int) -> None:
        with self._lock:
            self._counter += 1
            self._active.pop(view_id, None)

    def is_valid(self, view_id: int, req_id: int, current_cursor_pt: int) -> bool:
        with self._lock:
            state = self._active.get(view_id)
            return state is not None and state == (req_id, current_cursor_pt)

    def has_mismatch(self, view_id: int, current_cursor_pt: Optional[int]) -> bool:
        with self._lock:
            state = self._active.get(view_id)
            if state is None:
                return False
            return current_cursor_pt is None or state[1] != current_cursor_pt


def request_infill_detailed(
    endpoint: str,
    payload: Dict[str, Any],
    timeout_s: float = 5.0,
) -> Tuple[str, str]:
    """POST payload to loopback llama-server /infill and return (content, stop_type)."""
    checked_url = validate_loopback_endpoint(endpoint)
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        checked_url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _DIRECT_OPENER.open(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    content = extract_infill_content(data)
    stop_type = data.get("stop_type", "") if isinstance(data, dict) else ""
    return content, stop_type if isinstance(stop_type, str) else ""


def request_infill(endpoint: str, payload: Dict[str, Any], timeout_s: float = 5.0) -> str:
    """POST payload to loopback llama-server /infill bypassing any HTTP proxies."""
    content, _ = request_infill_detailed(endpoint, payload, timeout_s=timeout_s)
    return content


_TRACKER = RequestTracker()
_TIMERS: Dict[int, threading.Timer] = {}
_TIMERS_LOCK = threading.Lock()
_PHANTOM_SETS: Dict[int, Any] = {}
_ACTIVE_SUGGESTIONS: Dict[int, Tuple[int, str]] = {}
_ACCEPTING_VIEWS: Set[int] = set()


def _load_fim_settings() -> Dict[str, Any]:
    if sublime is None:
        return {}
    s = sublime.load_settings(SETTINGS_FILE)
    return {
        "endpoint": s.get("endpoint", "http://127.0.0.1:8012/infill"),
        "debounce_ms": int(s.get("debounce_ms", 250)),
        "request_timeout_s": float(s.get("request_timeout_s", 4.0)),
        "n_predict": int(s.get("n_predict", 48)),
        "n_predict_inline": int(s.get("n_predict_inline", 32)),
        "n_predict_block": int(s.get("n_predict_block", s.get("n_predict", 48))),
        "temperature": float(s.get("temperature", 0.0)),
        "max_prefix_chars": int(s.get("max_prefix_chars", 6000)),
        "max_suffix_chars": int(s.get("max_suffix_chars", 2000)),
        "auto_extensions": s.get(
            "auto_extensions",
            [".py", ".rs", ".sh", ".pbs", ".slurm", ".toml", ".md"],
        ),
        "manual_extensions": s.get(
            "manual_extensions",
            [".in", ".inp", ".lmp", ".nn"],
        ),
        "python_bin": s.get("python_bin", ""),
        "backend_dir": s.get("backend_dir", ""),
        "env": s.get("env", {}) or {},
    }


def _cancel_timer(view_id: int) -> None:
    with _TIMERS_LOCK:
        timer = _TIMERS.pop(view_id, None)
    if timer is not None:
        timer.cancel()


def clear_view_fim(view: Any, drop_phantom_set: bool = False) -> None:
    vid = view.id()
    _cancel_timer(vid)
    _TRACKER.cancel(vid)
    _ACTIVE_SUGGESTIONS.pop(vid, None)
    pset = _PHANTOM_SETS.pop(vid, None) if drop_phantom_set else _PHANTOM_SETS.get(vid)
    if pset is not None:
        pset.update([])


def _single_cursor_pt(view: Any) -> Optional[int]:
    sels = view.sel()
    if len(sels) != 1 or not sels[0].empty():
        return None
    return int(sels[0].begin())


def _render_suggestion(view: Any, req_id: int, cursor_pt: int, text: str) -> None:
    if sublime is None or not view.is_valid() or not text:
        return
    current_pt = _single_cursor_pt(view)
    if current_pt is None or not _TRACKER.is_valid(view.id(), req_id, current_pt):
        return
    if current_pt != cursor_pt:
        return

    vid = view.id()
    pset = _PHANTOM_SETS.get(vid)
    if pset is None:
        pset = sublime.PhantomSet(view, PHANTOM_KEY)
        _PHANTOM_SETS[vid] = pset

    phantom = sublime.Phantom(
        sublime.Region(cursor_pt, cursor_pt),
        format_phantom_html(text),
        sublime.LAYOUT_INLINE,
    )
    _ACTIVE_SUGGESTIONS[vid] = (cursor_pt, text)
    pset.update([phantom])


def _dispatch_fim_request(
    view: Any,
    req_id: int,
    cursor_pt: int,
    prefix: str,
    suffix: str,
    file_path: Optional[str],
    attach_extra: bool,
    settings: Dict[str, Any],
    completion_mode: str = "inline",
    line_after: str = "",
) -> None:
    if sublime is None:
        return
    vid = view.id()
    if not _TRACKER.is_valid(vid, req_id, cursor_pt):
        return

    extra: Optional[List[Dict[str, str]]] = None
    if attach_extra and file_path:
        extra = bridge.fetch_extra_context(file_path, settings) or None
        if not _TRACKER.is_valid(vid, req_id, cursor_pt):
            return

    n_predict = (
        settings.get("n_predict_inline", 32)
        if completion_mode == "inline"
        else settings.get("n_predict_block", settings.get("n_predict", 48))
    )
    stops = build_stop_sequences(completion_mode, suffix, line_after=line_after)

    payload = build_infill_payload(
        prefix=prefix,
        suffix=suffix,
        input_extra=extra,
        n_predict=n_predict,
        max_prefix_chars=settings["max_prefix_chars"],
        max_suffix_chars=settings["max_suffix_chars"],
        temperature=settings.get("temperature", 0.0),
        samplers=DEFAULT_INFILL_SAMPLERS,
        stop=stops,
    )

    try:
        raw_text, stop_type = request_infill_detailed(
            endpoint=settings["endpoint"],
            payload=payload,
            timeout_s=settings["request_timeout_s"],
        )
    except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError):
        return

    suggestion = postprocess_infill_content(
        raw_text,
        stop_type=stop_type,
        suffix=suffix,
        line_after=line_after,
    )
    if not suggestion or not _TRACKER.is_valid(vid, req_id, cursor_pt):
        return

    sublime.set_timeout(lambda: _render_suggestion(view, req_id, cursor_pt, suggestion), 0)


def schedule_fim(view: Any, manual: bool) -> None:
    if sublime is None or view.settings().get("is_widget"):
        return
    cursor_pt = _single_cursor_pt(view)
    if cursor_pt is None:
        return

    settings = _load_fim_settings()
    file_path = view.file_name()
    head = view.substr(sublime.Region(0, min(view.size(), 8192)))
    mode = resolve_fim_mode(
        file_path,
        settings["auto_extensions"],
        settings["manual_extensions"],
        content=head,
    )
    if not manual and mode != "auto":
        return

    clear_view_fim(view)
    vid = view.id()
    req_id = _TRACKER.begin(vid, cursor_pt)

    size = view.size()
    max_pre = settings["max_prefix_chars"]
    max_suf = settings["max_suffix_chars"]
    prefix = view.substr(sublime.Region(max(0, cursor_pt - max_pre), cursor_pt))
    suffix = view.substr(sublime.Region(cursor_pt, min(size, cursor_pt + max_suf)))
    line_region = view.line(cursor_pt)
    line_before = view.substr(sublime.Region(line_region.a, cursor_pt))
    line_after = view.substr(sublime.Region(cursor_pt, line_region.b))
    attach_extra = manual or mode == "manual"

    if not manual:
        completion_mode = "inline"
    elif mode == "manual" and line_before.strip():
        completion_mode = "inline"
    else:
        completion_mode = "block"

    def run_worker() -> None:
        _dispatch_fim_request(
            view=view,
            req_id=req_id,
            cursor_pt=cursor_pt,
            prefix=prefix,
            suffix=suffix,
            file_path=file_path,
            attach_extra=attach_extra,
            settings=settings,
            completion_mode=completion_mode,
            line_after=line_after,
        )

    if manual:
        threading.Thread(target=run_worker, daemon=True).start()
        return

    delay_s = max(0.0, settings["debounce_ms"] / 1000.0)
    timer = threading.Timer(delay_s, run_worker)
    timer.daemon = True
    with _TIMERS_LOCK:
        _TIMERS[vid] = timer
    timer.start()


def accept_fim(view: Any, edit: Any) -> None:
    vid = view.id()
    active = _ACTIVE_SUGGESTIONS.get(vid)
    if active is None:
        return
    pt, text = active
    _ACCEPTING_VIEWS.add(vid)
    try:
        clear_view_fim(view)
        view.insert(edit, pt, text)
    finally:
        if sublime is not None:
            sublime.set_timeout_async(lambda: _ACCEPTING_VIEWS.discard(vid), 0)
        else:
            _ACCEPTING_VIEWS.discard(vid)


def query_fim_context(
    view: Any, key: str, operator: int, operand: Any
) -> Optional[bool]:
    if sublime is None or key != "cheese_fim_active":
        return None
    is_active = view.id() in _ACTIVE_SUGGESTIONS
    if operator == sublime.OP_EQUAL:
        return is_active == bool(operand)
    if operator == sublime.OP_NOT_EQUAL:
        return is_active != bool(operand)
    return None


def handle_modified_async(view: Any) -> None:
    if view.id() in _ACCEPTING_VIEWS:
        return
    clear_view_fim(view)
    schedule_fim(view, manual=False)


def handle_selection_modified_async(view: Any) -> None:
    vid = view.id()
    current_pt = _single_cursor_pt(view)
    active = _ACTIVE_SUGGESTIONS.get(vid)
    if active is not None and current_pt != active[0]:
        clear_view_fim(view)
        return
    if current_pt is None or _TRACKER.has_mismatch(vid, current_pt):
        clear_view_fim(view)


def handle_close(view: Any) -> None:
    clear_view_fim(view, drop_phantom_set=True)
    _ACCEPTING_VIEWS.discard(view.id())


def unload_all() -> None:
    with _TIMERS_LOCK:
        timers = list(_TIMERS.values())
        _TIMERS.clear()
    for timer in timers:
        timer.cancel()
    for pset in list(_PHANTOM_SETS.values()):
        pset.update([])
    _PHANTOM_SETS.clear()
    _ACTIVE_SUGGESTIONS.clear()
    _ACCEPTING_VIEWS.clear()
