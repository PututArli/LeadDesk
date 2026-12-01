from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import dns.exception
import dns.resolver

EMAIL_REGEX = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$"
)

IGNORED_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "domain.com",
    "email.com",
    "sentry.io",
    "sentry-next.wixpress.com",
    "wixpress.com",
    "w3.org",
    "schema.org",
    "googleapis.com",
}

IGNORED_EMAIL_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".css",
    ".js",
    ".woff",
    ".woff2",
)

ROLE_EMAIL_PRIORITY = (
    "sales@",
    "marketing@",
    "business@",
    "partnership@",
    "hello@",
    "halo@",
    "info@",
    "cs@",
    "admin@",
    "contact@",
    "kontak@",
    "support@",
)

_MX_CACHE: dict[str, bool] = {}


@dataclass(frozen=True)
class PhoneResult:
    raw: str
    normalized: str
    whatsapp_url: str
    is_mobile_id: bool


def normalize_id_phone(raw: str | None) -> PhoneResult:
    """Normalize Indonesian phone numbers into 628xxx format and clickable wa.me URLs."""
    if not raw or not raw.strip():
        return PhoneResult(raw="", normalized="", whatsapp_url="", is_mobile_id=False)

    cleaned = raw.strip()
    digits = re.sub(r"\D+", "", cleaned)
    if not digits:
        return PhoneResult(raw=cleaned, normalized="", whatsapp_url="", is_mobile_id=False)

    # Convert common Indonesian prefixes (08, 6208, +628, 8xx) into canonical 628xxx.
    if digits.startswith("6208"):
        digits = "628" + digits[4:]
    elif digits.startswith("08"):
        digits = "62" + digits[1:]
    elif digits.startswith("8") and 9 <= len(digits) <= 13:
        digits = "62" + digits
    elif digits.startswith("0") and len(digits) >= 8:
        digits = "62" + digits[1:]

    if len(digits) < 9 or len(digits) > 15:
        return PhoneResult(raw=cleaned, normalized="", whatsapp_url="", is_mobile_id=False)

    is_mobile = digits.startswith("628") and 10 <= len(digits) <= 15
    wa_url = f"https://wa.me/{digits}" if is_mobile else ""
    return PhoneResult(
        raw=cleaned,
        normalized=digits,
        whatsapp_url=wa_url,
        is_mobile_id=is_mobile,
    )


def normalize_website_url(raw: str | None) -> str:
    if not raw:
        return ""
    candidate = raw.strip()
    if not candidate:
        return ""
    if not re.match(r"^https?://", candidate, flags=re.IGNORECASE):
        candidate = "https://" + candidate
    parsed = urlparse(candidate)
    if not parsed.netloc or "." not in parsed.netloc:
        return ""
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower().rstrip(".")
    path = parsed.path.rstrip("/")
    return f"{scheme}://{netloc}{path}" if path else f"{scheme}://{netloc}"


def is_valid_email_syntax(email: str | None) -> bool:
    if not email:
        return False
    candidate = email.strip().lower()
    if len(candidate) > 254 or not EMAIL_REGEX.match(candidate):
        return False
    if candidate.endswith(IGNORED_EMAIL_EXTENSIONS):
        return False
    local_part, _, domain = candidate.partition("@")
    if not local_part or local_part.startswith(".") or local_part.endswith(".") or ".." in local_part:
        return False
    if domain in IGNORED_EMAIL_DOMAINS:
        return False
    tld = domain.rsplit(".", 1)[-1]
    if len(tld) < 2 or not tld.isalpha():
        return False
    return True


def prioritize_emails(emails: list[str]) -> list[str]:
    seen: set[str] = set()
    valid: list[str] = []
    for item in emails:
        clean = item.strip().lower().strip(".,;:()<>[]\"'")
        if clean and clean not in seen and is_valid_email_syntax(clean):
            seen.add(clean)
            valid.append(clean)

    def sort_key(addr: str) -> tuple[int, str]:
        for idx, prefix in enumerate(ROLE_EMAIL_PRIORITY):
            if addr.startswith(prefix):
                return (idx, addr)
        return (len(ROLE_EMAIL_PRIORITY), addr)

    return sorted(valid, key=sort_key)


def check_email_mx(email: str, timeout: float = 3.0, use_cache: bool = True) -> bool:
    """Verify that an email's domain advertises at least one DNS MX record."""
    if not is_valid_email_syntax(email):
        return False
    domain = email.strip().lower().split("@", 1)[1]
    if use_cache and domain in _MX_CACHE:
        return _MX_CACHE[domain]

    resolver = dns.resolver.Resolver()
    resolver.timeout = timeout
    resolver.lifetime = timeout
    try:
        answers = resolver.resolve(domain, "MX")
        has_mx = len(answers) > 0
    except (dns.exception.DNSException, OSError):
        has_mx = False

    if use_cache:
        _MX_CACHE[domain] = has_mx
    return has_mx


def clear_mx_cache() -> None:
    _MX_CACHE.clear()


def build_dedupe_key(business_name: str, address: str = "", city: str = "") -> str:
    """Build a stable hash key from normalized name and location for deduplication."""
    norm_name = re.sub(r"[^a-z0-9]+", " ", (business_name or "").lower()).strip()
    norm_addr = re.sub(r"[^a-z0-9]+", " ", (address or "").lower()).strip()
    norm_city = re.sub(r"[^a-z0-9]+", " ", (city or "").lower()).strip()
    payload = f"{norm_name}|{norm_addr or norm_city}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
