"""Chrome DevTools Protocol (CDP) tools for connecting directly to an already-open Chrome session."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from tools.registry import ToolRegistry


def _cdp_base_url(port: int = 9222, host: str = "127.0.0.1") -> str:
    scheme = "http"
    return f"{scheme}://{host}:{int(port)}"


def _fetch_cdp_tabs(port: int = 9222, timeout: float = 1.5) -> list[dict[str, Any]]:
    url = f"{_cdp_base_url(port=port)}/json/list"
    req = urllib.request.Request(url, headers={"User-Agent": "KAIRO-CDP"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return [t for t in data if isinstance(t, dict) and t.get("type") == "page"]


def cdp_list_tabs(port: int = 9222) -> dict[str, Any]:
    """List open page tabs from an already-running Chrome instance with --remote-debugging-port."""
    try:
        tabs = _fetch_cdp_tabs(port=port)
        compact = [
            {
                "index": idx,
                "title": str(t.get("title", "")),
                "url": str(t.get("url", "")),
                "id": str(t.get("id", "")),
            }
            for idx, t in enumerate(tabs)
        ]
        return {"ok": True, "port": int(port), "count": len(compact), "tabs": compact}
    except Exception as exc:
        return {
            "ok": False,
            "error": (
                f"Chrome CDP port {port} erişilemiyor ({exc}). "
                "Chrome'u '--remote-debugging-port=9222' parametresiyle başlattığından emin ol."
            ),
        }


async def _with_cdp_page(tab_index: int = 0, port: int = 9222, url_contains: str = ""):
    from playwright.async_api import async_playwright

    pw = await async_playwright().start()
    try:
        browser = await pw.chromium.connect_over_cdp(_cdp_base_url(port=port))
        pages = []
        for ctx in browser.contexts:
            pages.extend(ctx.pages)
        if not pages:
            await pw.stop()
            return None, None, {"ok": False, "error": "Açık Chrome sekmesi bulunamadı."}

        target = None
        if url_contains.strip():
            q = url_contains.strip().lower()
            for p in pages:
                if q in (p.url or "").lower():
                    target = p
                    break
        if target is None:
            idx = max(0, min(int(tab_index), len(pages) - 1))
            target = pages[idx]
        return pw, target, None
    except Exception as exc:
        await pw.stop()
        return None, None, {
            "ok": False,
            "error": f"Chrome CDP bağlantısı kurulamadı (port {port}): {exc}",
        }


async def cdp_read_page(
    tab_index: int = 0,
    url_contains: str = "",
    max_chars: int = 4000,
    port: int = 9222,
) -> dict[str, Any]:
    """Read live DOM title, URL, visible text, and clickable button/link labels from an open Chrome tab."""
    pw, page, err = await _with_cdp_page(tab_index=tab_index, port=port, url_contains=url_contains)
    if err or page is None or pw is None:
        return err or {"ok": False, "error": "Sekme alınamadı."}
    try:
        title = await page.title()
        url = page.url
        info = await page.evaluate(
            """() => {
                const text = (document.body && document.body.innerText) ? document.body.innerText : '';
                const els = Array.from(document.querySelectorAll('a, button, [role="button"], input[type="submit"]'))
                    .map(el => ({
                        tag: el.tagName.toLowerCase(),
                        text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 80)
                    }))
                    .filter(x => x.text.length > 0)
                    .slice(0, 45);
                return { text: text.slice(0, 10000), controls: els };
            }"""
        )
        return {
            "ok": True,
            "title": title,
            "url": url,
            "text": str(info.get("text", ""))[: max(200, int(max_chars))],
            "controls": info.get("controls", []),
        }
    except Exception as exc:
        return {"ok": False, "error": f"CDP sayfa okuma hatası: {exc}"}
    finally:
        await pw.stop()


async def cdp_click_text(
    text: str,
    tab_index: int = 0,
    url_contains: str = "",
    exact: bool = False,
    port: int = 9222,
) -> dict[str, Any]:
    """Click a real button, link, or element by visible text directly inside an open Chrome tab."""
    pw, page, err = await _with_cdp_page(tab_index=tab_index, port=port, url_contains=url_contains)
    if err or page is None or pw is None:
        return err or {"ok": False, "error": "Sekme alınamadı."}
    try:
        loc = page.get_by_text(text, exact=exact).first
        await loc.wait_for(state="visible", timeout=3500)
        await loc.click(timeout=3500)
        return {"ok": True, "clicked_text": text, "url": page.url}
    except Exception as exc:
        return {"ok": False, "error": f"'{text}' öğesine tıklanamadı: {exc}"}
    finally:
        await pw.stop()


async def cdp_click_selector(
    selector: str,
    tab_index: int = 0,
    url_contains: str = "",
    port: int = 9222,
) -> dict[str, Any]:
    """Click an element by CSS selector inside an open Chrome tab."""
    pw, page, err = await _with_cdp_page(tab_index=tab_index, port=port, url_contains=url_contains)
    if err or page is None or pw is None:
        return err or {"ok": False, "error": "Sekme alınamadı."}
    try:
        loc = page.locator(selector).first
        await loc.click(timeout=3500)
        return {"ok": True, "clicked_selector": selector, "url": page.url}
    except Exception as exc:
        return {"ok": False, "error": f"Selector tıklanamadı ({selector}): {exc}"}
    finally:
        await pw.stop()


async def cdp_type_text(
    selector: str,
    text: str,
    press_enter: bool = False,
    tab_index: int = 0,
    url_contains: str = "",
    port: int = 9222,
) -> dict[str, Any]:
    """Fill/type text into an input element inside an open Chrome tab."""
    pw, page, err = await _with_cdp_page(tab_index=tab_index, port=port, url_contains=url_contains)
    if err or page is None or pw is None:
        return err or {"ok": False, "error": "Sekme alınamadı."}
    try:
        loc = page.locator(selector).first
        await loc.fill(text, timeout=3500)
        if press_enter:
            await loc.press("Enter")
        return {"ok": True, "selector": selector, "chars": len(text), "press_enter": press_enter}
    except Exception as exc:
        return {"ok": False, "error": f"Yazma hatası ({selector}): {exc}"}
    finally:
        await pw.stop()


async def cdp_eval_js(
    script: str,
    tab_index: int = 0,
    url_contains: str = "",
    port: int = 9222,
) -> dict[str, Any]:
    """Execute JavaScript inside an already-open Chrome tab via CDP."""
    pw, page, err = await _with_cdp_page(tab_index=tab_index, port=port, url_contains=url_contains)
    if err or page is None or pw is None:
        return err or {"ok": False, "error": "Sekme alınamadı."}
    try:
        result = await page.evaluate(script)
        return {"ok": True, "url": page.url, "result": result}
    except Exception as exc:
        return {"ok": False, "error": f"JS çalıştırma hatası: {exc}"}
    finally:
        await pw.stop()


def register_chrome_cdp_tools(registry: ToolRegistry) -> None:
    """Register Chrome DevTools Protocol tools for controlling the user's open Chrome session."""
    registry.register(
        name="cdp_list_tabs",
        description="Açık Chrome oturumundaki (--remote-debugging-port=9222) sekmeleri listeler.",
        parameters={
            "type": "object",
            "properties": {"port": {"type": "integer", "default": 9222}},
        },
        handler=cdp_list_tabs,
    )
    registry.register(
        name="cdp_read_page",
        description="Açık Chrome sekmesindeki DOM başlığını, URL'yi, metni ve tıklanabilir buton/link listesini okur.",
        parameters={
            "type": "object",
            "properties": {
                "tab_index": {"type": "integer", "default": 0},
                "url_contains": {"type": "string", "default": ""},
                "max_chars": {"type": "integer", "default": 4000},
                "port": {"type": "integer", "default": 9222},
            },
        },
        handler=cdp_read_page,
    )
    registry.register(
        name="cdp_click_text",
        description="Açık Chrome sekmesindeki buton veya bağlantıya görünen metnine göre sıfır piksel tahminiyle tıklar.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "tab_index": {"type": "integer", "default": 0},
                "url_contains": {"type": "string", "default": ""},
                "exact": {"type": "boolean", "default": False},
                "port": {"type": "integer", "default": 9222},
            },
            "required": ["text"],
        },
        handler=cdp_click_text,
    )
    registry.register(
        name="cdp_click_selector",
        description="Açık Chrome sekmesinde CSS seçici ile öğeye tıklar.",
        parameters={
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "tab_index": {"type": "integer", "default": 0},
                "url_contains": {"type": "string", "default": ""},
                "port": {"type": "integer", "default": 9222},
            },
            "required": ["selector"],
        },
        handler=cdp_click_selector,
    )
    registry.register(
        name="cdp_type_text",
        description="Açık Chrome sekmesindeki giriş alanına metin yazar.",
        parameters={
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "text": {"type": "string"},
                "press_enter": {"type": "boolean", "default": False},
                "tab_index": {"type": "integer", "default": 0},
                "url_contains": {"type": "string", "default": ""},
                "port": {"type": "integer", "default": 9222},
            },
            "required": ["selector", "text"],
        },
        handler=cdp_type_text,
    )
    registry.register(
        name="cdp_eval_js",
        description="Açık Chrome sekmesinde doğrudan JavaScript çalıştırır.",
        parameters={
            "type": "object",
            "properties": {
                "script": {"type": "string"},
                "tab_index": {"type": "integer", "default": 0},
                "url_contains": {"type": "string", "default": ""},
                "port": {"type": "integer", "default": 9222},
            },
            "required": ["script"],
        },
        handler=cdp_eval_js,
    )
