"""JavaScript rendering fallback: re-render a JS-only HTML page with the user's own headless Chrome or Edge.

Used only when an HTML page fetched the normal way yields (almost) no text and its markup looks like a
single-page-app shell (:func:`looks_js_rendered`). The browser:

* reaches the network only through :class:`fresh_web.guardproxy.GuardProxy`: public addresses only, ALWAYS, even
  with FRESH_WEB_ALLOW_PRIVATE=1 (a page on a private address is not rendered at all); loopback is not bypassed,
  QUIC and non-proxied WebRTC UDP are off;
* runs with a fresh temporary profile (no extensions, sync, first-run or background networking), its own
  sandbox left on, ``--headless=new --dump-dom`` with a virtual-time budget;
* is bounded by a hard wall-clock deadline (the caller passes the time it has left; slot wait, start-up, the
  run and the cleanup all fit in it), after which its whole process tree is killed (a Job object on Windows that
  the process joins before it can start a child, a process group on POSIX), and by an output cap; the profile
  directory (inside a private per-user directory) is always deleted;
* is not used when the DOM or the proxy log shows the browser left the page's host (see
  :func:`navigation_problem`).
"""

from __future__ import annotations

import html as _html
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlsplit

from .domains import host_to_ascii
from .netguard import BlockedAddressError, NetGuard

log = logging.getLogger("fresh_web.render")

MODES = ("auto", "off")
_PROFILE_PREFIX = "fresh-web-browser-"
_STALE_AFTER = 3600.0  # seconds; leftover profiles of a crashed process are swept after this
_VIRTUAL_TIME_MS = 5000
_MAX_PARALLEL = 2


class RenderError(Exception):
    """Rendering failed; the message is short and safe to show. *transient*: trying again may work (a timeout, busy
    slots, a flaky page host); False for outcomes that will repeat (no usable browser, a page that cannot be
    rendered safely), which the caller may cache."""

    def __init__(self, message: str, transient: bool = True) -> None:
        super().__init__(message)
        self.transient = transient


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


# Managed-browser policies that replace the browser's proxy setting. A policy wins over --proxy-server, so with one
# of these set the browser might not use fresh-web's guard proxy at all, and page JavaScript could reach the LAN.
_PROXY_POLICIES = ("ProxyMode", "ProxyServer", "ProxyServerMode", "ProxySettings", "ProxyPacUrl")
_WIN_POLICY_KEYS = {"Chrome": [r"SOFTWARE\Policies\Google\Chrome"], "Chromium": [r"SOFTWARE\Policies\Chromium",
                                                                                 r"SOFTWARE\Policies\Google\Chrome"],
                    "Edge": [r"SOFTWARE\Policies\Microsoft\Edge"]}
_LINUX_POLICY_DIRS = {"Chrome": ["/etc/opt/chrome/policies/managed"], "Chromium": ["/etc/chromium/policies/managed"],
                      "Edge": ["/etc/opt/edge/policies/managed"]}


def _registry_names(hive: str, key: str) -> List[str]:
    """Value names under HKLM/HKCU *key* (empty when the key is absent or this is not Windows)."""
    try:
        import winreg
    except ImportError:
        return []
    names: List[str] = []
    try:
        with winreg.OpenKey(getattr(winreg, hive), key) as handle:
            index = 0
            while True:
                try:
                    names.append(winreg.EnumValue(handle, index)[0])
                except OSError:
                    break
                index += 1
    except OSError:
        pass
    return names


def _policy_files(directory: str) -> List[str]:
    try:
        return [os.path.join(directory, n) for n in sorted(os.listdir(directory)) if n.lower().endswith(".json")]
    except OSError:
        return []


def proxy_policy_problem(path: str, platform: Optional[str] = None,
                         registry: Callable[[str, str], Sequence[str]] = _registry_names,
                         policy_files: Callable[[str], Sequence[str]] = _policy_files) -> str:
    """A non-empty reason when an enterprise policy sets the proxy of the browser at *path* ("" when none is found).

    Windows: ProxyMode / ProxyServer / ProxySettings / ProxyPacUrl under HKLM or HKCU ``SOFTWARE\\Policies\\Google\\Chrome``
    (``Microsoft\\Edge``). Linux: the same names in ``/etc/opt/chrome/policies/managed/*.json`` (Chromium:
    ``/etc/chromium/...``, Edge: ``/etc/opt/edge/...``). macOS (managed preferences) is not inspected: SECURITY.md
    says so, and a render whose browser did not use the proxy is dropped anyway (see navigation_problem)."""
    platform = platform or sys.platform
    kind = browser_name(path)
    wanted = {n.lower() for n in _PROXY_POLICIES}
    if platform.startswith("win"):
        keys = _WIN_POLICY_KEYS.get(kind) or [k for ks in _WIN_POLICY_KEYS.values() for k in ks]
        for hive in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"):
            for key in keys:
                hit = [n for n in registry(hive, key) if n.lower() in wanted]
                if hit:
                    return f"a browser policy sets the proxy ({hive[5:].replace('_', ' ').title()} {key}: {hit[0]})"
    elif platform.startswith("linux"):
        dirs = _LINUX_POLICY_DIRS.get(kind) or [d for ds in _LINUX_POLICY_DIRS.values() for d in ds]
        for directory in dirs:
            for file in policy_files(directory):
                try:
                    with open(file, encoding="utf-8") as fh:
                        data = json.load(fh)
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict):
                    hit = [n for n in data if isinstance(n, str) and n.lower() in wanted]
                    if hit:
                        return f"a browser policy sets the proxy ({file}: {hit[0]})"
    return ""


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

    def __init__(self, proc: "subprocess.Popen[bytes]", job: "Optional[_WinJob]" = None) -> None:
        self.proc = proc
        self._job = job

    def kill(self, until: Optional[float] = None) -> None:
        """Kill the tree. Every wait shares the one monotonic deadline *until* (default: 4 s from now), so the kill can
        never use more than the time the caller reserved for it."""
        if until is None:
            until = time.monotonic() + 4.0

        def left(cap: float) -> float:
            return max(0.05, min(cap, until - time.monotonic()))

        if os.name == "nt":
            if self._job is not None:
                self._job.terminate()  # instant, and every process the browser started is in the job
            elif self.proc.poll() is None:
                # No job (it could not be created or joined): walk the parent/child links. A child that was already
                # orphaned (its parent exited earlier) is not reachable this way.
                taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
                try:
                    subprocess.run([taskkill, "/T", "/F", "/PID", str(self.proc.pid)], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=left(5.0), creationflags=0x08000000)
                except (OSError, subprocess.SubprocessError):
                    pass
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
            self.proc.wait(timeout=left(3.0))
        except subprocess.TimeoutExpired:  # pragma: no cover - the OS refused to kill it
            log.warning("browser process %s did not exit after being killed", self.proc.pid)

    def close(self) -> None:
        if self._job is not None:
            self._job.close()  # KILL_ON_JOB_CLOSE: anything still in the job dies here
            self._job = None


def _start_browser(args: List[str], cwd: str) -> _Tree:
    """Start the browser in its own process group (POSIX) or, on Windows, suspended: it joins a kill-on-close Job
    object BEFORE its first instruction runs, so no child it starts can ever escape the job."""
    kwargs = {}
    job: Optional[_WinJob] = None
    if os.name == "nt":
        try:
            job = _WinJob()
        except OSError as exc:
            log.debug("job object unavailable (%s); falling back to taskkill", exc)
        kwargs["creationflags"] = 0x08000000 | (0x00000004 if job is not None else 0)  # NO_WINDOW | SUSPENDED
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=cwd, **kwargs)
    except BaseException:
        if job is not None:
            job.close()
        raise
    if job is None:
        return _Tree(proc)
    try:
        try:
            job.assign(proc)
        except OSError as exc:  # e.g. a restrictive parent job: still start it, kill it with taskkill /T
            log.debug("could not assign the browser to a job object (%s); falling back to taskkill", exc)
            job.close()
            job = None
        _resume_process(proc)
    except BaseException:
        tree = _Tree(proc, job)
        tree.kill()
        tree.close()
        raise
    return _Tree(proc, job)


def _resume_process(proc: "subprocess.Popen[bytes]") -> None:
    import ctypes
    from ctypes import wintypes

    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    status = ntdll.NtResumeProcess(int(proc._handle))  # type: ignore[attr-defined]
    if status != 0:
        raise OSError(f"could not resume the browser (NTSTATUS {status & 0xFFFFFFFF:#x})")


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


def _remove_tree(path: str, attempts: int = 25, until: Optional[float] = None) -> bool:
    """Delete a profile directory; a killed browser can hold files open for a moment on Windows. Gives up after
    *attempts* tries, or when the next pause would pass the monotonic time *until*."""
    def retry(func, p, _exc):
        try:
            if not os.path.islink(p):  # chmod would follow a symlink out of the tree
                os.chmod(p, 0o700)
            func(p)
        except OSError:
            pass

    # onerror is deprecated from Python 3.12 (onexc), but 3.9-3.11 only know onerror.
    handler = {"onexc": retry} if sys.version_info >= (3, 12) else {"onerror": retry}
    for attempt in range(attempts):
        shutil.rmtree(path, **handler)
        if not os.path.exists(path):
            return True
        delay = 0.2 if attempt < 10 else 0.5
        if attempt == attempts - 1 or (until is not None and time.monotonic() + delay > until):
            break
        time.sleep(delay)
    log.warning("could not delete the browser profile %s; it is removed on a later render", path)
    return False


def _finish_profile(path: str, until: float) -> None:
    """Delete the profile within the render's time budget; if files are still locked, keep trying in the background
    (the caller does not wait for it)."""
    if _remove_tree(path, until=until) or not os.path.lexists(path):
        return
    threading.Thread(target=_remove_tree, args=(path,), name="fw-render-cleanup", daemon=True).start()


def _private_dir_problem(path: str) -> str:
    try:
        info = os.lstat(path)
    except OSError as exc:
        return f"cannot use the temporary directory for the browser ({type(exc).__name__})"
    if not stat.S_ISDIR(info.st_mode):
        return "the temporary directory for the browser is not a directory"
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        return "the temporary directory for the browser is not private to this user"
    return ""


def user_profile_root(base: str) -> str:
    """A private per-user directory below *base* for the browser profiles (``fresh-web-<uid>`` on POSIX,
    ``fresh-web-<user name>`` on Windows). On POSIX it is created 0700 and must be a real directory owned by the
    current user; anything else (a symlink, someone else's directory, e.g. pre-created by another user to block this
    one) is never used or followed: a fresh private ``mkdtemp`` directory (0700, random name) is used instead."""
    if os.name == "nt":
        who = re.sub(r"[^A-Za-z0-9_.-]", "_", os.environ.get("USERNAME") or "user")[:40] or "user"
    else:
        who = str(os.getuid())
    path = os.path.join(base, f"fresh-web-{who}")
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError:
        pass  # the check below decides
    if not _private_dir_problem(path):
        return path
    try:
        return tempfile.mkdtemp(prefix=f"fresh-web-{who}-", dir=base)
    except OSError as exc:
        raise RenderError(f"cannot create the temporary directory for the browser ({type(exc).__name__})") from None


def sweep_stale_profiles(root: str, now: Optional[float] = None) -> int:
    """Delete profile directories older than an hour in *root* (a per-user directory, see user_profile_root; they
    are left behind only if fresh-web itself was killed). Only real directories owned by the current user are
    touched (a symlink is never followed), each with a single attempt."""
    now = time.time() if now is None else now
    removed = 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    for name in names:
        if not name.startswith(_PROFILE_PREFIX):
            continue
        path = os.path.join(root, name)
        try:
            info = os.lstat(path)
            if not stat.S_ISDIR(info.st_mode):
                continue
            if os.name != "nt" and info.st_uid != os.getuid():
                continue
            if now - info.st_mtime > _STALE_AFTER and _remove_tree(path, attempts=1):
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
    blocked: Optional[int] = None  # of those, refused because the address is not public (None: same as refused)


# ---------------------------------------------------------------------------- navigation check
_SCAN_DOM = 400_000
_TAG = re.compile(r"<(base|meta|link)\b([^>]{0,2000})>", re.IGNORECASE)
_ATTR = re.compile(r"""([a-zA-Z-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
_REFRESH_URL = re.compile(r"""url\s*=\s*['"]?([^'";]+)""", re.IGNORECASE)
# Values too generic to tell one page from another (every site has a favicon and links "/").
_GENERIC_NAMES = {"favicon.ico", "favicon.png", "favicon.svg", "apple-touch-icon.png", "robots.txt", "manifest.json",
                  "site.webmanifest", "sitemap.xml"}


def _host_key(host: Optional[str]) -> str:
    h = (host or "").strip("[]").lower().rstrip(".")
    try:
        return host_to_ascii(h)
    except ValueError:
        return h


def _same_site(a: str, b: str) -> bool:
    """Approximately the same site, without a public-suffix list: equal (ignoring ``www.``) or one is a subdomain of
    the other (``app.example.com`` and ``example.com``). Too generous for hosts under a shared suffix such as
    ``github.io`` (``user.github.io`` and ``github.io``): SECURITY.md lists this."""
    a, b = re.sub(r"^www[.]", "", a), re.sub(r"^www[.]", "", b)
    return a == b or a.endswith("." + b) or b.endswith("." + a)


_ASSET = re.compile(r"""<(?:script|link)\b[^>]{0,600}?\b(?:src|href)\s*=\s*(?:"([^"]{1,300})"|'([^']{1,300})'|([^\s"'>]{1,300}))""",
                    re.IGNORECASE)


def shell_fingerprint(markup: str, limit: int = 40) -> List[str]:
    """The ``src`` / ``href`` values of the script and link tags in the fetched page: an app shell keeps its own
    tags in the DOM the browser dumps, a page the browser was sent to instead does not."""
    found: List[str] = []
    for m in _ASSET.finditer(markup[:_SCAN_DOM]):
        value = _html.unescape(m.group(1) or m.group(2) or m.group(3) or "").strip()
        if value and not value.lower().startswith(("data:", "javascript:")) and value not in found:
            found.append(value)
            if len(found) >= limit:
                break
    return found


def _generic(value: str) -> bool:
    path = value.split("#", 1)[0].split("?", 1)[0]
    name = path.rstrip("/").rsplit("/", 1)[-1].lower()
    return len(value) < 6 or len(path.strip("/")) < 3 or name in _GENERIC_NAMES


class _AssetCollector(HTMLParser):
    """The (already unescaped) src of every script and href of every link in a document."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.values: set = set()

    def handle_starttag(self, tag: str, attrs) -> None:
        wanted = "src" if tag == "script" else "href" if tag == "link" else ""
        for name, value in attrs:
            if name == wanted and value:
                self.values.add(value.strip())


def dom_assets(dom: str) -> set:
    parser = _AssetCollector()
    try:
        parser.feed(dom[:_SCAN_DOM])
        parser.close()
    except Exception:  # html.parser is lenient, but never let a hostile DOM break the render
        pass
    return parser.values


def _tag_targets(markup: str, url: str) -> List[Tuple[str, str]]:
    """(tag, absolute URL) of every ``<base href>``, ``<link rel=canonical>`` and meta refresh target in *markup*."""
    found: List[Tuple[str, str]] = []
    for m in _TAG.finditer(markup[:_SCAN_DOM]):
        tag = m.group(1).lower()
        attrs = {k.lower(): (a or b or c) for k, a, b, c in _ATTR.findall(m.group(2))}
        target = ""
        if tag == "base":
            target = attrs.get("href", "")
        elif tag == "link" and "canonical" in attrs.get("rel", "").lower().split():
            target = attrs.get("href", "")
        elif tag == "meta" and attrs.get("http-equiv", "").strip().lower() == "refresh":
            hit = _REFRESH_URL.search(attrs.get("content", ""))
            target = hit.group(1).strip() if hit else ""
        if not target:
            continue
        try:
            found.append((tag, urljoin(url, _html.unescape(target))))
        except ValueError:
            continue
    return found


def shell_targets(markup: str, url: str) -> List[str]:
    """Absolute base / canonical / meta-refresh targets of the fetched page itself: the same ones in the rendered DOM
    are the page's own doing, not a navigation."""
    return [target for _tag, target in _tag_targets(markup, url)]


def page_host_problem(url: str, outcomes: Sequence[Tuple[str, int, str, int, str]]) -> str:
    """Why the proxy's record shows that the page's own document request failed ("" when it does not say so).

    Chrome shows its own error page (or the proxy's error text) when it cannot load the URL, and that is not the page.
    https: only the tunnel is visible, so it counts when the proxy refused or failed every CONNECT to the page's host.
    Plain http: the document request (the page's path) is visible, so a refusal, failure or an HTTP status >= 400 for it
    counts too (the page was fetched fine by fresh-web itself, so an error now is a different answer, or a flaky host)."""
    parts = urlsplit(url)
    want = _host_key(parts.hostname)
    try:
        port = parts.port or (80 if parts.scheme == "http" else 443)
    except ValueError:
        return ""
    mine = [o for o in outcomes if _host_key(o[0]) == want and o[1] == port]
    if not mine:
        return ""
    if parts.scheme == "http":
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        docs = [o for o in mine if o[2] == path]
        if docs:
            _h, _p, _path, status, origin = docs[-1]
            if origin == "proxy":
                return f"the proxy could not load the page from its host ({status})"
            if status >= 400:
                return f"the page's host answered the browser with HTTP {status}"
            return ""
    if any(o[4] == "proxy" for o in mine) and not any(o[4] == "upstream" for o in mine):
        return "the proxy could not connect to the page's host"
    return ""


def navigation_problem(url: str, requests: Sequence[Tuple[str, int]], dom: str,
                       fingerprint: Sequence[str] = (), outcomes: Sequence[Tuple[str, int, str, int, str]] = (),
                       known_targets: Sequence[str] = ()) -> str:
    """Why the rendered DOM cannot be trusted to be the page that was fetched from *url* ("" when nothing says so).

    Chrome fetches the URL again itself and may be sent elsewhere by an HTTP redirect (it can even be cloaked:
    only the browser's User-Agent is redirected), a script (``location = ...``) or a meta refresh. Without
    breaking TLS this is what can be told: the proxy must have seen the browser at all (an empty request log means
    it did not use the proxy, e.g. an enterprise policy replaced the proxy setting, and page JavaScript may have
    reached the network directly); the DOM must not be the proxy's own error text; the page's own document request
    must not have been refused, failed or (plain http) answered with HTTP >= 400 (*outcomes*, see page_host_problem);
    the browser must have contacted the page's host at all (rarely false: the browser asks the page's host first,
    before any redirect, so this only catches a browser that never loaded the page); the DOM must not carry a
    ``<base>``, ``<link rel=canonical>`` or meta refresh that points at another site and was not already in the
    fetched shell (*known_targets*, see shell_targets); and, when the fetched page had external script or link tags
    (*fingerprint*, see shell_fingerprint), at least one of the specific ones must still be in the DOM. A navigation
    that avoids all of that (a hand-built page that copies the shell's tags) is not detectable here; SECURITY.md says
    so. (The order of the proxy's requests says nothing: a real browser first contacts its vendor's services, and a
    CDN request looks like a redirect.)"""
    from .guardproxy import PROXY_MARKER

    want = _host_key(urlsplit(url).hostname)
    if not requests:
        return ("the browser's traffic did not go through the guard proxy (a browser policy may override the "
                "proxy setting)")
    problem = page_host_problem(url, outcomes)
    if problem:
        return problem
    if PROXY_MARKER in dom:
        return "the browser showed the proxy's own error text instead of the page"
    if not any(_host_key(host) == want for host, _port in requests):
        return "the browser never contacted the page's host (it was sent to a different host)"
    specific = [f for f in fingerprint if not _generic(f)]
    if specific:
        present = dom_assets(dom)
        absolute = set()
        for value in present:
            try:
                absolute.add(urljoin(url, value))
            except ValueError:
                pass
        if not any(f in present or urljoin(url, f) in absolute for f in specific):
            return "the rendered page no longer contains the fetched page's own script or link tags (a different page)"
    known = set(known_targets)
    for tag, target in _tag_targets(dom, url):
        if target in known:
            continue  # the fetched shell already had it: not a navigation
        there = urlsplit(target)
        if there.scheme in ("http", "https") and not _same_site(_host_key(there.hostname), want):
            return f"the rendered page points to another site (<{tag}>)"
    return ""


class Renderer:
    """Renders pages with a local browser. *command* (tests) replaces the discovered binary; *guard_factory*
    makes the NetGuard the proxy enforces (default: public addresses only). *allow_private* only tells the renderer
    that the fetcher may have read a private page: such a page is NOT rendered, and the proxy stays public-only."""

    def __init__(self, allow_private: bool = False, max_bytes: int = 5_000_000, lang: str = "en-US",
                 browser_path: str = "", command: Optional[Sequence[str]] = None,
                 guard_factory: Optional[Callable[[], NetGuard]] = None, tmp_root: Optional[str] = None,
                 env: Optional[Mapping[str, str]] = None,
                 policy_check: Callable[[str], str] = proxy_policy_problem) -> None:
        self.allow_private = allow_private
        self._policy_check = policy_check
        self.max_bytes = max_bytes
        self.lang = lang
        self._command = list(command) if command else None
        self._browser_path = browser_path
        self._env = env
        self._guard_factory = guard_factory or (lambda: NetGuard(False))
        self.tmp_root = tmp_root or tempfile.gettempdir()
        self._discovered: Optional[Discovery] = None
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(_MAX_PARALLEL)
        self._user_root: Optional[str] = None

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
                    found = find_browser(env)
                    if found.path:
                        policy = self._policy_check(found.path)
                        if policy:
                            found = Discovery(None, f"{policy}; it would override fresh-web's proxy, so no page is "
                                                    "rendered")
                    self._discovered = found
            return self._discovered

    def problem(self) -> str:
        """Why rendering is unavailable ("" when it is available)."""
        return self.discovery().problem

    def available(self) -> bool:
        return self.discovery().path is not None

    def name(self) -> str:
        path = self.discovery().path
        if self._command:
            return "browser"
        return browser_name(path) if path else "browser"

    def _prepare(self) -> str:
        """The private per-user profile directory (created once) and a single sweep of stale profiles in it. Runs
        before a render slot is taken, so a slow sweep never holds one."""
        with self._lock:
            if self._user_root is None:
                root = user_profile_root(self.tmp_root)
                sweep_stale_profiles(root)
                self._user_root = root
            return self._user_root

    def _require_public(self, url: str) -> None:
        """With FRESH_WEB_ALLOW_PRIVATE=1 the fetcher may have read a page on a private address; the browser's proxy
        never talks to one, so such a page is not rendered."""
        parts = urlsplit(url)
        host = parts.hostname or ""
        try:
            port = parts.port or (80 if parts.scheme == "http" else 443)
            self._guard_factory().resolve(host, port)
        except BlockedAddressError:
            raise RenderError("the page is on a private address, and the browser is only allowed to reach public "
                              "ones", transient=False) from None
        except (OSError, ValueError):
            raise RenderError("the page's host could not be checked for rendering") from None

    def render(self, url: str, timeout: float, fingerprint: Sequence[str] = (),
               known_targets: Sequence[str] = ()) -> Rendered:
        """Load *url* in a headless browser behind the guard proxy and return the serialized DOM. *timeout* is the
        whole budget, in seconds: waiting for a slot, starting, running, killing and cleaning up all fit in it.
        *fingerprint*: script/link values of the fetched page, *known_targets*: its own base / canonical / refresh
        targets, see :func:`navigation_problem`."""
        found = self.discovery()
        if not found.path:
            raise RenderError(found.problem or "no browser found", transient=False)
        command = self._command or [found.path]
        deadline = time.monotonic() + timeout
        root = self._prepare()
        if self.allow_private:
            self._require_public(url)
        if not self._slots.acquire(timeout=max(0.0, deadline - time.monotonic() - 2.0)):
            raise RenderError("other pages are being rendered; timed out waiting")
        try:
            return self._render(command, url, deadline, root, fingerprint, known_targets)
        finally:
            self._slots.release()

    def _render(self, command: List[str], url: str, deadline: float, root: str,
                fingerprint: Sequence[str] = (), known_targets: Sequence[str] = ()) -> Rendered:
        wall = deadline - time.monotonic()
        if wall < 1.0:
            raise RenderError("no time left to render")
        reserve = min(1.5, wall * 0.2)  # kept back for killing the tree and cleaning up
        run_until = deadline - reserve
        run_wall = wall - reserve
        try:
            profile = tempfile.mkdtemp(prefix=_PROFILE_PREFIX, dir=root)
        except OSError as exc:
            raise RenderError(f"cannot create the browser profile directory ({type(exc).__name__})") from None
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
            budget_ms = int(max(500, min(_VIRTUAL_TIME_MS, (run_wall - 1.0) * 1000 / 2)))
            # Virtual time stands still while a request is pending, so a hanging resource would hold the dump
            # back: --timeout makes the browser stop loading and dump what it has well before the hard kill.
            stop_ms = int(max(500, min(run_wall - 3.0, run_wall * 0.75) * 1000))
            args = command + browser_args(proxy.url, profile, budget_ms, self.lang, stop_ms) + [url]
            tree = _start_browser(args, profile)
            proc = tree.proc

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
                    if time.monotonic() >= run_until:
                        timed_out = True
                        break
            # also after a normal exit: nothing the browser started may outlive the render
            tree.kill(min(deadline, time.monotonic() + reserve * 0.5))
            reader.join(timeout=max(0.05, min(1.0, deadline - time.monotonic() - reserve * 0.3)))
            data = bytes(out)
            if timed_out and not (overflow.is_set() or data.rstrip().lower().endswith(b"</html>")):
                # (a complete dump from a browser that was merely slow to exit is still used)
                raise RenderError(f"the browser did not finish within {wall:.0f}s")
            if not data.strip():
                raise RenderError(f"the browser produced no page (exit code {proc.returncode})")
            dom = data.decode("utf-8", errors="replace")
            problem = navigation_problem(url, list(proxy.requests), dom, fingerprint, list(proxy.outcomes),
                                         known_targets)
            if problem:
                # What is wrong with the page's host may pass; the rest (no proxy, another site) will repeat.
                raise RenderError(problem + "; its text is not used",
                                  transient=problem.startswith(("the proxy could not", "the page's host answered",
                                                                "the browser showed the proxy's")))
            return Rendered(dom, self.name(), len(proxy.refused), overflow.is_set(),
                            [target for target, _ in proxy.refused], proxy.blocked)
        except OSError as exc:
            raise RenderError(f"could not start the browser ({type(exc).__name__})") from None
        finally:
            try:
                if tree is not None:
                    if tree.proc.poll() is None:
                        tree.kill(min(deadline, time.monotonic() + max(0.3, reserve * 0.5)))
                    tree.close()
                    if tree.proc.stdout is not None and (reader is None or not reader.is_alive()):
                        tree.proc.stdout.close()  # (never under a reader still blocked in read: close would wait)
                log.debug("render of %s: %d connection(s) through the proxy to %s", url[:200], len(proxy.allowed),
                          ", ".join(sorted(set(proxy.allowed))[:30]))
                if proxy.refused:
                    log.info("render of %s: proxy refused %d request(s): %s", url[:200], len(proxy.refused),
                             "; ".join(f"{t} ({r})" for t, r in proxy.refused[:5]))
            finally:
                # Stopping the proxy waits for its loop and threads; it must not eat the budget: whatever is not
                # done in the time that is left finishes in the background.
                stopper = threading.Thread(target=proxy.stop, name="fw-render-stop", daemon=True)
                stopper.start()
                stopper.join(timeout=max(0.05, min(1.0, deadline - time.monotonic() - 0.3)))
                _finish_profile(profile, deadline)
