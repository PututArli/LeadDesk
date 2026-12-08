from __future__ import annotations

import asyncio
import base64
import difflib
import hashlib
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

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

# Open/API-friendly platforms safe to probe directly even when searching by full name
OPEN_PROBE_PLATFORM_IDS = {"github", "devto", "gitlab", "huggingface", "linktree", "mastodon"}

NOT_FOUND_TITLES = (
    "page not found",
    "not found",
    "404",
    "doesn't exist",
    "does not exist",
    "halaman tidak ditemukan",
    "halaman ini tidak tersedia",
    "page isn't available",
    "sorry, this page isn't available",
    "couldn't find this account",
    "tidak dapat menemukan akun ini",
    "user not found",
    "account suspended",
    "this account doesn't exist",
    "out of nothing, something",
    "no such user",
)

GENERIC_WALL_TITLES = {
    "instagram",
    "login • instagram",
    "login - instagram",
    "masuk • instagram",
    "tiktok",
    "tiktok - make your day",
    "log in | tiktok",
    "sign in",
    "log in",
    "login",
    "masuk",
    "linkedin",
    "linkedin login, sign in | linkedin",
    "sign in | linkedin",
    "sign up | linkedin",
    "join linkedin",
    "authwall",
    "youtube",
    "linktree",
    "medium",
    "sign in · gitlab",
    "gitlab",
    "kaggle: your machine learning and data science community",
    "kaggle",
    "huggingface – the ai community building the future.",
    "hugging face – the ai community building the future.",
    "just a moment...",
    "attention required! | cloudflare",
    "access denied",
    "security check",
    "facebook",
    "log in or sign up to view",
    "masuk atau daftar untuk melihat",
    "x",
    "twitter",
}

LOGIN_REDIRECT_SEGMENTS = (
    "/accounts/login",
    "/login",
    "/signin",
    "/sign_in",
    "/users/sign_in",
    "/authwall",
    "/checkpoint",
    "/challenge",
    "/uas/login",
    "/i/flow/login",
)

BODY_NOT_FOUND_MARKERS = (
    "sorry, this page isn't available",
    "the link you followed may be broken",
    "halaman ini tidak tersedia",
    "tautan yang anda ikuti mungkin rusak",
    "couldn't find this account",
    "tidak dapat menemukan akun ini",
    "the page you're looking for doesn't exist",
    "this page isn't available",
    "we couldn't find the page you were looking for",
    "profile not found",
    "user does not exist",
)

STOP_NAME_TOKENS = {
    "dr", "ir", "st", "mt", "se", "sh", "mh", "mm", "si", "mpd", "spd", "skm",
    "skom", "mkom", "hj", "pt", "cv", "tbk", "ud", "official", "real", "the",
    "and", "dan", "bin", "binti", "di", "ke", "dari", "id", "com", "net", "org",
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

RESERVED_PATHS: dict[str, set[str]] = {
    "instagram": {
        "p", "reel", "reels", "stories", "tv", "explore", "accounts", "about",
        "legal", "developer", "directory", "tags", "popular", "web", "api",
        "direct", "login", "signup", "emails", "privacy", "terms", "help",
    },
    "facebook": {
        "posts", "watch", "groups", "events", "marketplace", "gaming", "reel",
        "reels", "share", "sharer", "sharer.php", "login", "login.php", "help",
        "pages", "hashtag", "photo", "photo.php", "video", "videos", "public",
        "people", "stories", "policies", "privacy", "terms", "ads", "business",
        "dialog", "plugins", "flx", "r.php", "recover",
    },
    "twitter": {
        "home", "explore", "search", "hashtag", "i", "intent", "share", "login",
        "signup", "tos", "privacy", "settings", "notifications", "messages",
        "compose", "about", "download", "jobs",
    },
    "github": {
        "topics", "explore", "features", "pricing", "login", "join", "signup",
        "search", "marketplace", "sponsors", "orgs", "about", "security",
        "contact", "enterprise", "collections", "events", "trending",
        "notifications", "settings", "issues", "pulls", "codespaces", "copilot",
        "site", "customer-stories", "solutions", "resources", "readme",
    },
    "youtube": {
        "watch", "shorts", "playlist", "results", "feed", "account", "about",
        "t", "premium", "gaming", "live", "podcasts", "redirect", "embed",
    },
    "linktree": {
        "s", "register", "login", "marketplace", "blog", "help", "discover",
        "admin", "pricing", "about", "enterprise",
    },
    "gitlab": {
        "explore", "users", "help", "groups", "dashboard", "projects", "snippets",
    },
    "devto": {
        "t", "top", "latest", "listings", "podcasts", "videos", "tags", "faq",
        "about", "contact", "privacy", "terms", "enter", "search", "readinglist",
    },
}


@dataclass
class PlatformHit:
    platform_id: str
    label: str
    url: str
    status: str  # "found" | "not_found" | "restricted" | "error"
    title: str = ""
    bio: str = ""
    confidence: int = 0
    confidence_label: str = ""
    match_reasons: list[str] = field(default_factory=list)
    handle: str = ""
    discovery_source: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def normalize_text_for_match(text: str | None) -> str:
    """Fold accents, curly apostrophes, and whitespace for reliable matching."""
    if not text:
        return ""
    folded = unicodedata.normalize("NFKD", str(text))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = folded.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    folded = re.sub(r"\s+", " ", folded).strip().lower()
    return folded


def extract_name_tokens(text: str | None) -> list[str]:
    """Extract normalized meaningful name tokens (excluding academic titles/noise)."""
    norm = normalize_text_for_match(text)
    raw_tokens = re.findall(r"[a-z0-9]+", norm)
    tokens = [t for t in raw_tokens if len(t) >= 2 and t not in STOP_NAME_TOKENS]
    return list(dict.fromkeys(tokens))


def consonant_skeleton(token: str) -> str:
    """Reduce a token to its consonant skeleton to match vowel-dropped handles (e.g. 'pratama' -> 'prtm')."""
    clean = re.sub(r"[^a-z]", "", (token or "").lower())
    if len(clean) <= 3:
        return clean
    first = clean[0]
    rest = re.sub(r"[aeiou]", "", clean[1:])
    return first + rest


def normalize_handle(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.strip().lstrip("@")
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "", cleaned)
    return cleaned[:64]


def derive_candidate_handles(full_name: str) -> list[str]:
    """Derive likely social handles from a full name (e.g. 'Sandhika Galih' -> 'sandhikagalih')."""
    tokens = extract_name_tokens(full_name)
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
                f"{tokens[0]}_{tokens[-1]}",
                f"{tokens[0][0]}{tokens[-1]}",
            ]
        )
    else:
        candidates.append(tokens[0])
    return [c for c in dict.fromkeys(candidates) if len(c) >= 3]


def parse_person_query_context(raw: str) -> tuple[str, list[str]]:
    """Split optional context after comma/pipe/dash (e.g. 'Rizky Pratama, Bandung' -> ('Rizky Pratama', ['Bandung']))."""
    cleaned = re.sub(r"^(?:person|orang|profil):", "", (raw or ""), flags=re.IGNORECASE).strip()
    if not cleaned:
        return "", []
    if "," in cleaned:
        parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        return parts[0], parts[1:]
    if " | " in cleaned:
        parts = [p.strip() for p in cleaned.split("|") if p.strip()]
        return parts[0], parts[1:]
    if " - " in cleaned:
        parts = [p.strip() for p in cleaned.split(" - ") if p.strip()]
        return parts[0], parts[1:]
    return cleaned, []


def extract_social_profile_from_url(url: str) -> dict[str, str] | None:
    """Validate and canonicalize a discovered URL into a real social profile (rejecting posts/reels/login pages)."""
    if not url or not url.startswith(("http://", "https://")):
        return None
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith(("www.", "m.", "mobile.", "id.", "en.", "id-id.")):
        host = host.split(".", 1)[1]
    segments = [unquote(s).strip() for s in parsed.path.split("/") if s.strip()]

    if host == "instagram.com":
        if not segments:
            return None
        seg0 = segments[0].lstrip("@")
        if seg0.lower() in RESERVED_PATHS["instagram"] or len(segments) > 2:
            return None
        if len(segments) == 2 and segments[1].lower() not in ("reels", "tagged", "channel", "feed"):
            return None
        handle = normalize_handle(seg0)
        if len(handle) < 2:
            return None
        return {"platform_id": "instagram", "label": "Instagram", "handle": handle, "url": f"https://www.instagram.com/{handle}/"}

    if host == "tiktok.com":
        if not segments or not segments[0].startswith("@"):
            return None
        handle = normalize_handle(segments[0])
        if len(handle) < 2:
            return None
        return {"platform_id": "tiktok", "label": "TikTok", "handle": handle, "url": f"https://www.tiktok.com/@{handle}"}

    if host == "linkedin.com":
        if len(segments) >= 2 and segments[0].lower() in ("in", "pub"):
            slug = re.sub(r"[^A-Za-z0-9._-]+", "", segments[1])
            if len(slug) < 2:
                return None
            return {"platform_id": "linkedin", "label": "LinkedIn", "handle": slug, "url": f"https://www.linkedin.com/in/{slug}/"}
        return None

    if host in ("facebook.com", "fb.com"):
        if not segments:
            return None
        seg0 = segments[0].lower()
        if seg0 == "profile.php":
            pid = parse_qs(parsed.query).get("id", [""])[0].strip()
            if pid.isdigit():
                return {"platform_id": "facebook", "label": "Facebook", "handle": pid, "url": f"https://www.facebook.com/profile.php?id={pid}"}
            return None
        if seg0 in RESERVED_PATHS["facebook"] or len(segments) > 2:
            return None
        if len(segments) == 2 and segments[1].lower() not in ("about", "photos", "videos"):
            return None
        handle = normalize_handle(segments[0])
        if len(handle) < 3:
            return None
        return {"platform_id": "facebook", "label": "Facebook", "handle": handle, "url": f"https://www.facebook.com/{handle}"}

    if host in ("x.com", "twitter.com"):
        if not segments:
            return None
        seg0 = segments[0].lstrip("@")
        if seg0.lower() in RESERVED_PATHS["twitter"]:
            return None
        if len(segments) >= 2 and segments[1].lower() not in ("status", "with_replies", "media", "likes"):
            return None
        handle = normalize_handle(seg0)
        if len(handle) < 2:
            return None
        return {"platform_id": "twitter", "label": "X / Twitter", "handle": handle, "url": f"https://x.com/{handle}"}

    if host == "youtube.com":
        if not segments:
            return None
        seg0 = segments[0]
        if seg0.startswith("@"):
            handle = normalize_handle(seg0)
            if len(handle) >= 2:
                return {"platform_id": "youtube", "label": "YouTube", "handle": handle, "url": f"https://www.youtube.com/@{handle}"}
        if len(segments) >= 2 and seg0.lower() in ("c", "channel", "user"):
            slug = re.sub(r"[^A-Za-z0-9._-]+", "", segments[1])
            if len(slug) >= 2:
                return {"platform_id": "youtube", "label": "YouTube", "handle": slug, "url": f"https://www.youtube.com/{seg0.lower()}/{slug}"}
        return None

    if host == "github.com":
        if len(segments) != 1:
            return None
        if segments[0].lower() in RESERVED_PATHS["github"]:
            return None
        handle = normalize_handle(segments[0])
        if len(handle) < 2:
            return None
        return {"platform_id": "github", "label": "GitHub", "handle": handle, "url": f"https://github.com/{handle}"}

    if host == "linktr.ee":
        if len(segments) != 1 or segments[0].lower() in RESERVED_PATHS["linktree"]:
            return None
        handle = normalize_handle(segments[0])
        if len(handle) < 2:
            return None
        return {"platform_id": "linktree", "label": "Linktree", "handle": handle, "url": f"https://linktr.ee/{handle}"}

    if host == "threads.net":
        if not segments or not segments[0].startswith("@"):
            return None
        handle = normalize_handle(segments[0])
        if len(handle) < 2:
            return None
        return {"platform_id": "threads", "label": "Threads", "handle": handle, "url": f"https://www.threads.net/@{handle}"}

    if host == "medium.com":
        if not segments or not segments[0].startswith("@"):
            return None
        handle = normalize_handle(segments[0])
        if len(handle) < 2:
            return None
        return {"platform_id": "medium", "label": "Medium", "handle": handle, "url": f"https://medium.com/@{handle}"}

    if host == "bsky.app" and len(segments) >= 2 and segments[0].lower() == "profile":
        handle = normalize_handle(segments[1])
        if len(handle) >= 3:
            return {"platform_id": "bluesky", "label": "Bluesky", "handle": handle, "url": f"https://bsky.app/profile/{handle}"}

    if host == "gitlab.com" and len(segments) == 1 and segments[0].lower() not in RESERVED_PATHS["gitlab"]:
        handle = normalize_handle(segments[0])
        if len(handle) >= 2:
            return {"platform_id": "gitlab", "label": "GitLab", "handle": handle, "url": f"https://gitlab.com/{handle}"}

    if host == "dev.to" and len(segments) == 1 and segments[0].lower() not in RESERVED_PATHS["devto"]:
        handle = normalize_handle(segments[0])
        if len(handle) >= 2:
            return {"platform_id": "devto", "label": "DEV Community", "handle": handle, "url": f"https://dev.to/{handle}"}

    return None


def _handle_matches_token(handle_alpha: str, handle_parts: list[str], token: str) -> bool:
    """Check if a social handle reflects a name token either verbatim, prefix, or consonant skeleton."""
    if not handle_alpha or not token:
        return False
    if token in handle_alpha:
        return True
    skel = consonant_skeleton(token)
    if len(skel) >= 3 and skel in handle_alpha:
        return True
    if len(token) >= 4 and any(part.startswith(token[:4]) or token.startswith(part) for part in handle_parts if len(part) >= 3):
        return True
    return False


def score_person_match(
    target_name: str = "",
    target_username: str = "",
    candidate_title: str = "",
    candidate_url: str = "",
    candidate_bio: str = "",
    context_terms: list[str] | None = None,
    extracted_handle: str = "",
    corroborated_by: str = "",
) -> tuple[int, str, list[str]]:
    """Score how accurately a candidate profile matches the searched person (0-100) with transparent reasons."""
    norm_title = normalize_text_for_match(candidate_title)
    norm_bio = normalize_text_for_match(candidate_bio)
    combined_text = f"{norm_title} {norm_bio}".strip()

    # Immediately reject generic login walls / empty platform shells when not directly corroborated
    if not corroborated_by and (not combined_text or norm_title in GENERIC_WALL_TITLES) and not extracted_handle:
        return 0, "Tidak Relevan", []
    if not corroborated_by and any(marker in norm_title for marker in NOT_FOUND_TITLES):
        return 0, "Tidak Relevan", []

    name_tokens = extract_name_tokens(target_name)
    norm_name = " ".join(name_tokens)
    norm_user = normalize_handle(target_username).lower()

    handle_val = normalize_handle(extracted_handle).lower()
    if not handle_val and candidate_url:
        prof = extract_social_profile_from_url(candidate_url)
        if prof:
            handle_val = prof["handle"].lower()
    handle_alpha = re.sub(r"[^a-z]+", "", handle_val)
    handle_parts = [p for p in re.split(r"[^a-z]+", handle_val) if len(p) >= 2]

    score = 0
    reasons: list[str] = []

    if corroborated_by:
        score += 34
        reasons.append(f"Tertaut langsung dari {corroborated_by}")

    # Evaluate full-name matching (strongest signal for ordinary people whose handles vary)
    if norm_name:
        if len(name_tokens) >= 2:
            if norm_name in combined_text:
                score += 56
                reasons.append("Nama lengkap cocok persis di profil")
            else:
                text_tokens = set(re.findall(r"[a-z0-9]+", combined_text))
                matched_in_text = [t for t in name_tokens if t in text_tokens or (len(t) >= 4 and t in combined_text)]
                matched_in_handle = [t for t in name_tokens if _handle_matches_token(handle_alpha, handle_parts, t)]
                union_matched = set(matched_in_text) | set(matched_in_handle)

                if len(matched_in_text) == len(name_tokens):
                    score += 48
                    reasons.append("Semua kata nama muncul di judul/bio")
                elif len(union_matched) == len(name_tokens):
                    score += 44
                    reasons.append("Kombinasi nama & variasi username cocok penuh")
                elif len(name_tokens) >= 3 and len(matched_in_text) >= 2:
                    score += 38
                    reasons.append(f"{len(matched_in_text)}/{len(name_tokens)} kata nama cocok di profil")
                elif len(name_tokens) >= 3 and len(union_matched) >= 2:
                    score += 32
                    reasons.append(f"{len(union_matched)}/{len(name_tokens)} kata nama cocok di profil & handle")
                elif len(matched_in_text) == 1:
                    # Single token match on a multi-word person name is weak on its own -> keep below threshold
                    score += 14
                elif len(matched_in_handle) == 1:
                    score += 10
        else:
            tok = name_tokens[0]
            norm_raw_target = normalize_text_for_match(target_name)
            text_tokens = set(re.findall(r"[a-z0-9]+", combined_text))
            if norm_raw_target and (norm_raw_target == norm_title or norm_raw_target in norm_title):
                score += 58
                reasons.append("Nama cocok persis di judul profil")
            elif tok in text_tokens:
                score += 46
                reasons.append(f"Nama '{tok}' cocok di profil")
            elif _handle_matches_token(handle_alpha, handle_parts, tok):
                score += 36
                reasons.append(f"Username mengandung variasi '{tok}'")

        # Extra fuzzy similarity bonus between handle and full name (catches @rzky.prtm99 for Rizky Pratama)
        if handle_alpha and len(handle_alpha) >= 4:
            joined_name = "".join(name_tokens)
            joined_skel = "".join(consonant_skeleton(t) for t in name_tokens)
            sim_full = difflib.SequenceMatcher(None, joined_name, handle_alpha).ratio()
            sim_skel = difflib.SequenceMatcher(None, joined_skel, handle_alpha).ratio() if joined_skel else 0.0
            best_sim = max(sim_full, sim_skel)
            if best_sim >= 0.78:
                score += 18
                reasons.append(f"Handle @{handle_val} sangat mirip nama")
            elif best_sim >= 0.62 and score >= 30:
                score += 10
                reasons.append(f"Handle @{handle_val} mirip nama")

    # Evaluate username matching (exact + near-match handles)
    if norm_user:
        user_alpha = re.sub(r"[^a-z0-9]+", "", norm_user)
        cand_alnum = re.sub(r"[^a-z0-9]+", "", handle_val)
        if handle_val == norm_user:
            score += 58
            reasons.append(f"Username @{handle_val} cocok persis")
        elif cand_alnum and cand_alnum == user_alpha:
            score += 50
            reasons.append(f"Variasi tanda baca username (@{handle_val})")
        elif cand_alnum and len(user_alpha) >= 4:
            ratio = difflib.SequenceMatcher(None, user_alpha, cand_alnum).ratio()
            if user_alpha in cand_alnum or cand_alnum in user_alpha or ratio >= 0.75:
                score += 38
                reasons.append(f"Username dekat dengan @{norm_user} (@{handle_val})")
        elif norm_user in combined_text:
            score += 36
            reasons.append(f"Handle @{norm_user} disebut di profil")

    # Context corroboration (city, company, campus, profession)
    ctx_matched: list[str] = []
    for ctx in context_terms or []:
        ctx_tokens = extract_name_tokens(ctx)
        if not ctx_tokens:
            continue
        if any(ct in combined_text or ct in handle_alpha for ct in ctx_tokens):
            ctx_matched.append(ctx.strip())
    if ctx_matched:
        score += min(24, 14 * len(ctx_matched))
        reasons.append(f"Konteks cocok ({', '.join(ctx_matched[:2])})")

    # Penalize bare platform wall title even if handle matched
    if norm_title in GENERIC_WALL_TITLES and not corroborated_by and not norm_bio:
        score = min(score, 25)

    final_score = max(0, min(100, score))
    if final_score >= 75:
        label = "Cocok Kuat"
    elif final_score >= 55:
        label = "Kemungkinan Cocok"
    elif final_score >= 42:
        label = "Perlu Dicek"
    else:
        label = "Tidak Relevan"
    return final_score, label, list(dict.fromkeys(reasons))


def classify_platform_response(
    platform_id: str,
    label: str,
    requested_url: str,
    final_url: str,
    status_code: int,
    html_text: str,
    handle: str,
) -> PlatformHit:
    """Strictly classify a direct platform HTTP response, rejecting soft-404s and login walls."""
    if status_code in (404, 410):
        return PlatformHit(platform_id, label, requested_url, "not_found", handle=handle)
    if status_code in (401, 403, 429, 999):
        return PlatformHit(platform_id, label, final_url or requested_url, "restricted", handle=handle)
    if status_code >= 400 or status_code == 0:
        return PlatformHit(platform_id, label, requested_url, "error", handle=handle)

    final_lower = (final_url or requested_url).lower()
    final_path = urlparse(final_lower).path
    if any(seg in final_path for seg in LOGIN_REDIRECT_SEGMENTS):
        return PlatformHit(platform_id, label, final_url or requested_url, "restricted", handle=handle)

    html_slice = (html_text or "")[:160000]
    soup = BeautifulSoup(html_slice, "html.parser")
    og_title_tag = soup.find("meta", property="og:title")
    title = str(og_title_tag.get("content", "")).strip() if og_title_tag else ""
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)

    desc_tag = soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"})
    bio = str(desc_tag.get("content", "")).strip()[:240] if desc_tag else ""

    norm_title = normalize_text_for_match(title)
    norm_bio = normalize_text_for_match(bio)
    body_sample = normalize_text_for_match(html_slice[:28000])

    if any(marker in norm_title for marker in NOT_FOUND_TITLES):
        return PlatformHit(platform_id, label, requested_url, "not_found", handle=handle)
    if any(marker in body_sample for marker in BODY_NOT_FOUND_MARKERS):
        return PlatformHit(platform_id, label, requested_url, "not_found", handle=handle)

    if not norm_title or norm_title in GENERIC_WALL_TITLES:
        return PlatformHit(platform_id, label, final_url or requested_url, "restricted", title=title[:120], bio=bio, handle=handle)

    # Extra guard for platforms that often serve login shells with HTTP 200
    if platform_id in ("instagram", "tiktok", "linkedin"):
        handle_l = handle.lower()
        has_handle_signal = bool(handle_l and (handle_l in norm_title or handle_l in norm_bio))
        if not has_handle_signal and any(w in norm_title for w in ("login", "sign in", "masuk", "daftar", "instagram", "tiktok", "linkedin")):
            return PlatformHit(platform_id, label, final_url or requested_url, "restricted", title=title[:120], bio=bio, handle=handle)

    return PlatformHit(
        platform_id=platform_id,
        label=label,
        url=final_url or requested_url,
        status="found",
        title=title[:140],
        bio=bio,
        handle=handle,
        discovery_source="probe",
    )


def _decode_bing_redirect(href: str) -> str:
    """Decode Bing /ck/a?...&u=a1<base64> organic result redirects into clean destination URLs."""
    if "bing.com/ck/a" not in href:
        return href
    u_vals = parse_qs(urlparse(href).query).get("u", [])
    if not u_vals:
        return href
    raw_u = u_vals[0]
    if raw_u.startswith("a1"):
        b64_part = raw_u[2:]
        padding = "=" * ((4 - len(b64_part) % 4) % 4)
        try:
            decoded = base64.urlsafe_b64decode((b64_part + padding).encode("ascii")).decode("utf-8", errors="ignore")
            if decoded.startswith(("http://", "https://")):
                return decoded
        except Exception:
            pass
    return href


def parse_ddg_html_results(html: str, limit: int = 8) -> list[dict[str, str]]:
    """Parse DuckDuckGo HTML search page into structured title, URL, and snippet items."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for block in soup.select(".result, .results_links"):
        link = block.select_one("a.result__a, a.result-link")
        if not link or not link.get("href"):
            continue
        href = str(link["href"]).strip()
        if "duckduckgo.com/l/?" in href:
            uddg = parse_qs(urlparse(href).query).get("uddg", [])
            if uddg:
                href = unquote(uddg[0])
        if not href.startswith(("http://", "https://")) or href in seen_urls:
            continue
        seen_urls.add(href)
        snippet_node = block.select_one(".result__snippet, .result-snippet")
        results.append(
            {
                "title": link.get_text(" ", strip=True)[:160],
                "url": href,
                "snippet": snippet_node.get_text(" ", strip=True)[:300] if snippet_node else "",
            }
        )
        if len(results) >= limit:
            break
    return results


def parse_ddg_lite_results(html: str, limit: int = 8) -> list[dict[str, str]]:
    """Parse DuckDuckGo Lite HTML table results as a lightweight fallback."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    links = soup.select("a.result-link")
    snippets = soup.select("td.result-snippet")
    for idx, link in enumerate(links):
        href = str(link.get("href") or "").strip()
        if "duckduckgo.com/l/?" in href:
            uddg = parse_qs(urlparse(href).query).get("uddg", [])
            if uddg:
                href = unquote(uddg[0])
        if not href.startswith(("http://", "https://")) or href in seen_urls:
            continue
        seen_urls.add(href)
        snippet = snippets[idx].get_text(" ", strip=True)[:300] if idx < len(snippets) else ""
        results.append({"title": link.get_text(" ", strip=True)[:160], "url": href, "snippet": snippet})
        if len(results) >= limit:
            break
    return results


def parse_bing_html_results(html: str, limit: int = 8) -> list[dict[str, str]]:
    """Parse Bing web search HTML results (including /ck/a redirect decoding)."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for block in soup.select("li.b_algo"):
        link = block.select_one("h2 a[href]")
        if not link:
            continue
        href = _decode_bing_redirect(str(link["href"]).strip())
        if not href.startswith(("http://", "https://")) or href in seen_urls:
            continue
        seen_urls.add(href)
        snippet_node = block.select_one(".b_caption p, p")
        results.append(
            {
                "title": link.get_text(" ", strip=True)[:160],
                "url": href,
                "snippet": snippet_node.get_text(" ", strip=True)[:300] if snippet_node else "",
            }
        )
        if len(results) >= limit:
            break
    return results


def parse_bing_rss_results(xml_text: str, limit: int = 8) -> list[dict[str, str]]:
    """Parse Bing Search RSS (?format=rss) into clean title, URL, and snippet items."""
    if not xml_text or "<item>" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        raw_link = (node.findtext("link") or "").strip()
        desc = (node.findtext("description") or "").strip()
        link = _decode_bing_redirect(raw_link)
        if not link.startswith(("http://", "https://")) or link in seen_urls:
            continue
        seen_urls.add(link)
        results.append(
            {
                "title": title[:160],
                "url": link,
                "snippet": desc[:300],
            }
        )
        if len(results) >= limit:
            break
    return results


def _decode_yahoo_redirect(href: str) -> str:
    """Decode Yahoo /RU=https%3A%2F%2F.../RK= redirect URLs into clean destination URLs."""
    if "/RU=" not in href:
        return href
    match = re.search(r"/RU=([^/]+)", href)
    if match:
        decoded = unquote(match.group(1)).strip()
        if decoded.startswith(("http://", "https://")):
            return decoded
    return href


def parse_yahoo_html_results(html: str, limit: int = 8) -> list[dict[str, str]]:
    """Parse Yahoo web search HTML results (decoding /RU= redirect wrappers)."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for block in soup.select("div.algo, div.dd.algo, li div.compTitle"):
        link = block.select_one("h3 a[href], a.ac-algo[href], a[href]")
        if not link:
            continue
        href = _decode_yahoo_redirect(str(link.get("href") or "").strip())
        if not href.startswith(("http://", "https://")):
            continue
        host = urlparse(href).netloc.lower()
        if any(skip in host for skip in ("yahoo.com", "bing.com/aclick", "doubleclick.net")):
            continue
        if href in seen_urls:
            continue
        seen_urls.add(href)
        snippet_node = block.select_one(".compText p, .compText, p")
        results.append(
            {
                "title": link.get_text(" ", strip=True)[:160],
                "url": href,
                "snippet": snippet_node.get_text(" ", strip=True)[:300] if snippet_node else "",
            }
        )
        if len(results) >= limit:
            break
    return results


async def search_web_multi(
    client: httpx.AsyncClient,
    query: str,
    limit: int = 8,
    headers: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Query resilient multi-engine web backends (Bing RSS, DuckDuckGo HTML, Yahoo Web, Bing HTML, DDG Lite)."""
    base_headers = headers or {
        "User-Agent": pick_user_agent(True),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    # 1. Bing RSS (fast XML feed, rarely blocked by cookie/JS walls)
    try:
        resp = await client.get(
            "https://www.bing.com/search",
            params={"q": query, "format": "rss", "count": str(limit), "setlang": "id"},
            headers={**base_headers, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
            timeout=6.0,
        )
        if resp.status_code == 200:
            items = parse_bing_rss_results(resp.text, limit=limit)
            if items:
                return items
    except Exception:
        pass

    # 2. DuckDuckGo HTML
    try:
        resp = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query, "kl": "id-id"},
            headers={**base_headers, "Content-Type": "application/x-www-form-urlencoded", "Referer": "https://html.duckduckgo.com/"},
            timeout=6.5,
        )
        if resp.status_code == 200:
            items = parse_ddg_html_results(resp.text, limit=limit)
            if items:
                return items
    except Exception:
        pass

    # 3. Yahoo Web Search fallback (Bing-indexed global + Indonesian web & social profiles)
    try:
        resp = await client.get(
            "https://search.yahoo.com/search",
            params={"p": query, "n": str(limit)},
            headers={**base_headers, "Referer": "https://search.yahoo.com/"},
            timeout=6.5,
        )
        if resp.status_code == 200:
            items = parse_yahoo_html_results(resp.text, limit=limit)
            if items:
                return items
    except Exception:
        pass

    # 4. Bing Web HTML fallback
    try:
        resp = await client.get(
            "https://www.bing.com/search",
            params={"q": query, "count": str(limit), "setlang": "id"},
            headers={**base_headers, "Referer": "https://www.bing.com/"},
            timeout=6.5,
        )
        if resp.status_code == 200:
            items = parse_bing_html_results(resp.text, limit=limit)
            if items:
                return items
    except Exception:
        pass

    # 5. DuckDuckGo Lite fallback
    try:
        resp = await client.post(
            "https://lite.duckduckgo.com/lite/",
            data={"q": query},
            headers={**base_headers, "Content-Type": "application/x-www-form-urlencoded", "Referer": "https://lite.duckduckgo.com/"},
            timeout=6.0,
        )
        if resp.status_code == 200:
            return parse_ddg_lite_results(resp.text, limit=limit)
    except Exception:
        pass

    return []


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


def is_wikidata_human(entity: dict[str, Any]) -> bool:
    """Return True if a Wikidata entity has P31 (instance of) = Q5 (human)."""
    claims = entity.get("claims") or {}
    for stmt in claims.get("P31") or []:
        val = ((stmt.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(val, dict) and val.get("id") == "Q5":
            return True
    return False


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
        {"label": "Instagram (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:instagram.com {focused}')}"},
        {"label": "LinkedIn (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:linkedin.com/in {focused}')}"},
        {"label": "TikTok (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:tiktok.com {focused}')}"},
        {"label": "Facebook (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:facebook.com {focused}')}"},
        {"label": "X / Twitter (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:x.com {focused}')}"},
        {"label": "YouTube (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:youtube.com {focused}')}"},
        {"label": "Threads (Google)", "url": f"https://www.google.com/search?q={quote_plus(f'site:threads.net {focused}')}"},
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
    """Async multi-source person & social profile discovery engine with strict entity verification."""

    def __init__(self, timeout_sec: float = 9.0, rotate_user_agent: bool = True) -> None:
        self.timeout_sec = timeout_sec
        self.rotate_user_agent = rotate_user_agent

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": pick_user_agent(self.rotate_user_agent),
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
        }

    async def _discover_social_via_web(
        self,
        client: httpx.AsyncClient,
        full_name: str,
        username: str,
        context_terms: list[str],
    ) -> tuple[list[PlatformHit], list[dict[str, str]]]:
        """Discover actual social profiles (including non-exact handles like @rzky.prtm99) via indexed web search."""
        clean_name = full_name.strip()
        clean_user = normalize_handle(username)
        ctx_str = " ".join(t.strip() for t in context_terms if t.strip())
        primary_q = f'"{clean_name}"' if clean_name and " " in clean_name else (clean_name or clean_user)
        if not primary_q:
            return [], []

        scoped_queries: list[tuple[str, str]] = []
        if clean_name:
            scoped_queries.extend(
                [
                    ("instagram", f"site:instagram.com {primary_q} {ctx_str}".strip()),
                    ("linkedin", f"site:linkedin.com/in {primary_q} {ctx_str}".strip()),
                    ("tiktok", f"site:tiktok.com {primary_q} {ctx_str}".strip()),
                    ("facebook", f"site:facebook.com {primary_q} {ctx_str}".strip()),
                    ("twitter", f"(site:x.com OR site:twitter.com) {primary_q} {ctx_str}".strip()),
                    ("youtube_other", f"(site:youtube.com OR site:linktr.ee OR site:threads.net OR site:github.com) {primary_q} {ctx_str}".strip()),
                ]
            )
        elif clean_user:
            scoped_queries.extend(
                [
                    ("social_handle", f'"{clean_user}" (site:instagram.com OR site:tiktok.com OR site:x.com OR site:threads.net)'),
                    ("pro_handle", f'"{clean_user}" (site:linkedin.com/in OR site:github.com OR site:linktr.ee OR site:youtube.com)'),
                ]
            )

        batches = await asyncio.gather(
            *(search_web_multi(client, q, limit=6, headers=self._headers()) for _, q in scoped_queries),
            return_exceptions=True,
        )

        discovered_hits: list[PlatformHit] = []
        general_mentions: list[dict[str, str]] = []
        seen_canon: set[str] = set()

        for batch in batches:
            if not isinstance(batch, list):
                continue
            for item in batch:
                url = item.get("url") or ""
                title = item.get("title") or ""
                snippet = item.get("snippet") or ""
                prof = extract_social_profile_from_url(url)
                if prof:
                    canon_url = prof["url"]
                    canon_key = canon_url.rstrip("/").lower()
                    if canon_key in seen_canon:
                        continue
                    score, conf_label, reasons = score_person_match(
                        target_name=clean_name,
                        target_username=clean_user,
                        candidate_title=title,
                        candidate_url=canon_url,
                        candidate_bio=snippet,
                        context_terms=context_terms,
                        extracted_handle=prof["handle"],
                    )
                    if score < 44:
                        continue
                    seen_canon.add(canon_key)
                    discovered_hits.append(
                        PlatformHit(
                            platform_id=prof["platform_id"],
                            label=f"{prof['label']} (@{prof['handle']})",
                            url=canon_url,
                            status="found",
                            title=title[:140],
                            bio=snippet[:240],
                            confidence=score,
                            confidence_label=conf_label,
                            match_reasons=reasons,
                            handle=prof["handle"],
                            discovery_source="web_search",
                        )
                    )
                else:
                    # Keep non-social web mention only if it genuinely matches the target
                    score, _, _ = score_person_match(
                        target_name=clean_name,
                        target_username=clean_user,
                        candidate_title=title,
                        candidate_url=url,
                        candidate_bio=snippet,
                        context_terms=context_terms,
                    )
                    if score >= 50:
                        general_mentions.append(item)

        return discovered_hits, general_mentions[:10]

    async def _search_github_users(
        self,
        client: httpx.AsyncClient,
        query: str,
        context_terms: list[str],
    ) -> tuple[list[dict[str, Any]], list[PlatformHit]]:
        """Search GitHub users and fetch full user profile details to verify real name & cross-links."""
        try:
            resp = await client.get(
                "https://api.github.com/search/users",
                params={"q": query, "per_page": 4},
                headers={"Accept": "application/vnd.github+json", "User-Agent": "LeadDesk-OSINT"},
                timeout=6.0,
            )
            if resp.status_code != 200:
                return [], []
            raw_items = [item for item in (resp.json().get("items") or [])[:4] if item.get("login")]
        except Exception:
            return [], []

        if not raw_items:
            return [], []

        detail_hits = await asyncio.gather(
            *(self._check_github(client, item["login"]) for item in raw_items[:3]),
            return_exceptions=True,
        )

        verified_candidates: list[dict[str, Any]] = []
        verified_hits: list[PlatformHit] = []
        for hit in detail_hits:
            if not isinstance(hit, PlatformHit) or hit.status != "found":
                continue
            profile_bio = " ".join(
                p for p in [hit.bio, hit.extra.get("company", ""), hit.extra.get("location", "")] if p
            )
            score, conf_label, reasons = score_person_match(
                target_name=query,
                target_username="",
                candidate_title=hit.title,
                candidate_url=hit.url,
                candidate_bio=profile_bio,
                context_terms=context_terms,
                extracted_handle=hit.handle,
            )
            if score < 46:
                continue
            hit.confidence = score
            hit.confidence_label = conf_label
            hit.match_reasons = reasons
            hit.discovery_source = "github_api"
            hit.label = f"GitHub (@{hit.handle})"
            verified_hits.append(hit)
            verified_candidates.append(
                {
                    "login": hit.handle,
                    "name": hit.title,
                    "url": hit.url,
                    "avatar_url": hit.extra.get("avatar_url", ""),
                    "confidence": score,
                }
            )
        verified_hits.sort(key=lambda h: -h.confidence)
        return verified_candidates, verified_hits

    async def _search_bluesky(
        self,
        client: httpx.AsyncClient,
        query: str,
        context_terms: list[str],
    ) -> list[PlatformHit]:
        try:
            resp = await client.get(
                "https://public.api.bsky.app/xrpc/app.bsky.actor.searchActors",
                params={"q": query, "limit": 5},
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=5.0,
            )
            if resp.status_code != 200:
                return []
            hits: list[PlatformHit] = []
            for actor in (resp.json().get("actors") or [])[:5]:
                handle = actor.get("handle") or ""
                if not handle or handle == "handle.invalid":
                    continue
                display_name = str(actor.get("displayName") or handle)[:120]
                bio = str(actor.get("description") or "")[:200]
                url = f"https://bsky.app/profile/{handle}"
                score, conf_label, reasons = score_person_match(
                    target_name=query,
                    candidate_title=display_name,
                    candidate_url=url,
                    candidate_bio=bio,
                    context_terms=context_terms,
                    extracted_handle=handle.split(".")[0],
                )
                if score < 48:
                    continue
                hits.append(
                    PlatformHit(
                        platform_id="bluesky",
                        label=f"Bluesky (@{handle})",
                        url=url,
                        status="found",
                        title=display_name,
                        bio=bio,
                        confidence=score,
                        confidence_label=conf_label,
                        match_reasons=reasons,
                        handle=handle,
                        discovery_source="bluesky_api",
                    )
                )
            return hits[:3]
        except Exception:
            return []

    async def _search_stackoverflow(
        self,
        client: httpx.AsyncClient,
        query: str,
        context_terms: list[str],
    ) -> list[PlatformHit]:
        try:
            resp = await client.get(
                "https://api.stackexchange.com/2.3/users",
                params={"order": "desc", "sort": "reputation", "inname": query, "site": "stackoverflow", "pagesize": 4},
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=5.0,
            )
            if resp.status_code != 200:
                return []
            hits: list[PlatformHit] = []
            for user in (resp.json().get("items") or [])[:4]:
                link = user.get("link") or ""
                if not link:
                    continue
                display_name = str(user.get("display_name") or "")
                location = str(user.get("location") or "")
                bio = f"Reputasi {user.get('reputation', 0)}" + (f" | {location}" if location else "")
                score, conf_label, reasons = score_person_match(
                    target_name=query,
                    candidate_title=display_name,
                    candidate_url=link,
                    candidate_bio=location,
                    context_terms=context_terms,
                )
                if score < 48:
                    continue
                hits.append(
                    PlatformHit(
                        platform_id="stackoverflow",
                        label="Stack Overflow",
                        url=link,
                        status="found",
                        title=display_name,
                        bio=bio,
                        confidence=score,
                        confidence_label=conf_label,
                        match_reasons=reasons,
                        discovery_source="stackexchange_api",
                        extra={"blog": normalize_website_url(user.get("website_url"))},
                    )
                )
            return hits[:2]
        except Exception:
            return []

    async def _search_openalex(
        self,
        client: httpx.AsyncClient,
        query: str,
        context_terms: list[str],
    ) -> list[dict[str, Any]]:
        try:
            resp = await client.get(
                "https://api.openalex.org/authors",
                params={"search": query, "per-page": 5},
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=6.0,
            )
            if resp.status_code != 200:
                return []
            out: list[dict[str, Any]] = []
            for author in (resp.json().get("results") or [])[:5]:
                name = str(author.get("display_name") or "")
                insts = [i.get("display_name", "") for i in (author.get("last_known_institutions") or []) if i.get("display_name")]
                inst_str = ", ".join(insts[:2])
                score, _, _ = score_person_match(
                    target_name=query,
                    candidate_title=name,
                    candidate_url=str(author.get("id") or ""),
                    candidate_bio=inst_str,
                    context_terms=context_terms,
                )
                if score < 50:
                    continue
                out.append(
                    {
                        "name": name,
                        "institution": inst_str,
                        "works_count": int(author.get("works_count") or 0),
                        "cited_by_count": int(author.get("cited_by_count") or 0),
                        "orcid": str(author.get("orcid") or ""),
                        "url": str(author.get("id") or ""),
                        "confidence": score,
                    }
                )
            return out[:4]
        except Exception:
            return []

    async def _search_wikidata(
        self,
        client: httpx.AsyncClient,
        query: str,
        context_terms: list[str],
        require_human: bool = True,
    ) -> dict[str, Any]:
        for lang in ("id", "en"):
            try:
                resp = await client.get(
                    "https://www.wikidata.org/w/api.php",
                    params={
                        "action": "wbsearchentities",
                        "search": query,
                        "language": lang,
                        "limit": 3,
                        "format": "json",
                    },
                    headers={"User-Agent": WIKI_USER_AGENT},
                    timeout=5.0,
                )
                if resp.status_code != 200:
                    continue
                hits = resp.json().get("search") or []
                for hit in hits[:3]:
                    qid = hit.get("id")
                    label = hit.get("label") or ""
                    desc = hit.get("description") or ""
                    if not qid:
                        continue
                    score, _, _ = score_person_match(
                        target_name=query,
                        candidate_title=label,
                        candidate_bio=desc,
                        context_terms=context_terms,
                    )
                    if score < 55:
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
                    if require_human and not is_wikidata_human(entity):
                        continue
                    socials = extract_wikidata_socials(entity)
                    return {
                        "id": qid,
                        "label": label or query,
                        "description": desc,
                        "url": f"https://www.wikidata.org/wiki/{qid}",
                        "socials": socials,
                        "confidence": score,
                    }
            except Exception:
                continue
        return {}

    async def _search_google_news(
        self,
        client: httpx.AsyncClient,
        query: str,
        target_name: str,
        context_terms: list[str],
    ) -> list[dict[str, str]]:
        """Fetch Global (EN) + Indonesian Google News RSS feeds and filter strictly for target relevance."""
        async def fetch_edition(hl: str, gl: str, ceid: str) -> list[dict[str, str]]:
            try:
                resp = await client.get(
                    "https://news.google.com/rss/search",
                    params={"q": query, "hl": hl, "gl": gl, "ceid": ceid},
                    headers={"User-Agent": WIKI_USER_AGENT},
                    timeout=6.0,
                )
                if resp.status_code == 200:
                    return parse_google_news_rss(resp.text, limit=8)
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
            if not key or key in seen_titles:
                continue
            score, _, _ = score_person_match(
                target_name=target_name,
                candidate_title=item.get("title", ""),
                candidate_bio=item.get("snippet", ""),
                context_terms=context_terms,
            )
            if score < 46:
                continue
            seen_titles.add(key)
            merged.append(item)
        return merged[:10]

    async def _check_github(self, client: httpx.AsyncClient, handle: str) -> PlatformHit:
        profile_url = f"https://github.com/{handle}"
        try:
            resp = await client.get(
                f"https://api.github.com/users/{handle}",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "LeadDesk-OSINT"},
            )
            if resp.status_code == 404:
                return PlatformHit("github", "GitHub", profile_url, "not_found", handle=handle)
            if resp.status_code == 200:
                data = resp.json()
                login = str(data.get("login") or handle)
                return PlatformHit(
                    platform_id="github",
                    label=f"GitHub (@{login})",
                    url=data.get("html_url") or profile_url,
                    status="found",
                    title=str(data.get("name") or login),
                    bio=str(data.get("bio") or ""),
                    handle=login,
                    discovery_source="github_api",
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
            return PlatformHit("github", "GitHub", profile_url, "restricted", handle=handle)
        except Exception:
            return PlatformHit("github", "GitHub", profile_url, "error", handle=handle)

    async def _check_devto(self, client: httpx.AsyncClient, handle: str) -> PlatformHit:
        profile_url = f"https://dev.to/{handle}"
        try:
            resp = await client.get(f"https://dev.to/api/users/by_username?url={quote_plus(handle)}")
            if resp.status_code == 404:
                return PlatformHit("devto", "DEV Community", profile_url, "not_found", handle=handle)
            if resp.status_code == 200:
                data = resp.json()
                return PlatformHit(
                    platform_id="devto",
                    label=f"DEV Community (@{handle})",
                    url=profile_url,
                    status="found",
                    title=str(data.get("name") or handle),
                    bio=str(data.get("summary") or ""),
                    handle=handle,
                    discovery_source="devto_api",
                    extra={
                        "location": str(data.get("location") or ""),
                        "blog": normalize_website_url(data.get("website_url")),
                    },
                )
            return PlatformHit("devto", "DEV Community", profile_url, "restricted", handle=handle)
        except Exception:
            return PlatformHit("devto", "DEV Community", profile_url, "error", handle=handle)

    async def _check_generic_platform(
        self,
        client: httpx.AsyncClient,
        platform: dict[str, str],
        handle: str,
    ) -> PlatformHit:
        url = platform["url"].format(handle=handle)
        try:
            resp = await client.get(url)
            return classify_platform_response(
                platform_id=platform["id"],
                label=platform["label"],
                requested_url=url,
                final_url=str(resp.url),
                status_code=resp.status_code,
                html_text=resp.text[:160000],
                handle=handle,
            )
        except Exception:
            return PlatformHit(platform["id"], platform["label"], url, "error", handle=handle)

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
        require_human_wikidata: bool = True,
    ) -> dict[str, Any]:
        parsed_name, inline_ctx = parse_person_query_context(full_name)
        clean_name = parsed_name.strip()
        explicit_handle = normalize_handle(username)
        clean_handle = explicit_handle
        clean_email = email.strip().lower()
        clean_domain = normalize_website_url(domain)
        clean_company = company.strip()
        clean_city = city.strip()
        context_terms = [t for t in [clean_company, clean_city, *inline_ctx] if t]

        platforms_by_url: dict[str, PlatformHit] = {}
        gravatar_info: dict[str, Any] | None = None
        team_people: list[dict[str, Any]] = []
        discovered_emails: list[str] = []
        news_articles: list[dict[str, str]] = []
        web_mentions: list[dict[str, str]] = []
        academic_profiles: list[dict[str, Any]] = []
        wikidata_info: dict[str, Any] = {}
        github_candidates: list[dict[str, Any]] = []
        social_links_extra: dict[str, str] = {}

        if is_valid_email_syntax(clean_email):
            discovered_emails.append(clean_email)

        def add_platform(hit: PlatformHit) -> None:
            norm_url = hit.url.rstrip("/").lower()
            existing = platforms_by_url.get(norm_url)
            if existing is None:
                platforms_by_url[norm_url] = hit
                return
            # Upgrade existing entry if new hit has stronger status or higher confidence
            status_rank = {"found": 3, "restricted": 2, "not_found": 1, "error": 0}
            if (status_rank.get(hit.status, 0), hit.confidence) > (
                status_rank.get(existing.status, 0),
                existing.confidence,
            ):
                merged_reasons = list(dict.fromkeys(hit.match_reasons + existing.match_reasons))
                hit.match_reasons = merged_reasons
                platforms_by_url[norm_url] = hit
            elif hit.match_reasons:
                existing.match_reasons = list(dict.fromkeys(existing.match_reasons + hit.match_reasons))

        async with httpx.AsyncClient(
            headers=self._headers(),
            follow_redirects=True,
            timeout=httpx.Timeout(self.timeout_sec),
        ) as client:
            # Stage 1: Multi-source discovery including real indexed social search (handles non-exact IG/TikTok/LinkedIn usernames)
            search_term = clean_name or clean_handle
            if search_term:
                news_q = f'"{search_term}"' if " " in search_term else search_term
                if context_terms:
                    news_q = f"{news_q} {context_terms[0]}"

                web_social_res, gh_res, bsky_hits, so_hits, oa_hits, wd_info, news_hits = await asyncio.gather(
                    self._discover_social_via_web(client, clean_name, explicit_handle, context_terms),
                    self._search_github_users(client, search_term, context_terms),
                    self._search_bluesky(client, search_term, context_terms),
                    self._search_stackoverflow(client, search_term, context_terms),
                    self._search_openalex(client, search_term, context_terms),
                    self._search_wikidata(client, search_term, context_terms, require_human=require_human_wikidata),
                    self._search_google_news(client, news_q, search_term, context_terms),
                    return_exceptions=True,
                )

                if isinstance(web_social_res, tuple):
                    disc_hits, mentions = web_social_res
                    for h in disc_hits:
                        add_platform(h)
                    web_mentions.extend(mentions)

                if isinstance(gh_res, tuple):
                    gh_cands, gh_hits = gh_res
                    github_candidates = gh_cands
                    for h in gh_hits:
                        add_platform(h)
                        if h.extra.get("twitter_username"):
                            tw = h.extra["twitter_username"].lstrip("@")
                            add_platform(
                                PlatformHit(
                                    platform_id="twitter",
                                    label=f"X / Twitter (@{tw})",
                                    url=f"https://x.com/{tw}",
                                    status="found",
                                    title=h.title,
                                    confidence=min(98, h.confidence + 15),
                                    confidence_label="Cocok Kuat",
                                    match_reasons=[f"Tertaut langsung dari GitHub (@{h.handle})"],
                                    handle=tw,
                                    discovery_source="github_crosslink",
                                )
                            )
                        if h.extra.get("email") and is_valid_email_syntax(h.extra["email"]):
                            discovered_emails.append(h.extra["email"])
                        if not clean_company and h.extra.get("company"):
                            clean_company = h.extra["company"].lstrip("@").strip()
                        if not clean_city and h.extra.get("location"):
                            clean_city = h.extra["location"]
                        if not clean_domain and h.extra.get("blog"):
                            clean_domain = h.extra["blog"]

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
                                confidence=95,
                                confidence_label="Cocok Kuat",
                                match_reasons=[f"Akun resmi terverifikasi Wikidata ({wd_info.get('id', '')})"],
                                handle=soc.get("value", ""),
                                discovery_source="wikidata",
                            )
                        )
                if isinstance(news_hits, list):
                    news_articles = news_hits

            # Pick verified discovered handles (from GitHub / web discovery) instead of blindly guessing
            probe_handles: list[str] = []
            if explicit_handle:
                probe_handles.append(explicit_handle)
            else:
                if github_candidates:
                    probe_handles.append(github_candidates[0]["login"])
                for h in sorted(platforms_by_url.values(), key=lambda x: -x.confidence):
                    if h.status == "found" and h.handle and h.platform_id in ("instagram", "tiktok", "twitter", "linktree", "github"):
                        if h.handle.lower() not in {p.lower() for p in probe_handles}:
                            probe_handles.append(h.handle)
                    if len(probe_handles) >= 2:
                        break
                if not probe_handles and clean_name:
                    derived = derive_candidate_handles(clean_name)
                    if derived:
                        probe_handles.append(derived[0])
                if probe_handles:
                    clean_handle = probe_handles[0]

            # Stage 2: Direct cross-platform probes (strictly verified to avoid false positives)
            tasks: list[tuple[str, Any]] = []
            if explicit_handle:
                for plat in HANDLE_PLATFORMS:
                    if plat["id"] == "github":
                        tasks.append(("platform_explicit", self._check_github(client, explicit_handle)))
                    elif plat["id"] == "devto":
                        tasks.append(("platform_explicit", self._check_devto(client, explicit_handle)))
                    else:
                        tasks.append(("platform_explicit", self._check_generic_platform(client, plat, explicit_handle)))
            elif probe_handles:
                # Only probe open/verifiable platforms for inferred handles; closed social walls rely on Stage 1 web discovery
                for cand_handle in probe_handles[:2]:
                    for plat in HANDLE_PLATFORMS:
                        if plat["id"] not in OPEN_PROBE_PLATFORM_IDS:
                            continue
                        if plat["id"] == "github":
                            tasks.append(("platform_inferred", self._check_github(client, cand_handle)))
                        elif plat["id"] == "devto":
                            tasks.append(("platform_inferred", self._check_devto(client, cand_handle)))
                        else:
                            tasks.append(("platform_inferred", self._check_generic_platform(client, plat, cand_handle)))

            if is_valid_email_syntax(clean_email):
                tasks.append(("gravatar", self._check_gravatar(client, clean_email)))

            if clean_domain:
                tasks.append(("team", self._scan_website_team(client, clean_domain)))

            linktree_urls: list[str] = [
                h.url for h in platforms_by_url.values() if h.status == "found" and h.platform_id == "linktree"
            ]

            if tasks:
                results = await asyncio.gather(*(coro for _, coro in tasks), return_exceptions=True)
                for (kind, _), res in zip(tasks, results):
                    if isinstance(res, Exception):
                        continue
                    if kind in ("platform_explicit", "platform_inferred") and isinstance(res, PlatformHit):
                        if res.status == "found":
                            score, conf_label, reasons = score_person_match(
                                target_name=clean_name,
                                target_username=explicit_handle,
                                candidate_title=res.title,
                                candidate_url=res.url,
                                candidate_bio=f"{res.bio} {res.extra.get('company', '')} {res.extra.get('location', '')}".strip(),
                                context_terms=context_terms,
                                extracted_handle=res.handle,
                            )
                            if kind == "platform_inferred" and score < 46:
                                # Reject unrelated account that happened to share an inferred handle
                                continue
                            res.confidence = max(score, 60 if kind == "platform_explicit" else score)
                            res.confidence_label = conf_label if score >= 42 else "Cocok Handle"
                            res.match_reasons = reasons or ([f"Username @{res.handle} ditemukan langsung"] if kind == "platform_explicit" else [])

                            if res.platform_id == "linktree" and res.url not in linktree_urls:
                                linktree_urls.append(res.url)
                            if res.extra.get("twitter_username"):
                                tw = res.extra["twitter_username"].lstrip("@")
                                add_platform(
                                    PlatformHit(
                                        platform_id="twitter",
                                        label=f"X / Twitter (@{tw})",
                                        url=f"https://x.com/{tw}",
                                        status="found",
                                        title=res.title or f"@{tw}",
                                        confidence=min(98, res.confidence + 15),
                                        confidence_label="Cocok Kuat",
                                        match_reasons=[f"Tertaut langsung dari GitHub (@{res.handle})"],
                                        handle=tw,
                                        discovery_source="github_crosslink",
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
                            add_platform(res)
                        elif kind == "platform_explicit":
                            # Keep explicit handle check statuses so the user sees what was checked on tab Profil
                            add_platform(res)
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
                                    confidence=90,
                                    confidence_label="Cocok Kuat",
                                    match_reasons=["Tertaut langsung dari akun Gravatar email target"],
                                    discovery_source="gravatar",
                                )
                            )
                    elif kind == "team" and isinstance(res, list):
                        team_people = res
                        for person in res:
                            if person.get("email"):
                                discovered_emails.append(person["email"])

            # Stage 3: Chain-crawl verified Linktree or personal blog to uncover real linked IG/TikTok/LinkedIn/email
            chain_urls = list(dict.fromkeys([u for u in (*linktree_urls[:1], clean_domain) if u]))[:2]
            if chain_urls:
                enricher = WebsiteEnricher(timeout_sec=6.0)
                chain_results = await asyncio.gather(
                    *(enricher.enrich_url(u, check_mx=False) for u in chain_urls),
                    return_exceptions=True,
                )
                for src_url, cr in zip(chain_urls, chain_results):
                    if isinstance(cr, Exception):
                        continue
                    discovered_emails.extend(cr.emails)
                    if cr.whatsapp_url:
                        social_links_extra["whatsapp_url"] = cr.whatsapp_url
                    src_host = urlparse(src_url).netloc or "Tautan Profil"
                    for label, attr in (
                        ("Instagram", "instagram_url"),
                        ("Facebook", "facebook_url"),
                        ("TikTok", "tiktok_url"),
                        ("LinkedIn", "linkedin_url"),
                    ):
                        val = getattr(cr, attr, "")
                        if val and "linktr.ee" not in val.lower() and "/linktree" not in val.lower():
                            prof = extract_social_profile_from_url(val)
                            canon = prof["url"] if prof else val
                            h_name = prof["handle"] if prof else ""
                            social_links_extra[attr] = canon
                            add_platform(
                                PlatformHit(
                                    platform_id=prof["platform_id"] if prof else attr,
                                    label=f"{label} (@{h_name})" if h_name else f"{label} (Tautan)",
                                    url=canon,
                                    status="found",
                                    title=clean_name or clean_handle,
                                    confidence=92,
                                    confidence_label="Cocok Kuat",
                                    match_reasons=[f"Tertaut langsung dari {src_host}"],
                                    handle=h_name,
                                    discovery_source="chain_crawl",
                                )
                            )

        # Populate primary social shortcuts from highest-confidence verified hits
        found_hits = [h for h in platforms_by_url.values() if h.status == "found"]
        found_hits.sort(key=lambda h: -h.confidence)
        for pid, key in (
            ("instagram", "instagram_url"),
            ("facebook", "facebook_url"),
            ("tiktok", "tiktok_url"),
            ("linkedin", "linkedin_url"),
        ):
            if not social_links_extra.get(key):
                top = next((h for h in found_hits if h.platform_id == pid), None)
                if top:
                    social_links_extra[key] = top.url

        # Sort: verified found hits by highest confidence first, then restricted, not_found, error
        order = {"found": 0, "restricted": 1, "not_found": 2, "error": 3}
        platforms = sorted(
            platforms_by_url.values(),
            key=lambda h: (order.get(h.status, 9), -h.confidence, h.label.lower()),
        )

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

        bio_parts = [hit.bio for hit in found_hits if hit.bio]
        if wikidata_info.get("description"):
            bio_parts.insert(0, str(wikidata_info["description"]))
        if gravatar_info and gravatar_info.get("about"):
            bio_parts.append(gravatar_info["about"])

        top_conf = found_hits[0].confidence if found_hits else 0
        best_handle = explicit_handle or (found_hits[0].handle if found_hits and found_hits[0].handle else clean_handle)

        # Merge news + verified web mentions
        merged_news: list[dict[str, str]] = []
        seen_news_urls: set[str] = set()
        for item in news_articles + web_mentions:
            u = item.get("url") or ""
            if u and u not in seen_news_urls:
                seen_news_urls.add(u)
                merged_news.append(item)

        return {
            "summary": {
                "full_name": clean_name or best_handle or clean_email,
                "username": best_handle,
                "company": clean_company or (academic_profiles[0]["institution"] if academic_profiles else ""),
                "location": clean_city,
                "website_url": clean_domain,
                "bio": bio_parts[0] if bio_parts else "",
                "primary_email": all_emails[0] if all_emails else "",
                "emails": all_emails,
                "email_mx_valid": mx_valid,
                "platforms_found_count": len(found_hits),
                "top_confidence": top_conf,
                "news_count": len(merged_news),
                "academic_count": len(academic_profiles),
                **social_links_extra,
            },
            "platforms": [hit.__dict__ for hit in platforms],
            "github_candidates": github_candidates,
            "academic_profiles": academic_profiles,
            "news_articles": merged_news,
            "wikidata": wikidata_info,
            "gravatar": gravatar_info,
            "email_patterns": email_patterns,
            "website_team": team_people,
            "search_links": build_public_search_links(
                full_name=clean_name,
                username=best_handle,
                company=clean_company,
                city=clean_city,
            ),
        }
