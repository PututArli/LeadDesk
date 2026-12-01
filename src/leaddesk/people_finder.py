from __future__ import annotations

import asyncio
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx
from bs4 import BeautifulSoup

from leaddesk.enricher import WebsiteEnricher
from leaddesk.scraper_maps import pick_user_agent
from leaddesk.validator import (
    check_email_mx,
    is_valid_email_syntax,
    normalize_website_url,
    prioritize_emails,
)

WIKI_USER_AGENT = "LeadDeskResearchTool/2.0 (https://github.com/leaddesk-local; contact@example.org)"

HANDLE_PLATFORMS: list[dict[str, str]] = [
    {"id": "github", "label": "GitHub", "url": "https://github.com/{handle}"},
    {"id": "gitlab", "label": "GitLab", "url": "https://gitlab.com/{handle}"},
    {"id": "devto", "label": "DEV Community", "url": "https://dev.to/{handle}"},
    {"id": "huggingface", "label": "HuggingFace", "url": "https://huggingface.co/{handle}"},
    {"id": "kaggle", "label": "Kaggle", "url": "https://www.kaggle.com/{handle}"},
    {"id": "medium", "label": "Medium", "url": "https://medium.com/@{handle}"},
    {"id": "mastodon", "label": "Mastodon", "url": "https://mastodon.social/@{handle}"},
    {"id": "instagram", "label": "Instagram", "url": "https://www.instagram.com/{handle}/"},
    {"id": "tiktok", "label": "TikTok", "url": "https://www.tiktok.com/@{handle}"},
    {"id": "linkedin", "label": "LinkedIn", "url": "https://www.linkedin.com/in/{handle}/"},
    {"id": "youtube", "label": "YouTube", "url": "https://www.youtube.com/@{handle}"},
    {"id": "linktree", "label": "Linktree", "url": "https://linktr.ee/{handle}"},
]

NOT_FOUND_TITLES = (
    "page not found",
    "not found",
    "404",
    "doesn't exist",
    "halaman tidak ditemukan",
    "couldn't find this account",
)

GENERIC_WALL_TITLES = {
    "instagram",
    "login • instagram",
    "tiktok - make your day",
    "sign in",
    "log in",
    "linkedin",
    "linkedin login, sign in | linkedin",
}

WIKIDATA_SOCIAL_PROPS: list[tuple[str, str, str]] = [
    ("P2003", "Instagram", "https://www.instagram.com/{val}/"),
    ("P2002", "X / Twitter", "https://x.com/{val}"),
    ("P2397", "YouTube", "https://www.youtube.com/channel/{val}"),
    ("P2013", "Facebook", "https://www.facebook.com/{val}"),
    ("P6634", "LinkedIn", "https://www.linkedin.com/in/{val}/"),
    ("P7085", "TikTok", "https://www.tiktok.com/@{val}"),
    ("P2037", "GitHub", "https://github.com/{val}"),
    ("P856", "Website Resmi", "{val}"),
]


@dataclass
class PlatformHit:
    platform_id: str
    label: str
    url: str
    status: str  # "found" | "not_found" | "restricted" | "error"
    title: str = ""
    bio: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def normalize_handle(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.strip().lstrip("@")
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "", cleaned)
    return cleaned[:64]


def derive_candidate_handles(full_name: str) -> list[str]:
    """Derive likely social handles from a full name (e.g. 'Sandhika Galih' -> 'sandhikagalih')."""
    tokens = [re.sub(r"[^a-z0-9]+", "", tok) for tok in (full_name or "").strip().lower().split()]
    tokens = [t for t in tokens if len(t) >= 2]
    if not tokens:
        return []
    candidates: list[str] = []
    if len(tokens) >= 2:
        joined = "".join(tokens[:2])
        candidates.extend(
            [
                joined,
                f"{tokens[0]}.{tokens[1]}",
                f"{tokens[0]}_{tokens[1]}",
                f"{tokens[0]}{tokens[-1]}",
            ]
        )
    else:
        candidates.append(tokens[0])
    return [c for c in dict.fromkeys(candidates) if len(c) >= 3]


def gravatar_md5(email: str) -> str:
    return hashlib.md5(email.strip().lower().encode("utf-8")).hexdigest()


def parse_google_news_rss(xml_text: str, limit: int = 8) -> list[dict[str, str]]:
    """Parse Google News RSS XML into structured title, url, source, and date items."""
    if not xml_text or "<item>" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    items: list[dict[str, str]] = []
    for node in root.findall(".//item")[:limit]:
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        pub_date = (node.findtext("pubDate") or "").strip()
        source_el = node.find("source")
        source = (source_el.text or "").strip() if source_el is not None and source_el.text else ""
        if title and link:
            items.append(
                {
                    "title": title[:160],
                    "url": link,
                    "snippet": f"{source} ({pub_date[:16]})".strip() if source else pub_date[:25],
                    "source": source,
                    "published_at": pub_date,
                }
            )
    return items


def extract_wikidata_socials(entity: dict[str, Any]) -> list[dict[str, str]]:
    """Extract official social media accounts and website claims from a Wikidata entity JSON."""
    claims = entity.get("claims") or {}
    found: list[dict[str, str]] = []
    for prop, label, tmpl in WIKIDATA_SOCIAL_PROPS:
        stmts = claims.get(prop) or []
        for stmt in stmts[:1]:
            mainsnak = stmt.get("mainsnak") or {}
            datavalue = mainsnak.get("datavalue") or {}
            val = datavalue.get("value")
            if isinstance(val, str) and val.strip():
                clean_val = val.strip()
                url = clean_val if tmpl == "{val}" else tmpl.format(val=clean_val.lstrip("@"))
                found.append({"label": label, "value": clean_val, "url": url})
    return found


def generate_corporate_email_candidates(full_name: str, domain: str) -> list[str]:
    """Generate common corporate email permutations from a name and company domain."""
    clean_domain = urlparse(normalize_website_url(domain)).netloc.lower()
    if clean_domain.startswith("www."):
        clean_domain = clean_domain[4:]
    if not clean_domain or "." not in clean_domain:
        return []

    parts = [re.sub(r"[^a-z0-9]+", "", p) for p in full_name.strip().lower().split()]
    parts = [p for p in parts if p]
    if not parts:
        return []

    first = parts[0]
    last = parts[-1] if len(parts) > 1 else ""
    candidates: list[str] = []
    if last:
        candidates.extend(
            [
                f"{first}.{last}@{clean_domain}",
                f"{first}{last}@{clean_domain}",
                f"{first[0]}.{last}@{clean_domain}",
                f"{first[0]}{last}@{clean_domain}",
                f"{first}@{clean_domain}",
                f"{last}@{clean_domain}",
            ]
        )
    else:
        candidates.append(f"{first}@{clean_domain}")

    return [addr for addr in dict.fromkeys(candidates) if is_valid_email_syntax(addr)]


def build_public_search_links(
    full_name: str = "",
    username: str = "",
    company: str = "",
    city: str = "",
) -> list[dict[str, str]]:
    """Build curated public search URLs for manual follow-up across open platforms."""
    query_terms = [t.strip() for t in (full_name, company, city) if t and t.strip()]
    base_q = " ".join(query_terms) or username.strip()
    if not base_q:
        return []

    quoted_name = f'"{full_name.strip()}"' if full_name.strip() else base_q
    extra = " ".join(t.strip() for t in (company, city) if t and t.strip())
    focused = f"{quoted_name} {extra}".strip()

    return [
        {"label": "LinkedIn (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:linkedin.com/in {focused}')}"},
        {"label": "Instagram (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:instagram.com {focused}')}"},
        {"label": "TikTok (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:tiktok.com {focused}')}"},
        {"label": "Facebook (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:facebook.com {focused}')}"},
        {"label": "YouTube (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:youtube.com {focused}')}"},
        {"label": "X / Twitter (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:x.com {focused}')}"},
        {"label": "Google Scholar", "url": f"https://scholar.google.com/scholar?q={quote_plus(base_q)}"},
        {"label": "GitHub Users", "url": f"https://github.com/search?q={quote_plus(username or base_q)}&type=users"},
        {"label": "Berita & Publikasi", "url": f"https://www.google.com/search?q={quote_plus(focused)}&tbm=nws"},
        {"label": "Dokumen PDF Publik", "url": f"https://www.google.com/search?q={quote_plus(f'filetype:pdf {focused}')}"},
    ]


def extract_people_from_html(html: str, base_url: str) -> list[dict[str, Any]]:
    """Extract publicly declared Person entities from JSON-LD, author meta, and LinkedIn /in/ links."""
    if not html:
        return []

    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")

    found: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    def _add_person(name: str, role: str = "", email: str = "", profile_url: str = "", source: str = "website") -> None:
        clean_name = re.sub(r"\s+", " ", (name or "")).strip()
        if len(clean_name) < 2 or len(clean_name) > 90:
            return
        key = clean_name.lower()
        if key in seen_names:
            return
        seen_names.add(key)
        found.append(
            {
                "name": clean_name,
                "role": (role or "").strip()[:120],
                "email": email.strip().lower() if is_valid_email_syntax(email) else "",
                "profile_url": profile_url.strip(),
                "source": source,
            }
        )

    for script in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        raw_json = script.string or script.get_text()
        if not raw_json or not raw_json.strip():
            continue
        try:
            parsed = json.loads(raw_json)
        except ValueError:
            continue
        stack: list[Any] = [parsed]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                node_type = node.get("@type")
                types = node_type if isinstance(node_type, list) else [node_type]
                if any(str(t).lower() == "person" for t in types if t):
                    same_as = node.get("sameAs")
                    if isinstance(same_as, list):
                        profile_url = str(same_as[0]) if same_as else ""
                    else:
                        profile_url = str(same_as or node.get("url") or "")
                    _add_person(
                        name=str(node.get("name") or ""),
                        role=str(node.get("jobTitle") or ""),
                        email=str(node.get("email") or "").replace("mailto:", ""),
                        profile_url=profile_url,
                        source="json-ld",
                    )
                for value in node.values():
                    if isinstance(value, (dict, list)):
                        stack.append(value)

    author_meta = soup.find("meta", attrs={"name": re.compile("^author$", re.I)})
    if author_meta and author_meta.get("content"):
        _add_person(str(author_meta["content"]), role="Author", source="meta-author")

    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if "linkedin.com/in/" in href.lower():
            text = anchor.get_text(" ", strip=True)
            slug = urlparse(href).path.strip("/").split("/")[-1].replace("-", " ").title()
            label = text if 2 <= len(text) <= 60 and "linkedin" not in text.lower() else slug
            _add_person(label, role="LinkedIn Profile", profile_url=href, source="linkedin-link")

    return found[:25]


class PeopleFinder:
    """Async multi-source public OSINT, social media, and professional profile lookup engine."""

    def __init__(self, timeout_sec: float = 9.0, rotate_user_agent: bool = True) -> None:
        self.timeout_sec = timeout_sec
        self.rotate_user_agent = rotate_user_agent

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": pick_user_agent(self.rotate_user_agent),
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
        }

    async def _search_github_users(self, client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
        try:
            resp = await client.get(
                "https://api.github.com/search/users",
                params={"q": query, "per_page": 5},
                headers={"Accept": "application/vnd.github+json", "User-Agent": "LeadDesk-OSINT"},
                timeout=6.0,
            )
            if resp.status_code != 200:
                return []
            return [
                {"login": item.get("login", ""), "url": item.get("html_url", ""), "avatar_url": item.get("avatar_url", "")}
                for item in (resp.json().get("items") or [])[:5]
                if item.get("login")
            ]
        except Exception:
            return []

    async def _search_bluesky(self, client: httpx.AsyncClient, query: str) -> list[PlatformHit]:
        try:
            resp = await client.get(
                "https://public.api.bsky.app/xrpc/app.bsky.actor.searchActors",
                params={"q": query, "limit": 3},
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=5.0,
            )
            if resp.status_code != 200:
                return []
            hits: list[PlatformHit] = []
            for actor in (resp.json().get("actors") or [])[:4]:
                handle = actor.get("handle") or ""
                if not handle or handle == "handle.invalid":
                    continue
                hits.append(
                    PlatformHit(
                        platform_id="bluesky",
                        label=f"Bluesky (@{handle})",
                        url=f"https://bsky.app/profile/{handle}",
                        status="found",
                        title=str(actor.get("displayName") or handle)[:120],
                        bio=str(actor.get("description") or "")[:200],
                    )
                )
            return hits
        except Exception:
            return []

    async def _search_stackoverflow(self, client: httpx.AsyncClient, query: str) -> list[PlatformHit]:
        try:
            resp = await client.get(
                "https://api.stackexchange.com/2.3/users",
                params={"order": "desc", "sort": "reputation", "inname": query, "site": "stackoverflow", "pagesize": 3},
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=5.0,
            )
            if resp.status_code != 200:
                return []
            hits: list[PlatformHit] = []
            for user in (resp.json().get("items") or [])[:3]:
                link = user.get("link") or ""
                if not link:
                    continue
                hits.append(
                    PlatformHit(
                        platform_id="stackoverflow",
                        label="Stack Overflow",
                        url=link,
                        status="found",
                        title=str(user.get("display_name") or query),
                        bio=f"Reputasi {user.get('reputation', 0)}" + (f" | {user.get('location')}" if user.get("location") else ""),
                        extra={"blog": normalize_website_url(user.get("website_url"))},
                    )
                )
            return hits
        except Exception:
            return []

    async def _search_openalex(self, client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
        try:
            resp = await client.get(
                "https://api.openalex.org/authors",
                params={"search": query, "per-page": 4},
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=6.0,
            )
            if resp.status_code != 200:
                return []
            out: list[dict[str, Any]] = []
            for author in (resp.json().get("results") or [])[:4]:
                insts = [i.get("display_name", "") for i in (author.get("last_known_institutions") or []) if i.get("display_name")]
                out.append(
                    {
                        "name": str(author.get("display_name") or ""),
                        "institution": ", ".join(insts[:2]),
                        "works_count": int(author.get("works_count") or 0),
                        "cited_by_count": int(author.get("cited_by_count") or 0),
                        "orcid": str(author.get("orcid") or ""),
                        "url": str(author.get("id") or ""),
                    }
                )
            return out
        except Exception:
            return []

    async def _search_wikidata(self, client: httpx.AsyncClient, query: str) -> dict[str, Any]:
        for lang in ("id", "en"):
            try:
                resp = await client.get(
                    "https://www.wikidata.org/w/api.php",
                    params={
                        "action": "wbsearchentities",
                        "search": query,
                        "language": lang,
                        "limit": 1,
                        "format": "json",
                    },
                    headers={"User-Agent": WIKI_USER_AGENT},
                    timeout=5.0,
                )
                if resp.status_code != 200:
                    continue
                hits = resp.json().get("search") or []
                if not hits:
                    continue
                qid = hits[0].get("id")
                if not qid:
                    continue
                ent_resp = await client.get(
                    "https://www.wikidata.org/w/api.php",
                    params={"action": "wbgetentities", "ids": qid, "props": "claims|descriptions|labels|sitelinks", "format": "json"},
                    headers={"User-Agent": WIKI_USER_AGENT},
                    timeout=5.0,
                )
                if ent_resp.status_code != 200:
                    continue
                entity = (ent_resp.json().get("entities") or {}).get(qid) or {}
                socials = extract_wikidata_socials(entity)
                return {
                    "id": qid,
                    "label": hits[0].get("label") or query,
                    "description": hits[0].get("description") or "",
                    "url": f"https://www.wikidata.org/wiki/{qid}",
                    "socials": socials,
                }
            except Exception:
                continue
        return {}

    async def _search_google_news(self, client: httpx.AsyncClient, query: str) -> list[dict[str, str]]:
        """Fetch both Global (English) and Indonesian Google News RSS feeds concurrently."""
        async def fetch_edition(hl: str, gl: str, ceid: str) -> list[dict[str, str]]:
            try:
                resp = await client.get(
                    "https://news.google.com/rss/search",
                    params={"q": query, "hl": hl, "gl": gl, "ceid": ceid},
                    headers={"User-Agent": WIKI_USER_AGENT},
                    timeout=6.0,
                )
                if resp.status_code == 200:
                    return parse_google_news_rss(resp.text, limit=6)
            except Exception:
                pass
            return []

        global_items, id_items = await asyncio.gather(
            fetch_edition("en-US", "US", "US:en"),
            fetch_edition("id", "ID", "ID:id"),
        )
        merged: list[dict[str, str]] = []
        seen_titles: set[str] = set()
        for item in id_items + global_items:
            key = item.get("title", "").lower()
            if key and key not in seen_titles:
                seen_titles.add(key)
                merged.append(item)
        return merged[:12]

    async def _check_github(self, client: httpx.AsyncClient, handle: str) -> PlatformHit:
        profile_url = f"https://github.com/{handle}"
        try:
            resp = await client.get(
                f"https://api.github.com/users/{handle}",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "LeadDesk-OSINT"},
            )
            if resp.status_code == 404:
                return PlatformHit("github", "GitHub", profile_url, "not_found")
            if resp.status_code == 200:
                data = resp.json()
                return PlatformHit(
                    platform_id="github",
                    label="GitHub",
                    url=data.get("html_url") or profile_url,
                    status="found",
                    title=str(data.get("name") or data.get("login") or handle),
                    bio=str(data.get("bio") or ""),
                    extra={
                        "company": str(data.get("company") or ""),
                        "location": str(data.get("location") or ""),
                        "blog": normalize_website_url(data.get("blog")),
                        "public_repos": data.get("public_repos", 0),
                        "followers": data.get("followers", 0),
                        "avatar_url": str(data.get("avatar_url") or ""),
                        "email": str(data.get("email") or ""),
                        "twitter_username": str(data.get("twitter_username") or ""),
                    },
                )
            return PlatformHit("github", "GitHub", profile_url, "restricted")
        except Exception:
            return PlatformHit("github", "GitHub", profile_url, "error")

    async def _check_devto(self, client: httpx.AsyncClient, handle: str) -> PlatformHit:
        profile_url = f"https://dev.to/{handle}"
        try:
            resp = await client.get(f"https://dev.to/api/users/by_username?url={quote_plus(handle)}")
            if resp.status_code == 404:
                return PlatformHit("devto", "DEV Community", profile_url, "not_found")
            if resp.status_code == 200:
                data = resp.json()
                return PlatformHit(
                    platform_id="devto",
                    label="DEV Community",
                    url=profile_url,
                    status="found",
                    title=str(data.get("name") or handle),
                    bio=str(data.get("summary") or ""),
                    extra={
                        "location": str(data.get("location") or ""),
                        "blog": normalize_website_url(data.get("website_url")),
                    },
                )
            return PlatformHit("devto", "DEV Community", profile_url, "restricted")
        except Exception:
            return PlatformHit("devto", "DEV Community", profile_url, "error")

    async def _check_generic_platform(
        self,
        client: httpx.AsyncClient,
        platform: dict[str, str],
        handle: str,
    ) -> PlatformHit:
        url = platform["url"].format(handle=handle)
        try:
            resp = await client.get(url)
            if resp.status_code == 404:
                return PlatformHit(platform["id"], platform["label"], url, "not_found")
            if resp.status_code in (401, 403, 429, 999):
                return PlatformHit(platform["id"], platform["label"], url, "restricted")
            if resp.status_code >= 400:
                return PlatformHit(platform["id"], platform["label"], url, "error")

            html = resp.text[:160000]
            soup = BeautifulSoup(html, "html.parser")
            title_tag = soup.find("meta", property="og:title")
            title = str(title_tag.get("content", "")).strip() if title_tag else ""
            if not title and soup.title:
                title = soup.title.get_text(" ", strip=True)

            desc_tag = soup.find("meta", property="og:description") or soup.find(
                "meta", attrs={"name": "description"}
            )
            bio = str(desc_tag.get("content", "")).strip()[:240] if desc_tag else ""

            lower_title = title.lower().strip()
            if any(marker in lower_title for marker in NOT_FOUND_TITLES):
                return PlatformHit(platform["id"], platform["label"], url, "not_found")
            if not lower_title or lower_title in GENERIC_WALL_TITLES:
                return PlatformHit(platform["id"], platform["label"], str(resp.url), "restricted", title=title[:120], bio=bio)

            return PlatformHit(
                platform_id=platform["id"],
                label=platform["label"],
                url=str(resp.url),
                status="found",
                title=title[:120],
                bio=bio,
            )
        except Exception:
            return PlatformHit(platform["id"], platform["label"], url, "error")

    async def _check_gravatar(self, client: httpx.AsyncClient, email: str) -> dict[str, Any] | None:
        if not is_valid_email_syntax(email):
            return None
        digest = gravatar_md5(email)
        try:
            resp = await client.get(f"https://en.gravatar.com/{digest}.json")
            if resp.status_code != 200:
                return None
            entries = resp.json().get("entry") or []
            if not entries:
                return None
            entry = entries[0]
            return {
                "display_name": str(entry.get("displayName") or ""),
                "about": str(entry.get("aboutMe") or ""),
                "location": str(entry.get("currentLocation") or ""),
                "profile_url": str(entry.get("profileUrl") or f"https://gravatar.com/{digest}"),
                "avatar_url": str(entry.get("thumbnailUrl") or ""),
                "accounts": [
                    {
                        "label": str(acc.get("shortname") or acc.get("domain") or "Akun"),
                        "url": str(acc.get("url") or ""),
                    }
                    for acc in (entry.get("accounts") or [])
                    if acc.get("url")
                ],
            }
        except Exception:
            return None

    async def _scan_website_team(self, client: httpx.AsyncClient, raw_domain: str) -> list[dict[str, Any]]:
        base_url = normalize_website_url(raw_domain)
        if not base_url:
            return []
        parsed = urlparse(base_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        targets = [base_url, f"{origin}/about", f"{origin}/team", f"{origin}/tentang", f"{origin}/tim"]
        unique_targets = list(dict.fromkeys(targets))

        async def fetch_one(url: str) -> list[dict[str, Any]]:
            try:
                resp = await client.get(url)
                if resp.status_code >= 400:
                    return []
                return extract_people_from_html(resp.text[:300000], url)
            except Exception:
                return []

        batches = await asyncio.gather(*(fetch_one(u) for u in unique_targets))
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for batch in batches:
            for person in batch:
                key = person["name"].lower()
                if key not in seen:
                    seen.add(key)
                    merged.append(person)
        return merged[:25]

    async def lookup(
        self,
        full_name: str = "",
        username: str = "",
        email: str = "",
        domain: str = "",
        company: str = "",
        city: str = "",
        check_mx: bool = True,
    ) -> dict[str, Any]:
        clean_name = full_name.strip()
        clean_handle = normalize_handle(username)
        clean_email = email.strip().lower()
        clean_domain = normalize_website_url(domain)
        clean_company = company.strip()
        clean_city = city.strip()

        platforms: list[PlatformHit] = []
        seen_urls: set[str] = set()
        gravatar_info: dict[str, Any] | None = None
        team_people: list[dict[str, Any]] = []
        discovered_emails: list[str] = []
        news_articles: list[dict[str, str]] = []
        academic_profiles: list[dict[str, Any]] = []
        wikidata_info: dict[str, Any] = {}
        github_candidates: list[dict[str, Any]] = []
        social_links_extra: dict[str, str] = {}

        if is_valid_email_syntax(clean_email):
            discovered_emails.append(clean_email)

        def add_platform(hit: PlatformHit) -> None:
            norm_url = hit.url.rstrip("/").lower()
            if norm_url in seen_urls:
                return
            seen_urls.add(norm_url)
            platforms.append(hit)

        async with httpx.AsyncClient(
            headers=self._headers(),
            follow_redirects=True,
            timeout=httpx.Timeout(self.timeout_sec),
        ) as client:
            # Stage 1: Multi-source public discovery by full name (even when username is blank)
            search_term = clean_name or clean_handle
            if search_term:
                gh_users, bsky_hits, so_hits, oa_hits, wd_info, news_hits = await asyncio.gather(
                    self._search_github_users(client, search_term),
                    self._search_bluesky(client, search_term),
                    self._search_stackoverflow(client, search_term),
                    self._search_openalex(client, search_term),
                    self._search_wikidata(client, search_term),
                    self._search_google_news(client, f'"{search_term}"' if " " in search_term else search_term),
                    return_exceptions=True,
                )
                if isinstance(gh_users, list):
                    github_candidates = gh_users
                if isinstance(bsky_hits, list):
                    for h in bsky_hits:
                        add_platform(h)
                if isinstance(so_hits, list):
                    for h in so_hits:
                        add_platform(h)
                if isinstance(oa_hits, list):
                    academic_profiles = oa_hits
                if isinstance(wd_info, dict) and wd_info:
                    wikidata_info = wd_info
                    for soc in wd_info.get("socials") or []:
                        add_platform(
                            PlatformHit(
                                platform_id=f"wikidata_{soc['label'].lower().replace(' ', '_')}",
                                label=f"{soc['label']} (Wikidata)",
                                url=soc["url"],
                                status="found",
                                title=wd_info.get("label") or search_term,
                                bio=wd_info.get("description") or "",
                            )
                        )
                if isinstance(news_hits, list):
                    news_articles = news_hits

            # Derive best handle if user only typed a full name
            if not clean_handle and clean_name:
                name_tokens = [re.sub(r"[^a-z0-9]+", "", t) for t in clean_name.lower().split() if len(t) >= 2]
                matched_gh = ""
                for cand in github_candidates:
                    login_l = cand["login"].lower()
                    if any(tok in login_l for tok in name_tokens):
                        matched_gh = cand["login"]
                        break
                derived = derive_candidate_handles(clean_name)
                clean_handle = matched_gh or (derived[0] if derived else "")

            # Stage 2: Direct cross-platform handle scan + Gravatar + website team crawl
            tasks = []
            if clean_handle:
                for plat in HANDLE_PLATFORMS:
                    if plat["id"] == "github":
                        tasks.append(("platform", self._check_github(client, clean_handle)))
                    elif plat["id"] == "devto":
                        tasks.append(("platform", self._check_devto(client, clean_handle)))
                    else:
                        tasks.append(("platform", self._check_generic_platform(client, plat, clean_handle)))

            if is_valid_email_syntax(clean_email):
                tasks.append(("gravatar", self._check_gravatar(client, clean_email)))

            if clean_domain:
                tasks.append(("team", self._scan_website_team(client, clean_domain)))

            linktree_url = ""
            if tasks:
                results = await asyncio.gather(*(coro for _, coro in tasks), return_exceptions=True)
                for (kind, _), res in zip(tasks, results):
                    if isinstance(res, Exception):
                        continue
                    if kind == "platform" and isinstance(res, PlatformHit):
                        add_platform(res)
                        if res.status == "found":
                            if res.platform_id == "linktree":
                                linktree_url = res.url
                            if res.extra.get("twitter_username"):
                                tw = res.extra["twitter_username"].lstrip("@")
                                add_platform(
                                    PlatformHit(
                                        platform_id="twitter",
                                        label="X / Twitter (GitHub)",
                                        url=f"https://x.com/{tw}",
                                        status="found",
                                        title=f"@{tw}",
                                    )
                                )
                            if res.extra.get("email") and is_valid_email_syntax(res.extra["email"]):
                                discovered_emails.append(res.extra["email"])
                            if not clean_name and res.title:
                                clean_name = res.title
                            if not clean_company and res.extra.get("company"):
                                clean_company = res.extra["company"].lstrip("@").strip()
                            if not clean_city and res.extra.get("location"):
                                clean_city = res.extra["location"]
                            if not clean_domain and res.extra.get("blog"):
                                clean_domain = res.extra["blog"]
                    elif kind == "gravatar" and isinstance(res, dict):
                        gravatar_info = res
                        if not clean_name and res.get("display_name"):
                            clean_name = res["display_name"]
                        if not clean_city and res.get("location"):
                            clean_city = res["location"]
                        for acc in res.get("accounts") or []:
                            add_platform(
                                PlatformHit(
                                    platform_id="gravatar_acc",
                                    label=f"{acc['label']} (Gravatar)",
                                    url=acc["url"],
                                    status="found",
                                    title=res.get("display_name") or clean_name,
                                )
                            )
                    elif kind == "team" and isinstance(res, list):
                        team_people = res
                        for person in res:
                            if person.get("email"):
                                discovered_emails.append(person["email"])

            # Stage 3: Chain-crawl Linktree or personal blog to uncover official socials & public emails
            chain_urls = [u for u in (linktree_url, clean_domain) if u][:2]
            if chain_urls:
                enricher = WebsiteEnricher(timeout_sec=6.0)
                chain_results = await asyncio.gather(
                    *(enricher.enrich_url(u, check_mx=False) for u in chain_urls),
                    return_exceptions=True,
                )
                for cr in chain_results:
                    if isinstance(cr, Exception):
                        continue
                    discovered_emails.extend(cr.emails)
                    if cr.whatsapp_url:
                        social_links_extra["whatsapp_url"] = cr.whatsapp_url
                    for label, attr in (
                        ("Instagram (Tautan)", "instagram_url"),
                        ("Facebook (Tautan)", "facebook_url"),
                        ("TikTok (Tautan)", "tiktok_url"),
                        ("LinkedIn (Tautan)", "linkedin_url"),
                    ):
                        val = getattr(cr, attr, "")
                        if val and "linktr.ee" not in val.lower() and "/linktree" not in val.lower():
                            social_links_extra[attr] = val
                            add_platform(PlatformHit(attr, label, val, "found", title=clean_name or clean_handle))

        # Sort found platforms first so users see real hits immediately
        order = {"found": 0, "restricted": 1, "not_found": 2, "error": 3}
        platforms.sort(key=lambda h: order.get(h.status, 9))

        email_patterns = (
            generate_corporate_email_candidates(clean_name, clean_domain)
            if (clean_name and clean_domain)
            else []
        )
        all_emails = prioritize_emails(discovered_emails)
        mx_target = all_emails[0] if all_emails else (email_patterns[0] if email_patterns else "")
        mx_valid: bool | None = None
        if check_mx and mx_target:
            mx_valid = await asyncio.to_thread(check_email_mx, mx_target)

        found_profiles = [hit.__dict__ for hit in platforms if hit.status == "found"]
        bio_parts = [hit.bio for hit in platforms if hit.status == "found" and hit.bio]
        if wikidata_info.get("description"):
            bio_parts.insert(0, str(wikidata_info["description"]))
        if gravatar_info and gravatar_info.get("about"):
            bio_parts.append(gravatar_info["about"])

        return {
            "summary": {
                "full_name": clean_name or clean_handle or clean_email,
                "username": clean_handle,
                "company": clean_company or (academic_profiles[0]["institution"] if academic_profiles else ""),
                "location": clean_city,
                "website_url": clean_domain,
                "bio": bio_parts[0] if bio_parts else "",
                "primary_email": all_emails[0] if all_emails else "",
                "emails": all_emails,
                "email_mx_valid": mx_valid,
                "platforms_found_count": len(found_profiles),
                "news_count": len(news_articles),
                "academic_count": len(academic_profiles),
                **social_links_extra,
            },
            "platforms": [hit.__dict__ for hit in platforms],
            "github_candidates": github_candidates,
            "academic_profiles": academic_profiles,
            "news_articles": news_articles,
            "wikidata": wikidata_info,
            "gravatar": gravatar_info,
            "email_patterns": email_patterns,
            "website_team": team_people,
            "search_links": build_public_search_links(
                full_name=clean_name,
                username=clean_handle,
                company=clean_company,
                city=clean_city,
            ),
        }
