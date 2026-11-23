"""JavaScript rendering fallback: re-render a JS-only HTML page with the user's own headless Chrome or Edge.

Used only when an HTML page fetched the normal way yields (almost) no text and its markup looks like a
single-page-app shell (:func:`looks_js_rendered`). The browser:

* reaches the network only through :class:`fresh_web.guardproxy.GuardProxy` (the same address policy as every
  other fetch; loopback is not bypassed, QUIC and non-proxied WebRTC UDP are off);
* runs with a fresh temporary profile (no extensions, sync, first-run or background networking), its own
  sandbox left on, ``--headless=new --dump-dom`` with a virtual-time budget;
* is bounded by a hard wall-clock timeout, after which its whole process tree is killed (a Job object on
  Windows, a process group on POSIX), and by an output cap; the profile directory is always deleted.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Mapping, Optional, Sequence

from .netguard import NetGuard

log = logging.getLogger("fresh_web.render")

MODES = ("auto", "off")
_PROFILE_PREFIX = "fresh-web-browser-"
_STALE_AFTER = 3600.0  # seconds; leftover profiles of a crashed process are swept after this
_VIRTUAL_TIME_MS = 5000
_MAX_PARALLEL = 2


class RenderError(Exception):
    """Rendering failed; the message is short and safe to show."""


# ---------------------------------------------------------------------------- discovery
def _candidates(platform: str, env: Mapping[str, str]) -> List[str]:
    if platform.startswith("win"):
        bases = [env.get("PROGRAMFILES", r"C:\Program Files"), env.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                 env.get("LOCALAPPDATA", "")]
        rel = [r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
               r"Chromium\Application\chrome.exe"]
        return [base + "\\" + r for r in rel for base in bases if base]
    if platform == "darwin":
        apps = ["Google Chrome.app/Contents/MacOS/Google Chrome", "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "Chromium.app/Contents/MacOS/Chromium"]
        home = env.get("HOME", "")
        roots = ["/Applications"] + ([home + "/Applications"] if home else [])
        return [f"{root}/{app}" for app in apps for root in roots]
    return [f"{d}/{n}" for n in ("google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable",
                                 "chromium", "chromium-browser") for d in ("/usr/bin", "/opt/google/chrome")]


_PATH_NAMES = ("google-chrome", "google-chrome-stable", "chrome", "msedge", "microsoft-edge", "microsoft-edge-stable",
               "chromium", "chromium-browser")


@dataclass
class Discovery:
    path: Optional[str]
    problem: str = ""  # why FRESH_WEB_BROWSER was not used, or that nothing was found


def find_browser(env: Optional[Mapping[str, str]] = None, platform: Optional[str] = None,
                 isfile: Callable[[str], bool] = os.path.isfile,
                 which: Callable[[str], Optional[str]] = shutil.which) -> Discovery:
    """Locate Chrome, Edge or Chromium: FRESH_WEB_BROWSER first, then standard install paths, then PATH."""
    env = os.environ if env is None else env
    platform = platform or sys.platform
    explicit = (env.get("FRESH_WEB_BROWSER") or "").strip().strip('"')
    if explicit:
        path = os.path.expanduser(explicit)
        if platform.startswith("win") and not path.lower().endswith(".exe"):
            # A .cmd/.bat would run through cmd.exe, which re-parses the page URL argument (& | % ...).
            return Discovery(None, "FRESH_WEB_BROWSER must point to an .exe on Windows")
        if not isfile(path):
            return Discovery(None, "FRESH_WEB_BROWSER does not point to a file")
        return Discovery(path)
    for path in _candidates(platform, env):
        if isfile(path):
            return Discovery(path)
    for name in _PATH_NAMES:
        found = which(name)
        if found and (not platform.startswith("win") or found.lower().endswith(".exe")):
            return Discovery(found)
    return Discovery(None, "no Chrome, Edge or Chromium found")


def browser_name(path: str) -> str:
    base = os.path.basename(path).lower()
    if "edge" in base:
        return "Edge"
    if "chromium" in base:
        return "Chromium"
    if "chrome" in base:
        return "Chrome"
    return os.path.basename(path) or "browser"


# ---------------------------------------------------------------------------- heuristic
# An application mount point that is empty (or holds only a comment or a short "Loading..." text).
_MOUNT_IDS = (r"root|app|__next|__nuxt|___gatsby|svelte|react-root|react-app|app-root|main-app|application|vue-app"
              r"|q-app|spa-root|ember-app")
_EMPTY_MOUNT = re.compile(
    r"<(div|main|section)\b[^>]{0,300}?\bid\s*=\s*[\"']?(?:" + _MOUNT_IDS + r")[\"']?(?=[\s/>])[^>]{0,300}>"
    r"\s*(?:<!--[^<>]{0,200}-->\s*)*[^<]{0,60}</\1\s*>"
    r"|<(app-root|ng-app)\b[^>]{0,300}>\s*(?:<!--[^<>]{0,200}-->\s*)*[^<]{0,60}</\2\s*>",
    re.IGNORECASE,
)
_JS_NOTICE = re.compile(
    r"(?:enable|turn on|activate|allow|switch on)\s+(?:your\s+)?javascript"
    r"|javascript\s+(?:is\s+)?(?:required|disabled|must be enabled|needs to be enabled|is needed)"
    r"|(?:requires?|need|needs)\s+(?:to\s+)?(?:enable\s+)?javascript"
    r"|javascript\s+(?:aktivieren|einschalten)|(?:включите|включить)\s+javascript"
    r"|(?:activez|activer)\s+(?:le\s+)?javascript|(?:habilita|habilitar|activa|activar|ative|ativar)\s+(?:el\s+|o\s+)?javascript",
    re.IGNORECASE,
)
# A front-end bundle: module scripts or the usual build-output names.
_BUNDLE = re.compile(
    r"<script\b[^>]{0,300}\btype\s*=\s*[\"']?module"
    r"|<script\b[^>]{0,300}\bsrc\s*=\s*[\"']?[^\"'>\s]{0,300}(?:/_next/|/_nuxt/|/static/js/|/assets/index[-.])"
    r"|<script\b[^>]{0,300}\bsrc\s*=\s*[\"']?(?:[^\"'>\s]{0,300}/)?"
    r"(?:main|app|bundle|runtime|vendor|vendors|index|chunk-vendors|polyfills)[.-][^\"'>\s/]{0,120}\.js",
    re.IGNORECASE,
)
_PASSWORD = re.compile(r"<input\b[^>]{0,300}\btype\s*=\s*[\"']?password", re.IGNORECASE)
_META_REFRESH = re.compile(r"<meta\b[^>]{0,300}http-equiv\s*=\s*[\"']?refresh", re.IGNORECASE)
_SCAN = 400_000  # characters of markup inspected (SPA shells are small; the signals sit near the top)


def looks_js_rendered(html: str, text: str) -> bool:
    """True when *html* is very probably an app shell whose content only JavaScript would produce.

    Conservative on purpose: rendering costs a browser start. It needs little extracted *text* and a strong
    signal (an empty mount point, an "enable JavaScript" notice, a front-end bundle), and never fires for pages
    with a password field (login walls stay login walls) or a meta refresh (the browser would follow it)."""
    if len(text) > 5000:
        return False
    chars = len(" ".join(text.split()))
    if chars >= 400:
        return False
    head = html[:_SCAN]
    if "<script" not in head.lower():
        return False  # nothing could render it
    if _PASSWORD.search(head) or _META_REFRESH.search(head):
        return False
    if _EMPTY_MOUNT.search(head):
        return True
    if chars < 250 and _JS_NOTICE.search(head):
        return True
    return chars < 80 and bool(_BUNDLE.search(head))


# ---------------------------------------------------------------------------- process control
class _Tree:
    """Kills a started process and everything it spawned (Windows Job object / POSIX process group)."""

    def __init__(self, proc: "subprocess.Popen[bytes]") -> None:
        self.proc = proc
        self._job = None
        if os.name == "nt":
            try:
                self._job = _WinJob()
                self._job.assign(proc)
            except OSError as exc:
                log.debug("job object unavailable (%s); falling back to taskkill", exc)
                if self._job is not None:
                    self._job.close()
                self._job = None

    def kill(self) -> None:
        if os.name == "nt":
            if self.proc.poll() is None:
                # The parent/child walk also catches a child started before the process joined the job.
                taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
                try:
                    subprocess.run([taskkill, "/T", "/F", "/PID", str(self.proc.pid)], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=10, creationflags=0x08000000)
                except (OSError, subprocess.SubprocessError):
                    pass
            if self._job is not None:
                self._job.terminate()
        else:
            import signal

            try:
                os.killpg(self.proc.pid, signal.SIGKILL)  # start_new_session: the group id is the pid
            except (ProcessLookupError, PermissionError):
                pass
        if self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - the OS refused to kill it
            log.warning("browser process %s did not exit after being killed", self.proc.pid)

    def close(self) -> None:
        if self._job is not None:
            self._job.close()  # KILL_ON_JOB_CLOSE: anything still in the job dies here
            self._job = None


class _WinJob:
    """A Windows Job object with KILL_ON_JOB_CLOSE: the tree dies with the job, even if fresh-web crashes."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount",
                                                       "OtherOperationCount", "ReadTransferCount",
                                                       "WriteTransferCount", "OtherTransferCount")]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        self._ctypes = ctypes
        self._k32 = k32
        self.handle = k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            err = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(err)

    def assign(self, proc: "subprocess.Popen[bytes]") -> None:
        if not self._k32.AssignProcessToJobObject(self.handle, int(proc._handle)):  # type: ignore[attr-defined]
            raise self._ctypes.WinError(self._ctypes.get_last_error())

    def terminate(self) -> None:
        if self.handle:
            self._k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self._k32.CloseHandle(self.handle)
            self.handle = None


def _remove_tree(path: str) -> bool:
    """Delete a profile directory; a killed browser can hold files open for a moment on Windows."""
    def retry(func, p, _exc):
        try:
            os.chmod(p, 0o700)
            func(p)
        except OSError:
            pass

    # onerror is deprecated from Python 3.12 (onexc), but 3.9-3.11 only know onerror.
    handler = {"onexc": retry} if sys.version_info >= (3, 12) else {"onerror": retry}
    for attempt in range(25):
        shutil.rmtree(path, **handler)
        if not os.path.exists(path):
            return True
        time.sleep(0.2 if attempt < 10 else 0.5)
    log.warning("could not delete the browser profile %s; it is removed on a later render", path)
    return False


def sweep_stale_profiles(root: str, now: Optional[float] = None) -> int:
    """Delete profile directories older than an hour (left behind only if fresh-web itself was killed)."""
    now = time.time() if now is None else now
    removed = 0
    for path in glob.glob(os.path.join(root, _PROFILE_PREFIX + "*")):
        try:
            if os.path.isdir(path) and now - os.path.getmtime(path) > _STALE_AFTER:
                if _remove_tree(path):
                    removed += 1
        except OSError:
            continue
    return removed


def browser_args(proxy_url: str, profile: str, budget_ms: int, lang: str = "en-US",
                 stop_ms: int = 0) -> List[str]:
    """Command-line switches for one render (without the binary and the URL)."""
    return [
        "--headless=new",
        f"--user-data-dir={profile}",
        f"--proxy-server={proxy_url}",
        "--proxy-bypass-list=<-loopback>",  # do not let localhost / 127.0.0.1 skip the proxy
        "--disable-quic",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--dns-prefetch-disable",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-component-extensions-with-background-pages",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-domain-reliability",
        "--disable-client-side-phishing-detection",
        "--disable-breakpad",
        "--no-pings",
        "--metrics-recording-only",
        "--deny-permission-prompts",
        "--disable-features=Translate,OptimizationHints,MediaRouter,DialMediaRouteProvider,"
        "AutofillServerCommunication,CertificateTransparencyComponentUpdater,InterestFeedContentSuggestions",
        "--mute-audio",
        "--hide-scrollbars",
        "--window-size=1280,2000",
        f"--lang={lang}",
        f"--virtual-time-budget={budget_ms}",
    ] + ([f"--timeout={stop_ms}"] if stop_ms > 0 else []) + ["--dump-dom"]


def _write_preferences(profile: str) -> None:
    """Downloads land inside the throw-away profile (never in the user's Downloads folder)."""
    default = os.path.join(profile, "Default")
    os.makedirs(default, exist_ok=True)
    prefs = {"download": {"default_directory": os.path.join(profile, "downloads"), "prompt_for_download": False},
             "profile": {"default_content_setting_values": {"notifications": 2, "geolocation": 2,
                                                            "media_stream": 2, "automatic_downloads": 2}}}
    with open(os.path.join(default, "Preferences"), "w", encoding="utf-8") as fh:
        json.dump(prefs, fh)


# ---------------------------------------------------------------------------- renderer
@dataclass
class Rendered:
    html: str
    browser: str
    refused: int  # requests the proxy refused (private addresses, malformed targets)
    truncated: bool
    refused_targets: List[str] = field(default_factory=list)


class Renderer:
    """Renders pages with a local browser. *command* (tests) replaces the discovered binary; *guard_factory*
    makes the NetGuard the proxy enforces (default: the same policy as the fetcher)."""

    def __init__(self, allow_private: bool = False, max_bytes: int = 5_000_000, lang: str = "en-US",
                 browser_path: str = "", command: Optional[Sequence[str]] = None,
                 guard_factory: Optional[Callable[[], NetGuard]] = None, tmp_root: Optional[str] = None,
                 env: Optional[Mapping[str, str]] = None) -> None:
        self.allow_private = allow_private
        self.max_bytes = max_bytes
        self.lang = lang
        self._command = list(command) if command else None
        self._browser_path = browser_path
        self._env = env
        self._guard_factory = guard_factory or (lambda: NetGuard(allow_private))
        self.tmp_root = tmp_root or tempfile.gettempdir()
        self._discovered: Optional[Discovery] = None
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(_MAX_PARALLEL)
        self._swept = False

    @classmethod
    def from_config(cls, config) -> "Renderer":
        return cls(allow_private=config.allow_private, max_bytes=config.max_bytes, lang=config.region,
                   browser_path=getattr(config, "browser", ""))

    def discovery(self) -> Discovery:
        """Found lazily (and once): pages that never need rendering never look for a browser."""
        with self._lock:
            if self._discovered is None:
                if self._command:
                    self._discovered = Discovery(self._command[0])
                else:
                    env = dict(os.environ if self._env is None else self._env)
                    if self._browser_path:
                        env["FRESH_WEB_BROWSER"] = self._browser_path
                    self._discovered = find_browser(env)
            return self._discovered

    def available(self) -> bool:
        return self.discovery().path is not None

    def name(self) -> str:
        path = self.discovery().path
        if self._command:
            return "browser"
        return browser_name(path) if path else "browser"

    def render(self, url: str, timeout: float) -> Rendered:
        """Load *url* in a headless browser behind the guard proxy and return the serialized DOM."""
        found = self.discovery()
        if not found.path:
            raise RenderError(found.problem or "no browser found")
        command = self._command or [found.path]
        deadline = time.monotonic() + timeout
        if not self._slots.acquire(timeout=max(0.0, timeout - 2.0)):
            raise RenderError("other pages are being rendered; timed out waiting")
        try:
            return self._render(command, url, deadline)
        finally:
            self._slots.release()

    def _render(self, command: List[str], url: str, deadline: float) -> Rendered:
        if not self._swept:
            self._swept = True
            sweep_stale_profiles(self.tmp_root)
        wall = deadline - time.monotonic()
        if wall < 1.0:
            raise RenderError("no time left to render")
        profile = tempfile.mkdtemp(prefix=_PROFILE_PREFIX, dir=self.tmp_root)
        from .guardproxy import GuardProxy

        proxy = GuardProxy(self._guard_factory(), connect_timeout=min(10.0, wall),
                           byte_budget=max(20_000_000, 10 * self.max_bytes))
        tree: Optional[_Tree] = None
        reader: Optional[threading.Thread] = None
        out = bytearray()
        overflow = threading.Event()
        try:
            _write_preferences(profile)
            proxy.start()
            budget_ms = int(max(500, min(_VIRTUAL_TIME_MS, (wall - 1.0) * 1000 / 2)))
            # Virtual time stands still while a request is pending, so a hanging resource would hold the dump
            # back: --timeout makes the browser stop loading and dump what it has well before the hard kill.
            stop_ms = int(max(500, min(wall - 3.0, wall * 0.75) * 1000))
            args = command + browser_args(proxy.url, profile, budget_ms, self.lang, stop_ms) + [url]
            kwargs = {}
            if os.name == "nt":
                kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            else:
                kwargs["start_new_session"] = True
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, cwd=profile, **kwargs)
            tree = _Tree(proc)

            def pump() -> None:
                stream = proc.stdout
                assert stream is not None
                while True:
                    try:
                        chunk = stream.read1(65536)  # type: ignore[attr-defined]
                    except (OSError, ValueError):
                        return
                    if not chunk:
                        return
                    room = self.max_bytes - len(out)
                    out.extend(chunk[:max(0, room)])
                    if len(chunk) > room:
                        overflow.set()
                        return

            reader = threading.Thread(target=pump, name="fw-render-out", daemon=True)
            reader.start()
            timed_out = False
            while True:
                if overflow.is_set():
                    break
                try:
                    proc.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
            tree.kill()  # also after a normal exit: nothing the browser started may outlive the render
            reader.join(timeout=5)
            data = bytes(out)
            if timed_out and not (overflow.is_set() or data.rstrip().lower().endswith(b"</html>")):
                # (a complete dump from a browser that was merely slow to exit is still used)
                raise RenderError(f"the browser did not finish within {wall:.0f}s")
            if not data.strip():
                raise RenderError(f"the browser produced no page (exit code {proc.returncode})")
            html = data.decode("utf-8", errors="replace")
            return Rendered(html, self.name(), len(proxy.refused), overflow.is_set(),
                            [target for target, _ in proxy.refused])
        except OSError as exc:
            raise RenderError(f"could not start the browser ({type(exc).__name__})") from None
        finally:
            if tree is not None:
                if tree.proc.poll() is None:
                    tree.kill()
                tree.close()
                if tree.proc.stdout is not None and (reader is None or not reader.is_alive()):
                    tree.proc.stdout.close()  # (never under a reader still blocked in read: close would wait)
            proxy.stop()
            log.debug("render of %s: %d connection(s) through the proxy to %s", url[:200], len(proxy.allowed),
                      ", ".join(sorted(set(proxy.allowed))[:30]))
            if proxy.refused:
                log.info("render of %s: proxy refused %d request(s): %s", url[:200], len(proxy.refused),
                         "; ".join(f"{t} ({r})" for t, r in proxy.refused[:5]))
            _remove_tree(profile)
