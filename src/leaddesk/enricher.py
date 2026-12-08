from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from leaddesk.scraper_maps import JobControl, pick_user_agent
from leaddesk.validator import (
    check_email_mx,
    normalize_id_phone,
    normalize_website_url,
    prioritize_emails,
)

EMAIL_FIND_REGEX = re.compile(
    r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,12}"
)

CONTACT_PATH_CANDIDATES = (
    "/contact",
    "/contact-us",
    "/kontak",
    "/hubungi-kami",
    "/about",
    "/tentang",
)

CONTACT_LINK_KEYWORDS = (
    "contact",
    "kontak",
    "hubungi",
    "about",
    "tentang",
)

SOCIAL_PATTERNS = {
    "instagram_url": re.compile(r"https?://(?:www\.)?instagram\.com/[A-Za-z0-9._-]+/?", re.IGNORECASE),
    "facebook_url": re.compile(r"https?://(?:www\.|m\.)?facebook\.com/[A-Za-z0-9._-]+/?", re.IGNORECASE),
    "tiktok_url": re.compile(r"https?://(?:www\.)?tiktok\.com/@[A-Za-z0-9._-]+/?", re.IGNORECASE),
    "linkedin_url": re.compile(
        r"https?://(?:www\.|[a-z]{2}\.)?linkedin\.com/(?:company|in)/[A-Za-z0-9._%-]+/?",
        re.IGNORECASE,
    ),
}

IGNORED_SOCIAL_SLUGS = {
    "sharer",
    "sharer.php",
    "share",
    "share.php",
    "dialog",
    "plugins",
    "tr",
    "p",
    "reel",
    "explore",
    "stories",
    "accounts",
}

MAX_HTML_BYTES = 2 * 1024 * 1024


@dataclass
class ExtractedContacts:
    emails: list[str] = field(default_factory=list)
    whatsapp_url: str = ""
    instagram_url: str = ""
    facebook_url: str = ""
    tiktok_url: str = ""
    linkedin_url: str = ""
    discovered_subpages: list[str] = field(default_factory=list)


@dataclass
class EnrichmentResult:
    url: str
    pages_checked: list[str]
    emails: list[str]
    primary_email: str
    email_mx_valid: bool | None
    whatsapp_url: str
    instagram_url: str
    facebook_url: str
    tiktok_url: str
    linkedin_url: str
    status: str
    error: str = ""


def decode_cfemail(encoded_hex: str) -> str:
    """Decode Cloudflare email-protection data-cfemail hex strings."""
    cleaned = encoded_hex.strip()
    if len(cleaned) < 4 or len(cleaned) % 2 != 0:
        return ""
    try:
        key = int(cleaned[:2], 16)
        chars = [chr(int(cleaned[i : i + 2], 16) ^ key) for i in range(2, len(cleaned), 2)]
        return "".join(chars)
    except ValueError:
        return ""


def _extract_whatsapp_from_href(href: str) -> str:
    lower = href.lower()
    if "wa.me/" in lower:
        parsed = urlparse(href)
        number = parsed.path.strip("/").split("/")[0]
        phone = normalize_id_phone(number)
        return phone.whatsapp_url
    if "whatsapp.com/send" in lower:
        parsed = urlparse(href)
        phone_vals = parse_qs(parsed.query).get("phone", [])
        if phone_vals:
            phone = normalize_id_phone(phone_vals[0])
            return phone.whatsapp_url
    if lower.startswith("tel:"):
        phone = normalize_id_phone(href[4:])
        return phone.whatsapp_url
    return ""


def _clean_social_url(field_name: str, candidate: str) -> str:
    pattern = SOCIAL_PATTERNS[field_name]
    match = pattern.search(candidate)
    if not match:
        return ""
    url = match.group(0).rstrip("/")
    slug = urlparse(url).path.strip("/").split("/")[0].lower()
    if not slug or slug in IGNORED_SOCIAL_SLUGS:
        return ""
    return url


def extract_contacts_from_html(html: str, base_url: str) -> ExtractedContacts:
    """Parse emails, WhatsApp links, social profiles, and internal contact URLs from HTML."""
    result = ExtractedContacts()
    if not html:
        return result

    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")

    raw_emails: list[str] = []
    base_host = urlparse(base_url).netloc.lower()
    discovered: list[str] = []
    seen_subpages: set[str] = set()

    for cf_node in soup.select("[data-cfemail]"):
        decoded = decode_cfemail(str(cf_node.get("data-cfemail", "")))
        if decoded:
            raw_emails.append(decoded)

    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href:
            continue
        lower_href = href.lower()

        if lower_href.startswith("mailto:"):
            addr = href[7:].split("?", 1)[0].strip()
            if addr:
                raw_emails.append(addr)
            continue

        if not result.whatsapp_url and (
            "wa.me/" in lower_href
            or "whatsapp.com/send" in lower_href
            or lower_href.startswith("tel:")
        ):
            wa = _extract_whatsapp_from_href(href)
            if wa:
                result.whatsapp_url = wa

        full_href = urljoin(base_url, href)
        for social_field in SOCIAL_PATTERNS:
            if not getattr(result, social_field):
                cleaned = _clean_social_url(social_field, full_href)
                if cleaned:
                    setattr(result, social_field, cleaned)

        parsed = urlparse(full_href)
        if parsed.scheme in ("http", "https") and parsed.netloc.lower() == base_host:
            link_hint = f"{parsed.path} {anchor.get_text(' ', strip=True)}".lower()
            if any(word in link_hint for word in CONTACT_LINK_KEYWORDS):
                normalized_sub = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
                if normalized_sub != base_url.rstrip("/") and normalized_sub not in seen_subpages:
                    seen_subpages.add(normalized_sub)
                    discovered.append(normalized_sub)

    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    visible_text = soup.get_text(" ", strip=True)
    raw_emails.extend(EMAIL_FIND_REGEX.findall(visible_text))

    if not result.whatsapp_url:
        wa_match = re.search(r"https?://(?:wa\.me|api\.whatsapp\.com/send\?phone=)[0-9+]+", html, re.IGNORECASE)
        if wa_match:
            result.whatsapp_url = _extract_whatsapp_from_href(wa_match.group(0))

    result.emails = prioritize_emails(raw_emails)
    result.discovered_subpages = discovered[:4]
    return result


class WebsiteEnricher:
    """Async website crawler that visits homepage and contact/about pages to enrich leads."""

    def __init__(
        self,
        proxies: list[str] | None = None,
        rotate_user_agent: bool = True,
        timeout_sec: float = 12.0,
    ) -> None:
        self.proxies = [p.strip() for p in (proxies or []) if p.strip()]
        self.rotate_user_agent = rotate_user_agent
        self.timeout_sec = timeout_sec

    async def _fetch_html(self, client: httpx.AsyncClient, url: str) -> str:
        try:
            async with client.stream("GET", url) as response:
                if response.status_code >= 400:
                    return ""
                content_type = response.headers.get("content-type", "").lower()
                if content_type and "html" not in content_type and "text" not in content_type:
                    return ""
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_HTML_BYTES:
                        break
                    chunks.append(chunk)
                return b"".join(chunks).decode(response.encoding or "utf-8", errors="ignore")
        except Exception:
            return ""

    async def enrich_url(
        self,
        raw_url: str,
        check_mx: bool = False,
        proxy_index: int = 0,
    ) -> EnrichmentResult:
        url = normalize_website_url(raw_url)
        if not url:
            return EnrichmentResult(
                url=raw_url,
                pages_checked=[],
                emails=[],
                primary_email="",
                email_mx_valid=None,
                whatsapp_url="",
                instagram_url="",
                facebook_url="",
                tiktok_url="",
                linkedin_url="",
                status="skipped",
                error="URL website tidak valid",
            )

        proxy = self.proxies[proxy_index % len(self.proxies)] if self.proxies else None
        headers = {
            "User-Agent": pick_user_agent(self.rotate_user_agent),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        client_kwargs: dict[str, Any] = {
            "headers": headers,
            "follow_redirects": True,
            "timeout": httpx.Timeout(self.timeout_sec),
            "verify": True,
        }
        if proxy:
            client_kwargs["proxy"] = proxy

        pages_checked: list[str] = []
        all_emails: list[str] = []
        whatsapp_url = ""
        instagram_url = ""
        facebook_url = ""
        tiktok_url = ""
        linkedin_url = ""

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                home_html = await self._fetch_html(client, url)
                if not home_html:
                    return EnrichmentResult(
                        url=url,
                        pages_checked=[url],
                        emails=[],
                        primary_email="",
                        email_mx_valid=None,
                        whatsapp_url="",
                        instagram_url="",
                        facebook_url="",
                        tiktok_url="",
                        linkedin_url="",
                        status="failed",
                        error="Website tidak merespons atau tidak mengembalikan HTML",
                    )

                pages_checked.append(url)
                home_data = extract_contacts_from_html(home_html, url)
                all_emails.extend(home_data.emails)
                whatsapp_url = home_data.whatsapp_url
                instagram_url = home_data.instagram_url
                facebook_url = home_data.facebook_url
                tiktok_url = home_data.tiktok_url
                linkedin_url = home_data.linkedin_url

                parsed = urlparse(url)
                origin = f"{parsed.scheme}://{parsed.netloc}"
                candidate_urls: list[str] = []
                seen = {url.rstrip("/")}

                for candidate in home_data.discovered_subpages + [
                    f"{origin}{path}" for path in CONTACT_PATH_CANDIDATES
                ]:
                    norm = candidate.rstrip("/")
                    if norm not in seen:
                        seen.add(norm)
                        candidate_urls.append(norm)

                sub_targets = candidate_urls[:5]
                sub_htmls = await asyncio.gather(
                    *(self._fetch_html(client, target) for target in sub_targets),
                    return_exceptions=True,
                )

                for target, html_result in zip(sub_targets, sub_htmls):
                    if isinstance(html_result, str) and html_result:
                        pages_checked.append(target)
                        sub_data = extract_contacts_from_html(html_result, target)
                        all_emails.extend(sub_data.emails)
                        whatsapp_url = whatsapp_url or sub_data.whatsapp_url
                        instagram_url = instagram_url or sub_data.instagram_url
                        facebook_url = facebook_url or sub_data.facebook_url
                        tiktok_url = tiktok_url or sub_data.tiktok_url
                        linkedin_url = linkedin_url or sub_data.linkedin_url
        except Exception as exc:
            return EnrichmentResult(
                url=url,
                pages_checked=pages_checked,
                emails=[],
                primary_email="",
                email_mx_valid=None,
                whatsapp_url="",
                instagram_url="",
                facebook_url="",
                tiktok_url="",
                linkedin_url="",
                status="failed",
                error=str(exc),
            )

        merged_emails = prioritize_emails(all_emails)
        primary_email = merged_emails[0] if merged_emails else ""
        mx_valid: bool | None = None
        if check_mx and primary_email:
            mx_valid = await asyncio.to_thread(check_email_mx, primary_email)

        return EnrichmentResult(
            url=url,
            pages_checked=pages_checked,
            emails=merged_emails,
            primary_email=primary_email,
            email_mx_valid=mx_valid,
            whatsapp_url=whatsapp_url,
            instagram_url=instagram_url,
            facebook_url=facebook_url,
            tiktok_url=tiktok_url,
            linkedin_url=linkedin_url,
            status="enriched",
        )

    async def enrich_leads(
        self,
        leads: list[Any],
        concurrency: int,
        check_mx: bool,
        control: JobControl,
        on_result: Callable[[Any, EnrichmentResult], Awaitable[None]],
        on_log: Callable[[str], Awaitable[None]],
    ) -> int:
        semaphore = asyncio.Semaphore(max(1, min(20, concurrency)))
        completed = 0

        async def worker(idx: int, lead: Any) -> None:
            nonlocal completed
            if not await control.checkpoint():
                return
            async with semaphore:
                if not await control.checkpoint():
                    return
                res = await self.enrich_url(
                    lead.website_url,
                    check_mx=check_mx,
                    proxy_index=idx,
                )
                if control.is_stopped:
                    return
                await on_result(lead, res)
                completed += 1
                if not control.is_stopped:
                    summary = (
                        res.primary_email
                        or res.whatsapp_url
                        or res.instagram_url
                        or res.facebook_url
                        or res.tiktok_url
                        or res.linkedin_url
                        or res.status
                    )
                    await on_log(f"[Enrich {completed}/{len(leads)}] {lead.business_name}: {summary}")

        await asyncio.gather(*(worker(i, lead) for i, lead in enumerate(leads)), return_exceptions=True)
        return completed
