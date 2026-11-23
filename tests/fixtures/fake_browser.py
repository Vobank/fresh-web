"""A stand-in for Chrome in the render tests: started as ``python fake_browser.py <chrome switches> <url>``.

The behaviour is chosen by the ``mode`` query parameter of the URL (the last argument):
  dump      print a rendered page that embeds the switches it was given (JSON in a comment)
  proxy     use --proxy-server like Chrome would (a CONNECT and an absolute-form GET) and report the statuses
  hang      start a child process, write both pids to ``pidfile``, then sleep (the timeout / tree-kill test)
  slowexit  print a complete page, then sleep instead of exiting
  big       print far more than any output cap
  fail      exit with code 3 and print nothing
  empty     print an empty page (what Chrome dumps when it is stopped before anything loaded)
  stop      like Chrome's --timeout: wait that many milliseconds, then print an empty page
  mem       start a child that allocates ``alloc`` MB (the memory-cap test), then print a page
Parameters for any mode: ``lead=<host:port>`` makes the browser CONNECT there first (a navigation to another host),
``inject=<html>`` adds markup to the dump, ``pidfile=<path>`` records the pid of a browser that was started,
``upgrade=1`` loads an http URL over https instead (CONNECT host:443, like Chrome's HTTPS-Upgrades),
``noproxy=1`` makes it ignore --proxy-server (a browser policy that overrides it), ``nowait=1`` sends the page request and
does not wait for an answer (a host that never replies), ``show=1`` adds the body of the
page's own document response to the dump (what Chrome does with an error page).
Like Chrome, it first loads the page itself through the proxy (every mode but hang and fail): a CONNECT to the page's
host for https, an absolute-form GET of the URL for http.
"""

import json
import os
import socket
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit

url = sys.argv[-1]
query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
mode = query.get("mode", "dump")
switches = sys.argv[1:-1]
out = sys.stdout.buffer
if "pidfile" in query and mode != "hang":
    with open(query["pidfile"], "w") as fh:
        fh.write(str(os.getpid()))


def page(body: str) -> bytes:
    return ("<html><head><title>Fake rendered</title></head><body>" + body + "</body></html>\n").encode("utf-8")


def fetch(proxy: str, request: bytes):
    host, _, port = proxy.rpartition("//")[2].partition(":")
    with socket.create_connection((host, int(port)), timeout=5) as s:
        s.sendall(request)
        if query.get("nowait"):
            time.sleep(0.5)
            return "", ""
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        if request.startswith(b"GET "):  # a response with a body: read it to the end
            s.settimeout(2)
            try:
                while True:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    body += chunk
            except OSError:
                pass
    return head.split(b"\r\n", 1)[0].decode("latin-1"), body.decode("utf-8", "replace")


def ask(proxy: str, request: bytes) -> str:
    return fetch(proxy, request)[0]


proxy = next((s.split("=", 1)[1] for s in switches if s.startswith("--proxy-server=")), "")
if query.get("noproxy"):
    proxy = ""
shown = ""
if proxy and mode not in ("hang", "fail"):
    parts = urlsplit(url)
    try:
        if query.get("lead"):
            ask(proxy, f"CONNECT {query['lead']} HTTP/1.1\r\nHost: {query['lead']}\r\n\r\n".encode())
        elif parts.scheme == "http" and not query.get("upgrade"):
            status, body = fetch(proxy, f"GET {url} HTTP/1.1\r\nHost: {parts.netloc}\r\n\r\n".encode())
            shown = body if query.get("show") else ""
        else:
            first = ((parts.hostname or "") + ":443") if parts.scheme == "http" else (
                parts.netloc + ("" if ":" in parts.netloc else ":443"))
            status, body = fetch(proxy, f"CONNECT {first} HTTP/1.1\r\nHost: {first}\r\n\r\n".encode())
            shown = body if query.get("show") else ""
    except OSError:
        pass
if mode == "dump":
    text = "This text exists only after JavaScript ran in the fake browser. " * 8
    out.write(page(f"<article><h1>Rendered app</h1><p>{text}</p></article>{query.get('inject', '')}<pre>{shown}</pre>"
                   f"<!--ARGS:{json.dumps(switches)}-->"))
elif mode == "proxy":
    target = query.get("target", "127.0.0.1:9")
    connect = ask(proxy, f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    get = ask(proxy, f"GET http://{target}/secret HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    out.write(page(f"<article><p>CONNECT status: {connect}</p><p>GET status: {get}</p>"
                   "<p>" + "The fake browser asked its proxy for a private address. " * 6 + "</p></article>"))
elif mode == "empty":
    out.write(b"<html><head></head><body></body></html>"+chr(10).encode())
elif mode == "stop":
    wait = next((int(x.split("=", 1)[1]) for x in switches if x.startswith("--timeout=")), 0)
    time.sleep(wait / 1000.0)
    out.write(b"<html><head></head><body></body></html>"+chr(10).encode())
elif mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with open(query["pidfile"], "w") as fh:
        fh.write(f"{os.getpid()} {child.pid}")
    time.sleep(120)
elif mode == "slowexit":
    out.write(page("<article><p>" + "A complete dump from a browser that is slow to exit. " * 8 + "</p></article>"))
    out.flush()
    time.sleep(120)
elif mode == "big":
    chunk = b"<p>" + b"x" * 65530 + b"</p>"
    out.write(b"<html><body>")
    for _ in range(200):
        try:
            out.write(chunk)
            out.flush()
        except OSError:
            break
    time.sleep(120)
elif mode == "fail":
    sys.exit(3)
elif mode == "mem":
    size = int(query.get("alloc", "512")) << 20
    subprocess.run([sys.executable, "-c", f"bytearray({size})"], stderr=subprocess.DEVNULL)
    text = "Rendered while a child process tried to use too much memory. " * 8
    out.write(page(f"<article><p>{text}</p></article>"))
out.flush()
