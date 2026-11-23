"""Wires configuration, cache, safety and network components together (one per process)."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Optional

from .cache import DiskCache, choose_cache_dir
from .config import Config, default_cache_dir
from .fetcher import Fetcher
from .netguard import NetGuard
from .ratelimit import HostRateLimiter
from .reader import Reader
from .render import Renderer
from .robots import RobotsPolicy
from .search import SearchEngine


class Runtime:
    def __init__(self, config: Optional[Config] = None) -> None:
        self.config = config or Config.from_env()
        c = self.config
        cache_dir, self.cache_note = choose_cache_dir(c.cache_dir, default_cache_dir(os.environ))
        self.cache_dir = cache_dir
        self.cache = DiskCache(cache_dir, c.cache_enabled, c.cache_max_mb)
        self.limiter = HostRateLimiter(c.host_interval)
        # package_intel's API hosts (OSV.dev, registries) are paced on their own: at most 10 requests per second each.
        self.pkg_limiter = HostRateLimiter(min(c.host_interval, 0.1))
        self.robots = RobotsPolicy(self.cache, c.respect_robots)
        self.fetcher = Fetcher(c, self.limiter, NetGuard(c.allow_private), robots_check=self.robots.check)
        self.robots.fetcher = self.fetcher
        private_fetcher = None
        if c.searxng_url:
            # The operator explicitly configured this instance (often on localhost or a LAN):
            # allow private addresses for it, but never follow redirects away from it.
            private_fetcher = Fetcher(replace(c, max_redirects=0), self.limiter, NetGuard(True))
        self.search = SearchEngine(c, self.fetcher, self.cache, private_fetcher)
        # JavaScript fallback: nothing is looked up or started until a page looks like an app shell.
        self.renderer = Renderer.from_config(c) if c.render == "auto" else None
        self.reader = Reader(c, self.fetcher, self.cache, self.renderer)
