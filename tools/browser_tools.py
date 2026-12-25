"""Fast zero-RAM HTTP web search/fetch + lazy-loaded Playwright browser automation."""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx

from config import Settings
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>|<[^>]+>", re.IGNORECASE | re.DOTALL)
_DDG_RESULT_RE = re.compile(
    r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?'
    r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


def _clean_html_text(raw_html: str, limit: int = 6500) -> str:
    text = _TAG_RE.sub(" ", raw_html)
    text = html.unescape(text)
    return " ".join(text.split())[:limit]


async def web_search(query: str, max_results: int = 6) -> dict[str, Any]:
    """Perform a fast web search via DuckDuckGo HTML without launching Chromium (0 browser RAM)."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=headers) as client:
        resp = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
        resp.raise_for_status()
        body = resp.text

    results: list[dict[str, str]] = []
    for href, title_raw, snippet_raw in _DDG_RESULT_RE.findall(body):
        if "uddg=" in href:
            href = unquote(href.split("uddg=", 1)[1].split("&", 1)[0])
        results.append(
            {
                "title": _clean_html_text(title_raw, 180),
                "url": href,
                "snippet": _clean_html_text(snippet_raw, 350),
            }
        )
        if len(results) >= max_results:
            break

    return {"ok": True, "query": query, "results": results}


async def fetch_webpage_fast(url: str, max_chars: int = 7000) -> dict[str, Any]:
    """Fetch and clean webpage text in ~0.3s via httpx without opening a browser."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        raw = resp.text

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.IGNORECASE | re.DOTALL)
    title = _clean_html_text(title_m.group(1), 200) if title_m else ""
    return {
        "ok": True,
        "url": str(resp.url),
        "title": title,
        "text": _clean_html_text(raw, max_chars),
    }


class BrowserManager:
    """Manages a single lazy-initialized Playwright Chromium session with idle auto-close."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pw: Any = None
        self._browser: Any = None
        self._page: Any = None
        self._last_used_ts: float = 0.0
        self._watchdog_task: asyncio.Task[None] | None = None

    def _touch(self) -> None:
        self._last_used_ts = time.monotonic()
        if self._watchdog_task is None or self._watchdog_task.done():
            try:
                self._watchdog_task = asyncio.create_task(self._idle_watchdog())
            except RuntimeError:
                pass

    async def _idle_watchdog(self) -> None:
        timeout = max(30, self.settings.browser_idle_timeout_seconds)
        while self._browser is not None:
            await asyncio.sleep(30)
            if self._browser is not None and (time.monotonic() - self._last_used_ts) >= timeout:
                logger.info("Playwright idle for %ds; closing browser to save 8GB RAM.", timeout)
                await self.close()
                break

    async def _ensure_page(self) -> Any:
        self._touch()
        if self._page is not None and not self._page.is_closed():
            return self._page

        from playwright.async_api import async_playwright

        if self._pw is None:
            self._pw = await async_playwright().start()
        if self._browser is None:
            self._browser = await self._pw.chromium.launch(
                headless=self.settings.headless_browser,
                args=[
                    "--disable-dev-shm-usage",
                    "--no-sandbox",
                    "--disable-gpu",
                    "--disable-extensions",
                ],
            )
        context = await self._browser.new_context(viewport={"width": 1280, "height": 800})
        self._page = await context.new_page()
        self._page.set_default_timeout(15000)
        # Skip heavy media/fonts to speed up page loads and reduce RAM
        await self._page.route(
            "**/*",
            lambda route: route.abort() if route.request.resource_type in {"media", "font"} else route.continue_(),
        )
        return self._page

    async def navigate(self, url: str, wait_until: str = "domcontentloaded") -> dict[str, Any]:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        page = await self._ensure_page()
        await page.goto(url, wait_until=wait_until)
        title = await page.title()
        text = await page.inner_text("body")
        clean = " ".join(text.split())[:6000]
        return {"ok": True, "url": page.url, "title": title, "text_preview": clean}

    async def click(self, selector: str) -> dict[str, Any]:
        page = await self._ensure_page()
        await page.click(selector)
        await page.wait_for_timeout(150)
        return {"ok": True, "clicked": selector, "current_url": page.url}

    async def fill(self, selector: str, text: str, press_enter: bool = False) -> dict[str, Any]:
        page = await self._ensure_page()
        await page.fill(selector, text)
        if press_enter:
            await page.press(selector, "Enter")
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=4000)
            except Exception:
                await page.wait_for_timeout(200)
        return {"ok": True, "filled": selector, "current_url": page.url}

    async def extract(self, selector: str = "body", max_chars: int = 8000) -> dict[str, Any]:
        page = await self._ensure_page()
        text = await page.inner_text(selector)
        links = await page.eval_on_selector_all(
            "a[href]",
            "els => els.slice(0, 25).map(e => ({text: (e.innerText || '').trim(), href: e.href}))",
        )
        return {
            "ok": True,
            "url": page.url,
            "text": " ".join(text.split())[:max_chars],
            "links": [l for l in links if l.get("text")],
        }

    async def screenshot(self, full_page: bool = False) -> dict[str, Any]:
        page = await self._ensure_page()
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path: Path = self.settings.screenshots_dir / f"browser_{ts}.png"
        await page.screenshot(path=str(out_path), full_page=full_page)
        return {"ok": True, "image_path": str(out_path), "url": page.url}

    async def close(self) -> dict[str, Any]:
        if self._watchdog_task and not self._watchdog_task.done():
            current = asyncio.current_task()
            if self._watchdog_task is not current:
                self._watchdog_task.cancel()
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
            self._page = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None
        return {"ok": True, "message": "Tarayıcı kapatıldı ve RAM serbest bırakıldı."}


def register_browser_tools(registry: ToolRegistry, browser_manager: BrowserManager) -> None:
    """Register ultra-fast HTTP search/fetch and Playwright browser automation tools."""

    registry.register(
        name="web_search",
        description="Tarayıcı açmadan internette hızlı web araması yapar (0 tarayıcı RAM'i, ~0.4sn). Haber, fiyat, bilgi aramalarında ilk tercih.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Arama sorgusu"},
                "max_results": {"type": "integer", "default": 6},
            },
            "required": ["query"],
        },
        handler=web_search,
    )

    registry.register(
        name="fetch_webpage_fast",
        description="Tarayıcı açmadan bir web sayfasının metnini hızlıca çeker (~0.3sn). Salt okuma işleri için browser_navigate yerine kullan.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "max_chars": {"type": "integer", "default": 7000},
            },
            "required": ["url"],
        },
        handler=fetch_webpage_fast,
    )

    registry.register(
        name="browser_navigate",
        description="Etkileşimli Playwright tarayıcısında URL'ye gider (tıklama/form/ekran görüntüsü gerekiyorsa kullan).",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Gidilecek web adresi"},
                "wait_until": {
                    "type": "string",
                    "enum": ["domcontentloaded", "load", "networkidle"],
                    "default": "domcontentloaded",
                },
            },
            "required": ["url"],
        },
        handler=browser_manager.navigate,
    )

    registry.register(
        name="browser_click",
        description="Açık web sayfasında CSS veya Playwright seçicisiyle bir öğeye tıklar.",
        parameters={
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "Öğe seçicisi"},
            },
            "required": ["selector"],
        },
        handler=browser_manager.click,
    )

    registry.register(
        name="browser_fill",
        description="Açık web sayfasındaki bir form alanına metin yazar.",
        parameters={
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "Input seçicisi"},
                "text": {"type": "string", "description": "Yazılacak metin"},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["selector", "text"],
        },
        handler=browser_manager.fill,
    )

    registry.register(
        name="browser_extract",
        description="Açık web sayfasından metin ve bağlantıları (linkleri) çeker.",
        parameters={
            "type": "object",
            "properties": {
                "selector": {"type": "string", "default": "body"},
                "max_chars": {"type": "integer", "default": 8000},
            },
        },
        handler=browser_manager.extract,
    )

    registry.register(
        name="browser_screenshot",
        description="Açık web sayfasının ekran görüntüsünü alır.",
        parameters={
            "type": "object",
            "properties": {
                "full_page": {"type": "boolean", "default": False},
            },
        },
        handler=browser_manager.screenshot,
    )

    registry.register(
        name="browser_close",
        description="Playwright tarayıcısını kapatarak RAM'i serbest bırakır.",
        parameters={"type": "object", "properties": {}},
        handler=browser_manager.close,
    )
