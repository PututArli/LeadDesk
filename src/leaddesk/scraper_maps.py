from __future__ import annotations

import asyncio
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from leaddesk.validator import normalize_id_phone, normalize_website_url

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]


class JobControl:
    """Cooperative pause, resume, and stop coordinator for async jobs."""

    def __init__(self) -> None:
        self._resume_event = asyncio.Event()
        self._resume_event.set()
        self._stopped = False

    def pause(self) -> None:
        self._resume_event.clear()

    def resume(self) -> None:
        self._resume_event.set()

    def stop(self) -> None:
        self._stopped = True
        self._resume_event.set()

    @property
    def is_paused(self) -> bool:
        return not self._resume_event.is_set() and not self._stopped

    @property
    def is_stopped(self) -> bool:
        return self._stopped

    async def checkpoint(self) -> bool:
        """Block while paused and return False if stop was requested."""
        await self._resume_event.wait()
        return not self._stopped


@dataclass
class ScraperConfig:
    headless: bool = True
    proxies: list[str] | None = None
    delay_min_sec: float = 1.2
    delay_max_sec: float = 3.0
    rotate_user_agent: bool = True
    batch_size: int = 5
    page_timeout_ms: int = 25000


def clean_maps_search_query(keyword: str, city: str = "") -> str:
    """Sanitize Maps query (stripping slash characters that break /maps/search/ paths and avoiding duplicate city)."""
    kw = re.sub(r"[/\\|]+", " ", (keyword or "")).strip()
    kw = re.sub(r"\s+", " ", kw)
    ct = re.sub(r"[/\\|]+", " ", (city or "")).strip()
    ct = re.sub(r"\s+", " ", ct)
    if not kw:
        return ct
    if not ct:
        return kw
    if ct.lower() in kw.lower():
        return kw
    return f"{kw} {ct}"


def unwrap_google_redirect_url(href: str) -> str:
    """Unwrap Google /url?q=... redirects into the actual destination website URL."""
    raw = (href or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if "google." in parsed.netloc.lower() and parsed.path.rstrip("/") == "/url":
        qs = parse_qs(parsed.query)
        target = (qs.get("q") or qs.get("url") or [""])[0]
        if target:
            return unquote(target).strip()
    return raw


def parse_playwright_proxy(proxy_url: str) -> dict[str, str] | None:
    raw = (proxy_url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    if not parsed.hostname:
        return None
    port_part = f":{parsed.port}" if parsed.port else ""
    config: dict[str, str] = {"server": f"{parsed.scheme}://{parsed.hostname}{port_part}"}
    if parsed.username:
        config["username"] = parsed.username
    if parsed.password:
        config["password"] = parsed.password
    return config


def parse_rating_and_reviews(text: str | None) -> tuple[float | None, int]:
    """Parse rating and review count from Indonesian or English Maps strings."""
    if not text:
        return None, 0
    cleaned = text.strip()
    rating: float | None = None
    reviews = 0

    rating_match = re.search(r"\b([1-5](?:[.,]\d)?)\b", cleaned)
    if rating_match:
        try:
            candidate = float(rating_match.group(1).replace(",", "."))
            if 0.0 <= candidate <= 5.0:
                rating = round(candidate, 1)
        except ValueError:
            rating = None

    paren_match = re.search(r"\(([\d.,]+)\)", cleaned)
    if paren_match:
        digits = re.sub(r"\D+", "", paren_match.group(1))
        if digits:
            reviews = int(digits)
    else:
        review_word_match = re.search(r"([\d.,]+)\s*(?:ulasan|reviews?)", cleaned, flags=re.IGNORECASE)
        if review_word_match:
            digits = re.sub(r"\D+", "", review_word_match.group(1))
            if digits:
                reviews = int(digits)

    return rating, reviews


def pick_user_agent(rotate: bool = True) -> str:
    return random.choice(USER_AGENTS) if rotate else USER_AGENTS[0]


def find_cached_chromium_executable() -> str | None:
    """Locate an existing Chromium binary inside the local Playwright cache."""
    roots = [
        Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")) if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") else None,
        Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright" if os.environ.get("LOCALAPPDATA") else None,
        Path.home() / ".cache" / "ms-playwright",
    ]
    candidates = [
        "chromium-*/chrome-win64/chrome.exe",
        "chromium-*/chrome-win/chrome.exe",
        "chromium-*/chrome-linux/chrome",
        "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe",
        "chromium_headless_shell-*/chrome-linux/headless_shell",
    ]
    for root in roots:
        if not root or not root.exists():
            continue
        for pattern in candidates:
            matches = sorted(root.glob(pattern), reverse=True)
            for match in matches:
                if match.is_file():
                    return str(match)
    return None


async def launch_chromium_resilient(playwright_obj, launch_kwargs: dict[str, Any]):
    """Launch default Playwright Chromium, falling back to cached Chromium or system Chrome/Edge."""
    try:
        return await playwright_obj.chromium.launch(**launch_kwargs)
    except Exception:
        cached = find_cached_chromium_executable()
        if cached:
            return await playwright_obj.chromium.launch(**{**launch_kwargs, "executable_path": cached})
        for channel in ("chrome", "msedge"):
            try:
                return await playwright_obj.chromium.launch(**{**launch_kwargs, "channel": channel})
            except Exception:
                continue
        raise


async def _human_sleep(delay_min: float, delay_max: float, control: JobControl) -> bool:
    low = max(0.2, min(delay_min, delay_max))
    high = max(low, delay_max)
    target = random.uniform(low, high)
    elapsed = 0.0
    step = 0.25
    while elapsed < target:
        if not await control.checkpoint():
            return False
        chunk = min(step, target - elapsed)
        await asyncio.sleep(chunk)
        elapsed += chunk
    return await control.checkpoint()


class GoogleMapsScraper:
    """Playwright-based scraper that collects B2B listings across cities with batch auto-save."""

    def __init__(self, config: ScraperConfig | None = None) -> None:
        self.config = config or ScraperConfig()

    async def scrape(
        self,
        keyword: str,
        cities: list[str],
        max_leads_per_city: int,
        control: JobControl,
        on_batch: Callable[[list[dict[str, Any]]], Awaitable[None]],
        on_log: Callable[[str], Awaitable[None]],
    ) -> int:
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError
        from playwright.async_api import async_playwright

        proxies = [p for p in (self.config.proxies or []) if p.strip()]
        total_collected = 0

        async with async_playwright() as p:
            for city_index, city in enumerate(cities):
                if not await control.checkpoint():
                    break

                proxy_cfg = None
                if proxies:
                    proxy_cfg = parse_playwright_proxy(proxies[city_index % len(proxies)])

                launch_kwargs: dict[str, Any] = {
                    "headless": self.config.headless,
                    "args": [
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                    ],
                }
                if proxy_cfg:
                    launch_kwargs["proxy"] = proxy_cfg

                await on_log(f"Membuka sesi pencarian '{keyword}' di {city}")
                browser = None
                try:
                    browser = await launch_chromium_resilient(p, launch_kwargs)
                    context = await browser.new_context(
                        user_agent=pick_user_agent(self.config.rotate_user_agent),
                        locale="id-ID",
                        viewport={"width": 1366, "height": 860},
                    )
                    page = await context.new_page()
                    page.set_default_timeout(self.config.page_timeout_ms)

                    search_text = clean_maps_search_query(keyword, city)
                    search_url = f"https://www.google.com/maps/search/{quote_plus(search_text)}?hl=id"
                    await page.goto(search_url, wait_until="domcontentloaded")
                    await self._dismiss_consent(page)

                    place_urls, direct_record = await self._collect_place_urls(
                        page=page,
                        limit=max_leads_per_city,
                        control=control,
                        on_log=on_log,
                        city=city,
                    )

                    # Fallback: if 'keyword + city' returned nothing (e.g., exact company name in another district),
                    # retry once with the keyword alone so specific companies like 'Indonesia Trans Network' are still found.
                    if not place_urls and direct_record is None and city.strip() and keyword.strip():
                        fallback_q = clean_maps_search_query(keyword, "")
                        if fallback_q.lower() != search_text.lower():
                            await on_log(f"Tidak ada hasil dengan kota '{city}', mencoba pencarian langsung '{fallback_q}'...")
                            await page.goto(
                                f"https://www.google.com/maps/search/{quote_plus(fallback_q)}?hl=id",
                                wait_until="domcontentloaded",
                            )
                            await self._dismiss_consent(page)
                            place_urls, direct_record = await self._collect_place_urls(
                                page=page,
                                limit=max_leads_per_city,
                                control=control,
                                on_log=on_log,
                                city=city,
                            )

                    if direct_record is not None:
                        await on_log(f"Menemukan 1 bisnis langsung di Google Maps: {direct_record['business_name']}")
                        total_collected += 1
                        await on_batch([direct_record])
                        continue

                    await on_log(f"Menemukan {len(place_urls)} kandidat bisnis di {city}")

                    pending_batch: list[dict[str, Any]] = []
                    for idx, place_url in enumerate(place_urls, start=1):
                        if not await control.checkpoint():
                            break
                        try:
                            record = await self._extract_place_details(page, place_url, city)
                            if record:
                                pending_batch.append(record)
                                total_collected += 1
                                await on_log(
                                    f"[{city} {idx}/{len(place_urls)}] {record['business_name']}"
                                )
                        except PlaywrightTimeoutError:
                            await on_log(f"[{city} {idx}/{len(place_urls)}] Timeout membuka detail tempat, lanjut")
                        except Exception as exc:
                            await on_log(f"[{city} {idx}/{len(place_urls)}] Gagal ekstraksi: {exc}")

                        if len(pending_batch) >= self.config.batch_size:
                            await on_batch(pending_batch)
                            pending_batch = []

                        if not await _human_sleep(
                            self.config.delay_min_sec,
                            self.config.delay_max_sec,
                            control,
                        ):
                            break

                    if pending_batch:
                        await on_batch(pending_batch)
                finally:
                    if browser is not None:
                        await browser.close()

        return total_collected

    async def quick_search(
        self,
        query: str,
        limit: int = 3,
        timeout_sec: float = 14.0,
    ) -> list[dict[str, Any]]:
        """Lightweight single-query Google Maps lookup used by Eksplorasi to find real businesses & websites."""
        from playwright.async_api import async_playwright

        cleaned_q = clean_maps_search_query(query)
        if not cleaned_q:
            return []

        async def _run() -> list[dict[str, Any]]:
            results: list[dict[str, Any]] = []
            async with async_playwright() as p:
                browser = await launch_chromium_resilient(
                    p,
                    {
                        "headless": True,
                        "args": ["--disable-blink-features=AutomationControlled", "--no-sandbox"],
                    },
                )
                try:
                    context = await browser.new_context(
                        user_agent=pick_user_agent(True),
                        locale="id-ID",
                        viewport={"width": 1280, "height": 820},
                    )
                    page = await context.new_page()
                    page.set_default_timeout(9000)
                    await page.goto(
                        f"https://www.google.com/maps/search/{quote_plus(cleaned_q)}?hl=id",
                        wait_until="domcontentloaded",
                    )
                    await self._dismiss_consent(page)
                    ctrl = JobControl()

                    async def _noop_log(_msg: str) -> None:
                        return None

                    place_urls, direct_record = await self._collect_place_urls(
                        page=page,
                        limit=limit,
                        control=ctrl,
                        on_log=_noop_log,
                        city="",
                    )
                    if direct_record is not None:
                        return [direct_record]
                    for place_url in place_urls[:limit]:
                        try:
                            rec = await self._extract_place_details(page, place_url, "")
                            if rec:
                                results.append(rec)
                        except Exception:
                            continue
                finally:
                    await browser.close()
            return results

        try:
            return await asyncio.wait_for(_run(), timeout=timeout_sec)
        except Exception:
            return []

    async def _dismiss_consent(self, page) -> None:
        selectors = [
            'button:has-text("Terima semua")',
            'button:has-text("Accept all")',
            'button:has-text("Saya setuju")',
            'button:has-text("I agree")',
        ]
        for selector in selectors:
            try:
                btn = page.locator(selector).first
                if await btn.is_visible(timeout=1500):
                    await btn.click()
                    await asyncio.sleep(0.8)
                    return
            except Exception:
                continue

    async def _collect_place_urls(
        self,
        page,
        limit: int,
        control: JobControl,
        on_log: Callable[[str], Awaitable[None]],
        city: str,
    ) -> tuple[list[str], dict[str, Any] | None]:
        urls: list[str] = []
        seen: set[str] = set()
        stagnant_rounds = 0

        try:
            await page.wait_for_selector(
                'div[role="feed"], h1.DUwDvf, a[href*="/maps/place/"]',
                timeout=12000,
            )
        except Exception:
            await on_log(f"Daftar hasil tidak muncul di {city or 'Maps'}, periksa koneksi atau proxy")
            return urls, None

        # Give SPA URL/feed a brief moment to settle after initial render
        await asyncio.sleep(0.8)

        # Single direct place page when query matches one exact business (even before URL updates to /maps/place/).
        has_feed = await page.locator('div[role="feed"]').count() > 0
        has_place_heading = await page.locator("h1.DUwDvf").count() > 0
        if not has_feed and (has_place_heading or "/maps/place/" in page.url):
            record = await self._extract_current_page_details(page, city)
            if record:
                return [], record
            if "/maps/place/" in page.url:
                return [page.url], None

        max_scroll_rounds = max(12, limit)
        for _ in range(max_scroll_rounds):
            if not await control.checkpoint():
                break

            anchors = page.locator('a[href*="/maps/place/"]')
            count = await anchors.count()
            prev_len = len(urls)
            for idx in range(count):
                href = await anchors.nth(idx).get_attribute("href")
                if not href:
                    continue
                canonical = href.split("?")[0]
                if canonical not in seen:
                    seen.add(canonical)
                    urls.append(href)
                    if len(urls) >= limit:
                        return urls, None

            if len(urls) == prev_len:
                stagnant_rounds += 1
            else:
                stagnant_rounds = 0

            if stagnant_rounds >= 5:
                break

            end_banner = page.locator('text=/Anda telah mencapai akhir daftar|reached the end of the list/i')
            if await end_banner.count() > 0:
                break

            feed = page.locator('div[role="feed"]').first
            try:
                await feed.evaluate("(el) => { el.scrollTop = el.scrollHeight; }")
            except Exception:
                break

            if not await _human_sleep(0.8, 1.8, control):
                break

        return urls[:limit], None

    async def _extract_place_details(
        self,
        page,
        place_url: str,
        city: str,
    ) -> dict[str, Any] | None:
        await page.goto(place_url, wait_until="domcontentloaded")
        return await self._extract_current_page_details(page, city)

    async def _extract_current_page_details(
        self,
        page,
        city: str,
    ) -> dict[str, Any] | None:
        await page.wait_for_selector("h1.DUwDvf, h1", timeout=12000)

        # Wait briefly for Maps async detail panel (address / phone / website authority link) to finish hydrating
        try:
            await page.wait_for_selector(
                'a[data-item-id="authority"], button[data-item-id="address"], button[data-item-id^="phone:tel:"]',
                timeout=3500,
            )
        except Exception:
            await asyncio.sleep(0.6)

        name = ""
        for selector in ("h1.DUwDvf", "h1"):
            loc = page.locator(selector).first
            if await loc.count() > 0:
                text = (await loc.inner_text()).strip()
                if text and text.lower() not in ("hasil", "results", "google maps"):
                    name = text
                    break
        if not name:
            return None

        category = ""
        for cat_sel in ("button.DkEaL", 'button[jsaction*="category"]'):
            cat_loc = page.locator(cat_sel).first
            if await cat_loc.count() > 0:
                cat_text = (await cat_loc.inner_text()).strip()
                if cat_text:
                    category = cat_text
                    break

        rating_text = ""
        rating_loc = page.locator("div.F7nice").first
        if await rating_loc.count() > 0:
            rating_text = (await rating_loc.inner_text()).strip()
        rating, review_count = parse_rating_and_reviews(rating_text)

        address = await self._extract_button_value(page, 'button[data-item-id="address"]')
        phone_raw = await self._extract_button_value(page, 'button[data-item-id^="phone:tel:"]')

        website_url = ""
        for web_sel in (
            'a[data-item-id="authority"]',
            'a[aria-label*="Situs Web" i]',
            'a[aria-label*="Website" i]',
            'a[data-tooltip*="Situs" i]',
            'a[data-tooltip*="website" i]',
        ):
            web_loc = page.locator(web_sel).first
            if await web_loc.count() > 0:
                href = await web_loc.get_attribute("href")
                if href:
                    unwrapped = unwrap_google_redirect_url(href)
                    website_url = normalize_website_url(unwrapped)
                    if website_url:
                        break

        phone_info = normalize_id_phone(phone_raw)
        return {
            "business_name": name,
            "category": category,
            "address": address,
            "city": city,
            "rating": rating,
            "review_count": review_count,
            "phone_raw": phone_info.raw,
            "phone_normalized": phone_info.normalized,
            "whatsapp_url": phone_info.whatsapp_url,
            "maps_url": page.url,
            "website_url": website_url,
            "has_website": bool(website_url),
        }

    async def _extract_button_value(self, page, selector: str) -> str:
        loc = page.locator(selector).first
        if await loc.count() == 0:
            return ""
        aria = await loc.get_attribute("aria-label")
        if aria and ":" in aria:
            return aria.split(":", 1)[1].strip()
        text = (await loc.inner_text()).strip()
        return text.splitlines()[-1].strip() if text else ""
