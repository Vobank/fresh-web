"""A stand-in for Chrome in the render tests: started as ``python fake_browser.py <chrome switches> <url>``.

The behaviour is chosen by the ``mode`` query parameter of the URL (the last argument):
  dump      print a rendered page that embeds the switches it was given (JSON in a comment)
  proxy     use --proxy-server like Chrome would (a CONNECT and an absolute-form GET) and report the statuses
  hang      start a child process, write both pids to ``pidfile``, then sleep (the timeout / tree-kill test)
  slowexit  print a complete page, then sleep instead of exiting
  big       print far more than any output cap
  fail      exit with code 3 and print nothing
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


def page(body: str) -> bytes:
    return ("<html><head><title>Fake rendered</title></head><body>" + body + "</body></html>\n").encode("utf-8")


def ask(proxy: str, request: bytes) -> str:
    host, _, port = proxy.rpartition("//")[2].partition(":")
    with socket.create_connection((host, int(port)), timeout=5) as s:
        s.sendall(request)
        data = b""
        while b"\r\n" not in data:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
    return data.split(b"\r\n", 1)[0].decode("latin-1")


if mode == "dump":
    text = "This text exists only after JavaScript ran in the fake browser. " * 8
    out.write(page(f"<article><h1>Rendered app</h1><p>{text}</p></article><!--ARGS:{json.dumps(switches)}-->"))
elif mode == "proxy":
    proxy = next(s.split("=", 1)[1] for s in switches if s.startswith("--proxy-server="))
    target = query.get("target", "127.0.0.1:9")
    connect = ask(proxy, f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    get = ask(proxy, f"GET http://{target}/secret HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    out.write(page(f"<article><p>CONNECT status: {connect}</p><p>GET status: {get}</p>"
                   "<p>" + "The fake browser asked its proxy for a private address. " * 6 + "</p></article>"))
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
out.flush()
