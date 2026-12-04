"""Command line: ``python -m fresh_web`` starts the MCP server; subcommands help debugging.

    python -m fresh_web                      # stdio MCP server (what MCP clients launch)
    python -m fresh_web search "query" --kind news --freshness day
    python -m fresh_web read https://example.com --max-chars 4000
    python -m fresh_web research "question" --freshness week
    python -m fresh_web packages path/to/project  # dependency vulnerabilities and versions
    python -m fresh_web doctor               # check Python, cache dir and each backend
    python -m fresh_web clear-cache
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import os
import sys
import time
from typing import List, Optional

from . import __version__
from .config import Config


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, level.upper(), logging.WARNING),
        format="fresh-web %(levelname)s %(name)s: %(message)s",
    )


def _print(text: str) -> None:
    data = (text + "\n").encode("utf-8", errors="replace")
    sys.stdout.buffer.write(data)
    sys.stdout.flush()


def _print_profile(config: Config) -> None:
    """The family profile's part of the configuration: which variables it set (and from which line), what it ignored,
    and every setting that weakens safety with where it came from (WEAKENED)."""
    sources = dict(config.profile_sources)
    if sources:
        _print(f"profile: {config.profile_path} sets " + ", ".join(f"{k} ({v})" for k, v in sources.items()))
    else:
        _print(f"profile: nothing set from {config.profile_path or 'vobank.conf'} (optional; environment variables win)")
    for note in config.profile_notes:
        _print(f"profile note: {note}")
    weakened = [(name, on) for name, on in (
        ("FRESH_WEB_ALLOW_PRIVATE", config.allow_private), ("FRESH_WEB_ROBOTS", not config.respect_robots),
        ("FRESH_WEB_FLAG_INJECTION", not config.flag_injection), ("FRESH_WEB_BROWSER", bool(config.browser)),
        ("FRESH_WEB_SEARXNG_URL", bool(config.searxng_url))) if on]
    for name, _ in weakened:
        _print(f"WEAKENED: {name} (from {sources.get(name, 'the environment')})")


def _doctor(config: Config) -> int:
    from .runtime import Runtime

    # The checks bypass the cache: a search cached while a backend worked would hide that it is down now
    # (and an old failure that it is back).
    rt = Runtime(dataclasses.replace(config, cache_enabled=False))
    _print(f"fresh-web {__version__} on Python {sys.version.split()[0]} ({sys.platform})")
    _print(f"cache: {'on' if config.cache_enabled and rt.cache_dir else 'off'} {rt.cache_dir} "
           "(bypassed by these checks)")
    if rt.cache_note:
        _print(f"cache note: {rt.cache_note}")
    _print(f"robots.txt: {'respected' if config.respect_robots else 'ignored'} · private addresses: "
           f"{'ALLOWED' if config.allow_private else 'blocked'}")
    _print_profile(config)
    keyed = [n for n, v in (("brave", config.brave_api_key), ("tavily", config.tavily_api_key), ("searxng", config.searxng_url)) if v]
    _print(f"optional backends configured: {', '.join(keyed) or 'none'}")
    if config.region_auto:
        _print(f"region: auto (the query's language when clear; default {config.region})")
    else:
        _print(f"region: {config.region} (fixed" + (", no region" if config.region == "wt-wt" else "") + ")")
    if config.region_note:
        _print(f"region note: {config.region_note}")
    if rt.renderer is None:
        _print("JavaScript rendering: off (FRESH_WEB_RENDER=off)")
    else:
        found = rt.renderer.discovery()
        _print(f"JavaScript rendering: auto, browser {found.path}" if found.path else
               f"JavaScript rendering: auto, but unavailable ({found.problem}); JS-only pages are read without it")
    # Backend health is shared between processes through the cache directory, so doctor reads it from there
    # even though its own searches bypass the cache; a backend that is cooling down is reported, not asked.
    from .cache import DiskCache
    from .search.health import BackendHealth, describe

    rt.search.health = BackendHealth(DiskCache(rt.cache_dir, config.cache_enabled, config.cache_max_mb))
    query = "python programming language"
    problems: List[str] = []
    seen: dict = {}
    for kind in ("web", "news", "tech"):
        freshness = "any" if kind != "news" else "week"
        started = time.monotonic()
        try:
            outcome = rt.search.search(query, kind=kind, freshness=freshness, max_results=3)
        except Exception as exc:  # pragma: no cover - diagnostic output
            _print(f"  {kind:5} ERROR {exc}")
            problems.append(f"{kind}: {exc}")
            continue
        ok = ", ".join(f"{k}={v}" for k, v in outcome.succeeded.items()) or "-"
        bad = "; ".join(f"{k}: {v}" for k, v in outcome.failed.items())
        _print(f"  {kind:5} {time.monotonic() - started:5.1f}s ok[{ok}]" + (f" failed[{bad}]" if bad else ""))
        # A kind whose primary backends all failed is broken even when a fallback answered: with DuckDuckGo
        # down, "web" searches return only Wikipedia articles.
        for name in outcome.succeeded:
            seen[name] = "ok"
        for name, why in outcome.failed.items():
            if name not in outcome.succeeded:
                seen[name] = f"failing: {why}" if not why.startswith("cooling down") else describe(rt.search.health.state(name))
        primary = [b.name for b in rt.search.backends_for(kind, freshness, query)[0]]
        if not any(name in outcome.succeeded for name in primary):
            if outcome.succeeded:
                problems.append(f"{kind}: no primary backend answered ({', '.join(primary) or 'none enabled'}); "
                                f"only the fallback {', '.join(outcome.succeeded)} did, so results are limited")
            else:
                problems.append(f"{kind}: no backend answered")
    _print("backends:")
    for name in sorted(seen):
        state = describe(rt.search.health.state(name)) if seen[name] == "ok" else seen[name]
        _print(f"  {name:12} {state}")
    if problems:
        _print("PROBLEMS (exit code 1):")
        for p in problems:
            _print(f"  {p}")
        return 1
    _print("all search kinds have a working primary backend")
    return 0


def _domain_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--include-domain", action="append", default=[], metavar="HOST",
                   help="only results from this site and its subdomains (repeatable)")
    p.add_argument("--exclude-domain", action="append", default=[], metavar="HOST",
                   help="drop results from this site and its subdomains (repeatable)")


def _domain_values(args: argparse.Namespace) -> dict:
    out = {}
    if args.include_domain:
        out["include_domains"] = args.include_domain
    if args.exclude_domain:
        out["exclude_domains"] = args.exclude_domain
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="fresh-web", description="Keyless web search/read/research MCP server.")
    parser.add_argument("--version", action="version", version=f"fresh-web {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the stdio MCP server (default)")
    p = sub.add_parser("search", help="run web_search and print the tool output")
    p.add_argument("query")
    p.add_argument("--kind", default="web", choices=["web", "news", "tech"])
    p.add_argument("--freshness", default="any", choices=["any", "day", "week", "month", "year"])
    p.add_argument("--max-results", type=int, default=8)
    _domain_args(p)
    p = sub.add_parser("read", help="run web_read and print the tool output")
    p.add_argument("url")
    p.add_argument("--max-chars", type=int, default=12000)
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--links", default="dedupe", choices=["dedupe", "inline", "none"])
    p = sub.add_parser("research", help="run web_research and print the tool output")
    p.add_argument("question")
    p.add_argument("--freshness", default="any", choices=["any", "day", "week", "month", "year"])
    p.add_argument("--max-sources", type=int, default=5)
    p.add_argument("--kind", default="auto", choices=["auto", "web", "news", "tech"])
    p.add_argument("--max-chars", type=int, default=9000)
    _domain_args(p)
    p = sub.add_parser("packages", help="run package_intel on a project directory or dependency file")
    p.add_argument("path")
    p.add_argument("--no-registry", action="store_true", help="OSV.dev only")
    p.add_argument("--max-lookups", type=int, default=100)
    p.add_argument("--max-chars", type=int, default=12000)
    sub.add_parser("doctor", help="check configuration and backend reachability")
    sub.add_parser("clear-cache", help="delete the on-disk cache")
    args = parser.parse_args(argv)

    config = Config.from_env()
    _setup_logging(config.log_level)
    command = args.command or "serve"
    if command == "serve":
        if sys.stdin.isatty():
            sys.stderr.write("fresh-web: MCP server on stdio. It is meant to be launched by an MCP client; Ctrl+C to quit.\n")
        from .server import run_stdio

        run_stdio()
        return 0
    if command == "doctor":
        return _doctor(config)
    if command == "clear-cache":
        from .cache import DiskCache, choose_cache_dir
        from .config import default_cache_dir

        target, note = choose_cache_dir(config.cache_dir, default_cache_dir(os.environ))
        if note:
            _print(f"cache note: {note}")
        removed = DiskCache(target, True).clear() if target else 0
        _print(f"removed {removed} cache file(s) from {target}")
        return 0

    from .runtime import Runtime
    from .tools import call_tool

    rt = Runtime(config)
    if command == "search":
        tool_args = {"query": args.query, "kind": args.kind, "freshness": args.freshness, "max_results": args.max_results}
        tool_args.update(_domain_values(args))
        text, err = call_tool(rt, "web_search", tool_args)
    elif command == "read":
        tool_args = {"url": args.url, "max_chars": args.max_chars, "start": args.start, "links": args.links}
        text, err = call_tool(rt, "web_read", tool_args)
    elif command == "packages":
        import os

        tool_args = {"path": os.path.abspath(args.path), "registry": not args.no_registry,
                     "max_lookups": args.max_lookups, "max_chars": args.max_chars}
        text, err = call_tool(rt, "package_intel", tool_args)
    else:
        tool_args = {"question": args.question, "freshness": args.freshness, "max_sources": args.max_sources,
                     "kind": args.kind, "max_chars": args.max_chars}
        tool_args.update(_domain_values(args))
        text, err = call_tool(rt, "web_research", tool_args)
    _print(text)
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main())
