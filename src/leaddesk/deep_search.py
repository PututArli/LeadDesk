from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import ssl
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import dns.exception
import dns.resolver
import dns.reversename
import httpx
from bs4 import BeautifulSoup

from leaddesk.enricher import WebsiteEnricher, extract_contacts_from_html
from leaddesk.file_source_engine import (
    CVE_REGEX,
    FILE_EXTENSIONS,
    NATURAL_FILE_TOKEN_REGEX,
    investigate_file_target,
    investigate_source_target,
    parse_github_repo_ref,
    search_crossref_works,
    search_hdx_datasets,
    search_zenodo_records,
)
from leaddesk.people_finder import (
    WIKI_USER_AGENT,
    PeopleFinder,
    build_public_search_links,
    extract_people_from_html,
    generate_corporate_email_candidates,
    normalize_handle,
    parse_ddg_html_results,
    parse_person_query_context,
    score_person_match,
    search_web_multi,
)
from leaddesk.scraper_maps import GoogleMapsScraper, clean_maps_search_query, pick_user_agent
from leaddesk.validator import (
    check_email_mx,
    is_valid_email_syntax,
    normalize_id_phone,
    normalize_website_url,
    prioritize_emails,
)

ID_MOBILE_OPERATORS: dict[str, str] = {
    "62811": "Telkomsel (Halo)",
    "62812": "Telkomsel (Simpati)",
    "62813": "Telkomsel (Simpati)",
    "62821": "Telkomsel (Simpati)",
    "62822": "Telkomsel (Loop)",
    "62823": "Telkomsel (AS)",
    "62851": "Telkomsel / by.U",
    "62852": "Telkomsel (AS)",
    "62853": "Telkomsel (AS)",
    "62814": "Indosat Ooredoo",
    "62815": "Indosat Ooredoo (Mentari)",
    "62816": "Indosat Ooredoo (Matrix)",
    "62855": "Indosat Ooredoo",
    "62856": "Indosat Ooredoo (IM3)",
    "62857": "Indosat Ooredoo (IM3)",
    "62858": "Indosat Ooredoo (Mentari)",
    "62817": "XL Axiata",
    "62818": "XL Axiata",
    "62819": "XL Axiata",
    "62859": "XL Axiata",
    "62877": "XL Axiata",
    "62878": "XL Axiata",
    "62831": "Axis",
    "62832": "Axis",
    "62833": "Axis",
    "62838": "Axis",
    "62895": "Tri (3 Indonesia)",
    "62896": "Tri (3 Indonesia)",
    "62897": "Tri (3 Indonesia)",
    "62898": "Tri (3 Indonesia)",
    "62899": "Tri (3 Indonesia)",
    "62881": "Smartfren",
    "62882": "Smartfren",
    "62883": "Smartfren",
    "62884": "Smartfren",
    "62885": "Smartfren",
    "62886": "Smartfren",
    "62887": "Smartfren",
    "62888": "Smartfren",
    "62889": "Smartfren",
}

ID_AREA_CODES: dict[str, str] = {
    "6221": "Jabodetabek",
    "6222": "Bandung",
    "6224": "Semarang",
    "6231": "Surabaya",
    "6261": "Medan",
    "62274": "Yogyakarta",
    "62361": "Denpasar / Bali",
    "62411": "Makassar",
    "62341": "Malang",
    "62271": "Surakarta / Solo",
    "62711": "Palembang",
    "62751": "Padang",
    "62541": "Samarinda",
    "62542": "Balikpapan",
}

GLOBAL_CALLING_CODES: dict[str, str] = {
    "1": "Amerika Serikat / Kanada (NANP)",
    "7": "Rusia / Kazakhstan",
    "20": "Mesir",
    "27": "Afrika Selatan",
    "30": "Yunani",
    "31": "Belanda",
    "32": "Belgia",
    "33": "Prancis",
    "34": "Spanyol",
    "36": "Hungaria",
    "39": "Italia",
    "40": "Rumania",
    "41": "Swiss",
    "43": "Austria",
    "44": "Inggris Raya (UK)",
    "45": "Denmark",
    "46": "Swedia",
    "47": "Norwegia",
    "48": "Polandia",
    "49": "Jerman",
    "51": "Peru",
    "52": "Meksiko",
    "54": "Argentina",
    "55": "Brasil",
    "56": "Chili",
    "57": "Kolombia",
    "60": "Malaysia",
    "61": "Australia",
    "62": "Indonesia",
    "63": "Filipina",
    "64": "Selandia Baru",
    "65": "Singapura",
    "66": "Thailand",
    "81": "Jepang",
    "82": "Korea Selatan",
    "84": "Vietnam",
    "86": "Tiongkok",
    "90": "Turki",
    "91": "India",
    "92": "Pakistan",
    "94": "Sri Lanka",
    "98": "Iran",
    "212": "Maroko",
    "234": "Nigeria",
    "254": "Kenya",
    "351": "Portugal",
    "353": "Irlandia",
    "358": "Finlandia",
    "380": "Ukraina",
    "420": "Ceko",
    "852": "Hong Kong",
    "880": "Bangladesh",
    "886": "Taiwan",
    "966": "Arab Saudi",
    "971": "Uni Emirat Arab (UAE)",
    "972": "Israel",
    "974": "Qatar",
}

DOMAIN_REGEX = re.compile(
    r"^(?:https?://)?(?:www\.)?([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z]{2,16})+)(?:[/?#].*)?$",
    re.IGNORECASE,
)

TECH_SIGNATURES: list[tuple[str, str, re.Pattern[str]]] = [
    ("WordPress", "CMS", re.compile(r"wp-content|wp-includes|wordpress", re.I)),
    ("Shopify", "E-Commerce", re.compile(r"cdn\.shopify\.com|shopify-section", re.I)),
    ("Next.js", "Framework", re.compile(r"/_next/static|__NEXT_DATA__", re.I)),
    ("Nuxt", "Framework", re.compile(r"/_nuxt/|__NUXT__", re.I)),
    ("React", "Frontend", re.compile(r"react-dom|data-reactroot|__react", re.I)),
    ("Vue.js", "Frontend", re.compile(r"__vue__|vue\.runtime|data-v-[0-9a-f]{6}", re.I)),
    ("Laravel", "Backend", re.compile(r"laravel_session|XSRF-TOKEN", re.I)),
    ("Tailwind CSS", "Styling", re.compile(r"tailwindcss|--tw-ring-", re.I)),
    ("Bootstrap", "Styling", re.compile(r"bootstrap(?:\.min)?\.css|btn-primary", re.I)),
    ("Google Analytics / GTM", "Analytics", re.compile(r"googletagmanager\.com|gtag\(|google-analytics\.com", re.I)),
    ("Meta Pixel", "Marketing", re.compile(r"connect\.facebook\.net|fbq\(", re.I)),
    ("Cloudflare", "CDN / WAF", re.compile(r"cloudflare|cf-ray|__cf_bm", re.I)),
    ("Vercel", "Hosting", re.compile(r"x-vercel-id|vercel", re.I)),
    ("Netlify", "Hosting", re.compile(r"x-nf-request-id|netlify", re.I)),
    ("Wix", "CMS", re.compile(r"static\.wixstatic\.com|wix-thunderbolt", re.I)),
    ("Webflow", "CMS", re.compile(r"webflow\.com|w-webflow-badge", re.I)),
]


def classify_query(query: str, requested_mode: str = "auto") -> str:
    """Classify any user query into domain, email, ip, phone, username, person, file, source, or topic."""
    raw = (query or "").strip()
    if requested_mode in ("domain", "email", "ip", "phone", "username", "person", "file", "source", "topic"):
        return requested_mode
    if not raw:
        return "topic"

    lower = raw.lower()
    if lower.startswith(("person:", "orang:", "profil:")):
        return "person"
    if lower.startswith(
        (
            "local:", "file:", "doc:", "docs:", "pdf:", "xlsx:", "xls:", "docx:", "pptx:",
            "csv:", "zip:", "apk:", "iso:", "shp:", "shapefile:", "gis:", "geojson:",
            "kml:", "kmz:", "gpkg:", "dataset:", "filetype:", "ext:",
        )
    ):
        return "file"
    if lower.startswith(("source:", "code:", "repo:", "github:", "pypi:", "pip:", "npm:", "crate:")):
        return "source"
    if CVE_REGEX.match(raw):
        return "source"
    if parse_github_repo_ref(raw):
        return "source"

    # Local Windows or POSIX path detection (e.g. D:\Codes\new\README.md or ./file.py)
    if re.match(r"^[A-Za-z]:[\\/]", raw) or raw.startswith(("./", "../", ".\\", "..\\", "\\\\")):
        return "file"

    if re.search(r"\b(?:filetype|ext):[a-z0-9]{1,10}\b", raw, re.IGNORECASE):
        return "file"

    # File name with known non-TLD document/source/archive/binary/GIS extension
    ext_match = re.search(r"\.([a-z0-9]{1,8})$", lower)
    if ext_match and ext_match.group(1) in FILE_EXTENSIONS and not lower.startswith(("http://", "https://")):
        return "file"

    # Natural language file / GIS / dataset query (e.g. 'batas desa indonesia shp', 'annual report pdf', 'template surat docs')
    if " " in raw and NATURAL_FILE_TOKEN_REGEX.search(raw) and not lower.startswith(("http://", "https://")):
        return "file"

    if is_valid_email_syntax(raw):
        return "email"

    try:
        ipaddress.ip_address(raw)
        return "ip"
    except ValueError:
        pass

    if raw.startswith("@") and " " not in raw:
        return "username"

    if " " not in raw and DOMAIN_REGEX.match(raw):
        return "domain"

    digits_only = re.sub(r"[\s().+-]+", "", raw)
    if digits_only.isdigit() and 8 <= len(digits_only) <= 15:
        return "phone"

    if " " not in raw and re.match(r"^[A-Za-z0-9._-]{3,39}$", raw):
        return "username"

    return "topic"


def identify_id_phone_meta(raw: str) -> dict[str, Any]:
    """Normalize Indonesian or international E.164 phone and identify country, carrier, or region."""
    stripped = (raw or "").strip()
    digits = re.sub(r"\D+", "", stripped)
    has_intl_prefix = stripped.startswith("+") or stripped.startswith("00")
    intl_digits = digits[2:] if stripped.startswith("00") else digits

    # International non-Indonesian E.164 number (e.g. +1 415..., +44 20..., +65..., +81...)
    if has_intl_prefix and intl_digits and not intl_digits.startswith("62"):
        country = "Internasional (ITU-T E.164)"
        cc_matched = ""
        for cc, cname in sorted(GLOBAL_CALLING_CODES.items(), key=lambda kv: -len(kv[0])):
            if intl_digits.startswith(cc):
                cc_matched = cc
                country = cname
                break
        return {
            "raw": stripped,
            "normalized": intl_digits,
            "international": f"+{intl_digits}",
            "whatsapp_url": f"https://wa.me/{intl_digits}" if 8 <= len(intl_digits) <= 15 else "",
            "is_mobile_id": False,
            "country": country,
            "country_code": f"+{cc_matched}" if cc_matched else "",
            "line_type": "Telepon Internasional",
            "operator_or_region": f"{country} (+{cc_matched})" if cc_matched else country,
        }

    info = normalize_id_phone(raw)
    operator = ""
    line_type = "Tidak diketahui"
    if info.normalized:
        if info.is_mobile_id:
            line_type = "Seluler Indonesia"
            operator = ID_MOBILE_OPERATORS.get(info.normalized[:5], "Operator Seluler Indonesia")
        else:
            for prefix, city in sorted(ID_AREA_CODES.items(), key=lambda kv: -len(kv[0])):
                if info.normalized.startswith(prefix):
                    line_type = "Telepon Kabel / Kantor"
                    operator = f"Kode Wilayah {city}"
                    break
            if not operator and info.normalized.startswith("62"):
                line_type = "Nomor Indonesia"
    return {
        "raw": info.raw or raw,
        "normalized": info.normalized,
        "international": f"+{info.normalized}" if info.normalized else "",
        "whatsapp_url": info.whatsapp_url,
        "is_mobile_id": info.is_mobile_id,
        "country": "Indonesia" if (info.normalized or "").startswith("62") else "Global",
        "country_code": "+62" if (info.normalized or "").startswith("62") else "",
        "line_type": line_type,
        "operator_or_region": operator,
    }


def detect_tech_stack(html: str, headers: dict[str, str]) -> list[dict[str, str]]:
    """Fingerprint frameworks, CMS, CDN, and analytics from response headers and HTML."""
    blob = "\n".join(f"{k}: {v}" for k, v in headers.items()) + "\n" + (html[:120000] if html else "")
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for name, category, pattern in TECH_SIGNATURES:
        if name not in seen and pattern.search(blob):
            seen.add(name)
            found.append({"name": name, "category": category})
    server = headers.get("server") or headers.get("Server")
    if server and server.lower() not in {f["name"].lower() for f in found}:
        found.append({"name": server, "category": "Web Server"})
    powered = headers.get("x-powered-by") or headers.get("X-Powered-By")
    if powered and powered.lower() not in {f["name"].lower() for f in found}:
        found.append({"name": powered, "category": "Runtime"})
    return found


def resolve_dns_records(domain: str, timeout: float = 3.5) -> dict[str, list[str]]:
    """Query public DNS records (A, AAAA, MX, NS, TXT, CNAME) for a domain."""
    records: dict[str, list[str]] = {"A": [], "AAAA": [], "MX": [], "NS": [], "TXT": [], "CNAME": []}
    resolver = dns.resolver.Resolver()
    resolver.timeout = timeout
    resolver.lifetime = timeout
    for rtype in records:
        try:
            answers = resolver.resolve(domain, rtype)
            values = [ans.to_text().strip('"') for ans in answers]
            records[rtype] = values[:12]
        except (dns.exception.DNSException, OSError):
            records[rtype] = []
    return records


def detect_mail_provider(mx_records: list[str]) -> str:
    joined = " ".join(mx_records).lower()
    if not joined:
        return "Tidak ditemukan MX"
    if "google.com" in joined or "googlemail.com" in joined:
        return "Google Workspace"
    if "protection.outlook.com" in joined or "outlook.com" in joined:
        return "Microsoft 365"
    if "zoho." in joined:
        return "Zoho Mail"
    if "cloudflare.net" in joined:
        return "Cloudflare Email Routing"
    if "mailgun.org" in joined:
        return "Mailgun"
    if "amazonses.com" in joined:
        return "Amazon SES"
    if "protonmail.ch" in joined:
        return "Proton Mail"
    return mx_records[0]


def inspect_tls_certificate(hostname: str, timeout: float = 4.0) -> dict[str, Any]:
    """Read public TLS certificate subject, issuer, expiry, and SAN domains."""
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((hostname, 443), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as tls_sock:
                cert = tls_sock.getpeercert() or {}
                subject = dict(x[0] for x in cert.get("subject", ()) if x)
                issuer = dict(x[0] for x in cert.get("issuer", ()) if x)
                sans = [val for kind, val in cert.get("subjectAltName", ()) if kind == "DNS"]
                return {
                    "available": True,
                    "common_name": subject.get("commonName", ""),
                    "issuer": issuer.get("organizationName") or issuer.get("commonName", ""),
                    "not_before": cert.get("notBefore", ""),
                    "not_after": cert.get("notAfter", ""),
                    "san_domains": sans[:20],
                }
    except Exception as exc:
        return {"available": False, "error": str(exc), "san_domains": []}


def is_wikipedia_relevant(
    query: str,
    title: str,
    description: str = "",
    extract: str = "",
    strict_person: bool = False,
) -> bool:
    """Reject unrelated Wikipedia hits when searching ordinary non-famous people or specific queries."""
    if not title:
        return False
    score, _, _ = score_person_match(
        target_name=query,
        candidate_title=title,
        candidate_bio=f"{description} {extract[:240]}",
    )
    return score >= (54 if strict_person else 42)


def extract_page_metadata(html: str, url: str) -> dict[str, Any]:
    if not html:
        return {}
    soup = BeautifulSoup(html[:250000], "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    desc_node = soup.find("meta", attrs={"name": re.compile("^description$", re.I)}) or soup.find(
        "meta", property="og:description"
    )
    gen_node = soup.find("meta", attrs={"name": re.compile("^generator$", re.I)})
    canon_node = soup.find("link", rel=re.compile("canonical", re.I))
    return {
        "title": title[:160],
        "description": str(desc_node.get("content", "")).strip()[:280] if desc_node else "",
        "generator": str(gen_node.get("content", "")).strip()[:100] if gen_node else "",
        "canonical": str(canon_node.get("href", "")).strip() if canon_node else url,
    }


ProgressCallback = Callable[[str, str], Awaitable[None]]


class DeepSearchEngine:
    """Unified root-level public intelligence and enrichment engine for any query."""

    def __init__(self, repo: Any | None = None, timeout_sec: float = 10.0) -> None:
        self.repo = repo
        self.timeout_sec = timeout_sec

    async def _step(self, cb: ProgressCallback | None, stage: str, message: str) -> None:
        if cb is not None:
            await cb(stage, message)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": pick_user_agent(True),
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
        }

    def _search_local_db(self, query: str, detected: str = "topic") -> dict[str, list[dict[str, Any]]]:
        if self.repo is None or not query.strip():
            return {"leads": [], "people": []}
        from leaddesk.database import LeadFilter, serialize_lead, serialize_person

        search_terms = [query.strip()]
        if detected == "phone":
            norm = normalize_id_phone(query).normalized
            if norm and norm not in search_terms:
                search_terms.append(norm)
        elif detected == "username":
            handle = normalize_handle(query)
            if handle and handle not in search_terms:
                search_terms.append(handle)
        elif detected == "domain":
            host = urlparse(normalize_website_url(query)).netloc.lower()
            root = host[4:] if host.startswith("www.") else host
            if root and root not in search_terms:
                search_terms.append(root)

        seen_leads: dict[int, dict[str, Any]] = {}
        seen_people: dict[int, dict[str, Any]] = {}
        for term in search_terms:
            leads, _ = self.repo.query_leads(LeadFilter(search=term, limit=6))
            for item in leads:
                if item.id is not None and item.id not in seen_leads:
                    seen_leads[item.id] = serialize_lead(item)
            people = self.repo.list_people(search=term, limit=6)
            for item in people:
                if item.id is not None and item.id not in seen_people:
                    seen_people[item.id] = serialize_person(item)

        return {
            "leads": list(seen_leads.values())[:6],
            "people": list(seen_people.values())[:6],
        }

    async def investigate(
        self,
        query: str,
        mode: str = "auto",
        on_progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        raw = query.strip()
        detected = classify_query(raw, mode)
        await self._step(on_progress, "classify", f"Target terdeteksi sebagai '{detected}': {raw}")

        local_matches = self._search_local_db(raw, detected=detected)
        if detected == "domain":
            result = await self._investigate_domain(raw, on_progress)
        elif detected == "email":
            result = await self._investigate_email(raw, on_progress)
        elif detected == "ip":
            result = await self._investigate_ip(raw, on_progress)
        elif detected == "phone":
            result = await self._investigate_phone(raw, on_progress)
        elif detected == "username":
            result = await self._investigate_username(raw, on_progress)
        elif detected == "person":
            result = await self._investigate_person(raw, on_progress)
        elif detected == "file":
            result = await investigate_file_target(
                raw, on_progress=on_progress, web_search_fn=self._fetch_web_search, timeout_sec=self.timeout_sec
            )
        elif detected == "source":
            result = await investigate_source_target(raw, on_progress=on_progress, timeout_sec=self.timeout_sec)
        else:
            result = await self._investigate_topic(raw, on_progress)

        result["query"] = raw
        result["detected_type"] = detected
        result["investigated_at"] = datetime.now(timezone.utc).isoformat()
        result["local_matches"] = local_matches
        await self._step(on_progress, "done", "Investigasi mendalam selesai.")
        return result

    async def _fetch_crt_subdomains(self, client: httpx.AsyncClient, domain: str) -> list[str]:
        try:
            resp = await client.get(
                f"https://crt.sh/?q=%25.{quote_plus(domain)}&output=json",
                timeout=6.0,
            )
            if resp.status_code != 200:
                return []
            subs: set[str] = set()
            for entry in resp.json()[:250]:
                for line in str(entry.get("name_value", "")).splitlines():
                    cleaned = line.strip().lower().lstrip("*.")
                    if cleaned.endswith(domain) and cleaned != domain and " " not in cleaned:
                        subs.add(cleaned)
            return sorted(subs)[:40]
        except Exception:
            return []

    async def _fetch_rdap_domain(self, client: httpx.AsyncClient, domain: str) -> dict[str, Any]:
        try:
            resp = await client.get(f"https://rdap.org/domain/{quote_plus(domain)}", timeout=6.0)
            if resp.status_code != 200:
                return {}
            data = resp.json()
            events = {e.get("eventAction"): e.get("eventDate") for e in (data.get("events") or []) if isinstance(e, dict)}
            registrar = ""
            for ent in data.get("entities") or []:
                if "registrar" in (ent.get("roles") or []):
                    vcard = ent.get("vcardArray") or []
                    if len(vcard) > 1 and isinstance(vcard[1], list):
                        for field in vcard[1]:
                            if isinstance(field, list) and len(field) >= 4 and field[0] == "fn":
                                registrar = str(field[3])
            return {
                "handle": str(data.get("ldhName") or domain),
                "registrar": registrar,
                "status": list(data.get("status") or [])[:5],
                "registered_at": str(events.get("registration") or ""),
                "expires_at": str(events.get("expiration") or ""),
            }
        except Exception:
            return {}

    async def _investigate_domain(
        self,
        raw: str,
        on_progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        url = normalize_website_url(raw)
        host = urlparse(url).netloc.lower()
        root_domain = host[4:] if host.startswith("www.") else host

        await self._step(on_progress, "dns_tls", f"Memeriksa DNS (A/MX/TXT/NS) & sertifikat TLS untuk {root_domain}")
        dns_records, tls_info = await asyncio.gather(
            asyncio.to_thread(resolve_dns_records, root_domain),
            asyncio.to_thread(inspect_tls_certificate, host),
        )
        mail_provider = detect_mail_provider(dns_records.get("MX", []))

        await self._step(on_progress, "crawl", f"Menggali halaman web, header HTTP, tech stack, email, medsos & tim di {url}")
        enricher = WebsiteEnricher(timeout_sec=self.timeout_sec)

        http_info: dict[str, Any] = {}
        page_meta: dict[str, Any] = {}
        tech_stack: list[dict[str, str]] = []
        robots_preview = ""
        team_people: list[dict[str, Any]] = []

        async with httpx.AsyncClient(
            headers=self._headers(),
            follow_redirects=True,
            timeout=httpx.Timeout(self.timeout_sec),
        ) as client:
            async def fetch_main():
                try:
                    resp = await client.get(url)
                    hdrs = dict(resp.headers)
                    html = resp.text[:350000]
                    return resp.status_code, str(resp.url), hdrs, html
                except Exception as exc:
                    return 0, url, {}, f"ERROR:{exc}"

            async def fetch_robots():
                try:
                    resp = await client.get(f"https://{host}/robots.txt", timeout=5.0)
                    return resp.text[:600] if resp.status_code == 200 else ""
                except Exception:
                    return ""

            main_res, robots_txt, enrich_res, rdap_info, subdomains = await asyncio.gather(
                fetch_main(),
                fetch_robots(),
                enricher.enrich_url(url, check_mx=True),
                self._fetch_rdap_domain(client, root_domain),
                self._fetch_crt_subdomains(client, root_domain),
            )

            status_code, final_url, hdrs, html = main_res
            robots_preview = robots_txt
            if status_code:
                http_info = {
                    "status_code": status_code,
                    "final_url": final_url,
                    "server": hdrs.get("server", ""),
                    "content_type": hdrs.get("content-type", ""),
                    "security_headers": {
                        "hsts": bool(hdrs.get("strict-transport-security")),
                        "csp": bool(hdrs.get("content-security-policy")),
                        "x_frame_options": hdrs.get("x-frame-options", ""),
                    },
                }
                page_meta = extract_page_metadata(html, final_url)
                tech_stack = detect_tech_stack(html, hdrs)
                team_people = extract_people_from_html(html, final_url)

        await self._step(on_progress, "subdomains", f"Menyusun dossier root domain {root_domain} ({len(subdomains)} subdomain CT)")
        spf_records = [t for t in dns_records.get("TXT", []) if "v=spf1" in t.lower()]
        summary_title = page_meta.get("title") or root_domain
        summary_desc = page_meta.get("description") or f"Investigasi root domain {root_domain} ({mail_provider})."

        return {
            "headline": summary_title,
            "summary": summary_desc,
            "key_facts": [
                {"label": "Domain", "value": root_domain},
                {"label": "HTTP Status", "value": str(http_info.get("status_code") or "Tidak merespons")},
                {"label": "Mail Provider", "value": mail_provider},
                {"label": "TLS Issuer", "value": tls_info.get("issuer") or "Tidak tersedia"},
                {"label": "Registrar", "value": rdap_info.get("registrar") or "-"},
                {"label": "Subdomain CT", "value": str(len(subdomains))},
            ],
            "technical": {
                "dns": dns_records,
                "spf": spf_records,
                "tls": tls_info,
                "http": http_info,
                "tech_stack": tech_stack,
                "rdap": rdap_info,
                "subdomains": subdomains,
                "robots_txt": robots_preview,
                "page_meta": page_meta,
            },
            "contacts": {
                "emails": enrich_res.emails,
                "primary_email": enrich_res.primary_email,
                "email_mx_valid": enrich_res.email_mx_valid,
                "whatsapp_url": enrich_res.whatsapp_url,
                "website_url": enrich_res.url,
                "instagram_url": enrich_res.instagram_url,
                "facebook_url": enrich_res.facebook_url,
                "tiktok_url": enrich_res.tiktok_url,
                "linkedin_url": enrich_res.linkedin_url,
                "pages_checked": enrich_res.pages_checked,
            },
            "people": team_people,
            "platforms": [],
            "web_results": [],
            "search_links": [
                {"label": "Google Site Index", "url": f"https://www.google.com/search?q=site:{quote_plus(root_domain)}"},
                {"label": "Dokumen PDF di Domain", "url": f"https://www.google.com/search?q=site:{quote_plus(root_domain)}+filetype:pdf"},
                {"label": "Wayback Machine", "url": f"https://web.archive.org/web/*/{quote_plus(root_domain)}"},
                {"label": "crt.sh Certificates", "url": f"https://crt.sh/?q=%25.{quote_plus(root_domain)}"},
            ],
        }

    async def _investigate_email(
        self,
        raw: str,
        on_progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        email = raw.strip().lower()
        local_part, _, domain = email.partition("@")
        await self._step(on_progress, "email_profile", f"Memeriksa Gravatar, MX record, dan profil publik untuk {email}")

        finder = PeopleFinder()
        people_res, domain_res = await asyncio.gather(
            finder.lookup(email=email, username=local_part, domain=domain, check_mx=True),
            self._investigate_domain(domain, on_progress=None),
        )
        summary = people_res.get("summary") or {}
        mx_ok = summary.get("email_mx_valid")
        emails = prioritize_emails([email] + (domain_res["contacts"].get("emails") or []))

        return {
            "headline": summary.get("full_name") or email,
            "summary": summary.get("bio") or f"Analisis mendalam email {email} beserta infrastruktur domain {domain}.",
            "key_facts": [
                {"label": "Email", "value": email},
                {"label": "Validasi MX", "value": "Valid (MX ditemukan)" if mx_ok else "Tidak ditemukan MX"},
                {"label": "Domain", "value": domain},
                {"label": "Mail Provider", "value": detect_mail_provider(domain_res["technical"]["dns"].get("MX", []))},
                {"label": "Gravatar", "value": "Ditemukan" if people_res.get("gravatar") else "Tidak terdaftar"},
                {"label": "Handle Ditemukan", "value": str(summary.get("platforms_found_count", 0))},
            ],
            "technical": domain_res["technical"],
            "contacts": {
                **domain_res["contacts"],
                "emails": emails,
                "primary_email": email,
                "email_mx_valid": mx_ok,
            },
            "people": domain_res.get("people") or [],
            "platforms": people_res.get("platforms") or [],
            "gravatar": people_res.get("gravatar"),
            "web_results": [],
            "search_links": [
                {"label": "Cari Email di Google", "url": f"https://www.google.com/search?q={quote_plus(f'\"{email}\"')}"},
                {"label": "Cari di GitHub", "url": f"https://github.com/search?q={quote_plus(email)}"},
                *domain_res.get("search_links", []),
            ],
        }

    async def _investigate_ip(
        self,
        raw: str,
        on_progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        ip_obj = ipaddress.ip_address(raw)
        await self._step(on_progress, "ip_rdap", f"Memeriksa Reverse DNS (PTR), RDAP ASN, dan geolokasi jaringan untuk {raw}")

        def lookup_ptr() -> str:
            try:
                rev = dns.reversename.from_address(raw)
                res = dns.resolver.Resolver()
                res.timeout = 3.0
                res.lifetime = 3.0
                ans = res.resolve(rev, "PTR")
                return ans[0].to_text().rstrip(".") if ans else ""
            except Exception:
                return ""

        rdap_data: dict[str, Any] = {}
        geo_data: dict[str, Any] = {}
        ptr_host = await asyncio.to_thread(lookup_ptr)

        if ip_obj.is_global:
            async with httpx.AsyncClient(headers=self._headers(), timeout=6.0) as client:
                async def get_rdap():
                    try:
                        r = await client.get(f"https://rdap.org/ip/{raw}")
                        return r.json() if r.status_code == 200 else {}
                    except Exception:
                        return {}

                async def get_geo():
                    try:
                        r = await client.get(f"https://ipwho.is/{raw}")
                        return r.json() if r.status_code == 200 else {}
                    except Exception:
                        return {}

                rdap_data, geo_data = await asyncio.gather(get_rdap(), get_geo())

        org_name = str(
            (geo_data.get("connection") or {}).get("org")
            or (geo_data.get("connection") or {}).get("isp")
            or rdap_data.get("name")
            or "-"
        )
        asn = str((geo_data.get("connection") or {}).get("asn") or "")
        location = ", ".join(p for p in [geo_data.get("city"), geo_data.get("region"), geo_data.get("country")] if p)

        return {
            "headline": f"IP {raw}" + (f" ({ptr_host})" if ptr_host else ""),
            "summary": f"IPv{ip_obj.version} {'Publik (Global)' if ip_obj.is_global else 'Privat / Lokal'} milik {org_name}.",
            "key_facts": [
                {"label": "Alamat IP", "value": raw},
                {"label": "Versi & Scope", "value": f"IPv{ip_obj.version} / {'Publik' if ip_obj.is_global else 'Privat'}"},
                {"label": "Reverse DNS (PTR)", "value": ptr_host or "-"},
                {"label": "Organisasi / ISP", "value": org_name},
                {"label": "ASN", "value": f"AS{asn}" if asn else "-"},
                {"label": "Lokasi Jaringan", "value": location or "-"},
            ],
            "technical": {
                "ip_info": {
                    "version": ip_obj.version,
                    "is_global": ip_obj.is_global,
                    "is_private": ip_obj.is_private,
                    "ptr": ptr_host,
                    "cidr": str(rdap_data.get("handle") or ""),
                    "network_name": str(rdap_data.get("name") or ""),
                    "country": str(geo_data.get("country") or rdap_data.get("country") or ""),
                    "asn": asn,
                    "isp": org_name,
                }
            },
            "contacts": {},
            "people": [],
            "platforms": [],
            "web_results": [],
            "search_links": [
                {"label": "BGPView / ASN", "url": f"https://bgp.he.net/ip/{quote_plus(raw)}"},
                {"label": "Shodan Public View", "url": f"https://www.shodan.io/host/{quote_plus(raw)}"},
                {"label": "AbuseIPDB", "url": f"https://www.abuseipdb.com/check/{quote_plus(raw)}"},
            ],
        }

    async def _investigate_phone(
        self,
        raw: str,
        on_progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        await self._step(on_progress, "phone_parse", f"Menormalisasi format telepon Indonesia dan mendeteksi operator/wilayah untuk {raw}")
        meta = identify_id_phone_meta(raw)
        num = meta["normalized"] or raw
        local_format = "0" + num[2:] if num.startswith("62") else num
        intl_format = meta["international"] or raw

        return {
            "headline": meta["international"] or raw,
            "summary": f"{meta['line_type']}: {meta['operator_or_region'] or 'Format tervalidasi'}.",
            "key_facts": [
                {"label": "Format Kanonik", "value": meta["normalized"] or "-"},
                {"label": "Internasional", "value": meta["international"] or "-"},
                {"label": "Format Lokal", "value": local_format},
                {"label": "Jenis Nomor", "value": meta["line_type"]},
                {"label": "Operator / Wilayah", "value": meta["operator_or_region"] or "-"},
                {"label": "WhatsApp", "value": "Siap klik" if meta["whatsapp_url"] else "Bukan nomor seluler WA"},
            ],
            "technical": {"phone": meta},
            "contacts": {
                "whatsapp_url": meta["whatsapp_url"],
                "phone_normalized": meta["normalized"],
            },
            "people": [],
            "platforms": [],
            "web_results": [],
            "search_links": [
                {"label": "Cari di Google (08xx)", "url": f"https://www.google.com/search?q={quote_plus(f'\"{local_format}\"')}"},
                {"label": "Cari di Google (+62)", "url": f"https://www.google.com/search?q={quote_plus(f'\"{intl_format}\"')}"},
                {"label": "Cari di Google Maps", "url": f"https://www.google.com/maps/search/{quote_plus(local_format)}"},
            ],
        }

    async def _investigate_username(
        self,
        raw: str,
        on_progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        handle = normalize_handle(raw)
        await self._step(
            on_progress,
            "username_scan",
            f"Memindai @{handle} dan variasi username dekatnya lintas platform publik & indeks web...",
        )
        finder = PeopleFinder(timeout_sec=self.timeout_sec)
        people_res = await finder.lookup(username=handle, check_mx=True)
        summary = people_res.get("summary") or {}
        all_platforms = people_res.get("platforms") or []
        verified_platforms = [p for p in all_platforms if p.get("status") == "found"]

        blog_url = summary.get("website_url") or ""
        contacts: dict[str, Any] = {
            "emails": summary.get("emails") or [],
            "primary_email": summary.get("primary_email") or "",
            "email_mx_valid": summary.get("email_mx_valid"),
            "website_url": blog_url,
            "whatsapp_url": summary.get("whatsapp_url") or "",
            "instagram_url": summary.get("instagram_url") or "",
            "facebook_url": summary.get("facebook_url") or "",
            "tiktok_url": summary.get("tiktok_url") or "",
            "linkedin_url": summary.get("linkedin_url") or "",
        }
        tech_extra: dict[str, Any] = {
            "platforms_checked_count": len(all_platforms),
        }
        if blog_url:
            await self._step(on_progress, "blog_chain", f"Menemukan website pribadi ({blog_url}), memperkaya kontak & stack...")
            enrich_res = await WebsiteEnricher(timeout_sec=7.0).enrich_url(blog_url, check_mx=True)
            contacts["emails"] = prioritize_emails(contacts["emails"] + enrich_res.emails)
            contacts["primary_email"] = contacts["emails"][0] if contacts["emails"] else ""
            contacts["whatsapp_url"] = contacts["whatsapp_url"] or enrich_res.whatsapp_url
            contacts["instagram_url"] = contacts["instagram_url"] or enrich_res.instagram_url
            contacts["linkedin_url"] = contacts["linkedin_url"] or enrich_res.linkedin_url
            tech_extra["linked_website_pages"] = enrich_res.pages_checked

        top_conf = int(summary.get("top_confidence") or 0)
        summary_text = summary.get("bio") or (
            f"Ditemukan {len(verified_platforms)} profil publik terverifikasi untuk @{handle}."
            if verified_platforms
            else f"Belum ditemukan profil publik terverifikasi untuk @{handle}. Coba tambahkan nama lengkap atau gunakan tautan pencarian di tab Sumber & Tautan."
        )

        return {
            "headline": summary.get("full_name") or f"@{handle}",
            "summary": summary_text,
            "key_facts": [
                {"label": "Handle", "value": f"@{handle}"},
                {"label": "Nama Terdeteksi", "value": summary.get("full_name") or "-"},
                {"label": "Akun Terverifikasi", "value": str(len(verified_platforms))},
                {"label": "Skor Kecocokan Tertinggi", "value": f"{top_conf}%" if top_conf else "-"},
                {"label": "Perusahaan / Lokasi", "value": " / ".join(x for x in (summary.get("company"), summary.get("location")) if x) or "-"},
                {"label": "Website / Blog", "value": blog_url or "-"},
            ],
            "technical": tech_extra,
            "contacts": contacts,
            "people": [],
            "platforms": verified_platforms,
            "web_results": people_res.get("news_articles") or [],
            "search_links": people_res.get("search_links") or [],
        }

    async def _fetch_wikipedia(
        self,
        client: httpx.AsyncClient,
        query: str,
        strict_person: bool = False,
    ) -> dict[str, Any]:
        wiki_headers = {"User-Agent": WIKI_USER_AGENT, "Accept": "application/json"}

        async def fetch_lang(lang: str) -> dict[str, Any]:
            try:
                search = await client.get(
                    f"https://{lang}.wikipedia.org/w/api.php",
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": query,
                        "srlimit": 2,
                        "format": "json",
                    },
                    headers=wiki_headers,
                    timeout=5.0,
                )
                if search.status_code != 200:
                    return {}
                hits = (search.json().get("query") or {}).get("search") or []
                for hit in hits[:2]:
                    title = hit.get("title") or ""
                    if not title:
                        continue
                    summary_resp = await client.get(
                        f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote_plus(title.replace(' ', '_'))}",
                        headers=wiki_headers,
                        timeout=5.0,
                    )
                    if summary_resp.status_code != 200:
                        continue
                    s = summary_resp.json()
                    extract = s.get("extract") or ""
                    desc = s.get("description") or ""
                    resolved_title = s.get("title", title)
                    if extract and is_wikipedia_relevant(
                        query=query,
                        title=resolved_title,
                        description=desc,
                        extract=extract,
                        strict_person=strict_person,
                    ):
                        return {
                            "lang": lang.upper(),
                            "title": resolved_title,
                            "description": desc,
                            "extract": extract,
                            "url": ((s.get("content_urls") or {}).get("desktop") or {}).get("page", ""),
                        }
            except Exception:
                pass
            return {}

        id_res, en_res = await asyncio.gather(fetch_lang("id"), fetch_lang("en"))
        candidates = [x for x in (id_res, en_res) if x]
        if not candidates:
            return {}
        primary = max(candidates, key=lambda item: len(item.get("extract", "")))
        primary["alternate_urls"] = [{"lang": c["lang"], "title": c["title"], "url": c["url"]} for c in candidates if c.get("url")]
        return primary

    async def _fetch_web_search(self, client: httpx.AsyncClient, query: str) -> list[dict[str, str]]:
        return await search_web_multi(client, query, limit=8, headers=self._headers())

    async def _investigate_person(
        self,
        raw: str,
        on_progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        clean_name, extra_ctx = parse_person_query_context(raw)
        clean_name = clean_name or raw
        city_ctx = extra_ctx[0] if len(extra_ctx) >= 1 else ""
        company_ctx = extra_ctx[1] if len(extra_ctx) >= 2 else ""

        await self._step(
            on_progress,
            "person_osint",
            f"Mencari & memverifikasi identitas '{clean_name}' lintas Instagram, LinkedIn, TikTok, Facebook, X, YouTube, GitHub, Bluesky, OpenAlex & indeks web...",
        )
        finder = PeopleFinder(timeout_sec=self.timeout_sec)
        web_q = f'"{clean_name}"' + (f" {' '.join(extra_ctx)}" if extra_ctx else "")
        async with httpx.AsyncClient(
            headers=self._headers(),
            follow_redirects=True,
            timeout=httpx.Timeout(self.timeout_sec),
        ) as client:
            people_res, wiki, raw_web = await asyncio.gather(
                finder.lookup(
                    full_name=clean_name,
                    city=city_ctx,
                    company=company_ctx,
                    check_mx=True,
                    require_human_wikidata=True,
                ),
                self._fetch_wikipedia(client, clean_name, strict_person=True),
                self._fetch_web_search(client, web_q),
            )

        summary = people_res.get("summary") or {}
        verified_platforms = [p for p in (people_res.get("platforms") or []) if p.get("status") == "found"]
        news = list(people_res.get("news_articles") or [])
        academics = people_res.get("academic_profiles") or []
        wikidata = people_res.get("wikidata") or {}
        found_count = len(verified_platforms)
        top_conf = int(summary.get("top_confidence") or 0)

        # Keep only web results that genuinely match this person's name/context
        seen_urls = {item.get("url", "") for item in news}
        for item in raw_web:
            u = item.get("url") or ""
            if not u or u in seen_urls:
                continue
            sc, _, _ = score_person_match(
                target_name=clean_name,
                candidate_title=item.get("title", ""),
                candidate_url=u,
                candidate_bio=item.get("snippet", ""),
                context_terms=extra_ctx,
            )
            if sc >= 48:
                seen_urls.add(u)
                news.append(item)

        headline = summary.get("full_name") or wiki.get("title") or clean_name
        if found_count > 0 or wiki or news or academics:
            summary_text = (
                wiki.get("extract")
                or summary.get("bio")
                or f"Ditemukan {found_count} akun terverifikasi (skor tertinggi {top_conf}%), {len(news)} rujukan web/berita, dan {len(academics)} profil akademik untuk '{clean_name}'."
            )
        else:
            summary_text = (
                f"Belum ditemukan akun publik terverifikasi yang cocok akurat untuk '{clean_name}'. "
                "Tips: tambahkan kota, kampus, atau instansi setelah koma (misal: 'Nama Lengkap, Bandung') atau gunakan tautan pencarian terarah di tab Sumber & Tautan."
            )

        return {
            "headline": headline,
            "summary": summary_text,
            "key_facts": [
                {"label": "Nama Target", "value": clean_name + (f" ({', '.join(extra_ctx)})" if extra_ctx else "")},
                {"label": "Handle Terdekat", "value": f"@{summary['username']}" if summary.get("username") else "-"},
                {"label": "Akun Terverifikasi", "value": str(found_count)},
                {"label": "Skor Kecocokan Tertinggi", "value": f"{top_conf}%" if top_conf else "Belum cocok"},
                {"label": "Rujukan Web & Berita", "value": str(len(news))},
                {"label": "Profil Akademik", "value": str(len(academics))},
            ],
            "technical": {
                "wikipedia": wiki,
                "wikidata": wikidata,
                "academic_profiles": academics,
                "github_candidates": people_res.get("github_candidates") or [],
            },
            "contacts": {
                "emails": summary.get("emails") or [],
                "primary_email": summary.get("primary_email") or "",
                "email_mx_valid": summary.get("email_mx_valid"),
                "whatsapp_url": summary.get("whatsapp_url") or "",
                "website_url": summary.get("website_url") or "",
                "instagram_url": summary.get("instagram_url") or "",
                "facebook_url": summary.get("facebook_url") or "",
                "tiktok_url": summary.get("tiktok_url") or "",
                "linkedin_url": summary.get("linkedin_url") or "",
            },
            "people": people_res.get("website_team") or [],
            "platforms": verified_platforms,
            "web_results": news,
            "search_links": people_res.get("search_links") or build_public_search_links(
                full_name=clean_name, company=company_ctx, city=city_ctx
            ),
            "maps_escalation_hint": clean_name,
        }

    async def _fetch_osm_places(self, client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
        """Query OpenStreetMap Nominatim as a lightweight fallback place directory."""
        try:
            resp = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": query, "format": "jsonv2", "limit": 3, "addressdetails": 1},
                headers={"User-Agent": WIKI_USER_AGENT, "Accept": "application/json"},
                timeout=5.0,
            )
            if resp.status_code != 200:
                return []
            out: list[dict[str, Any]] = []
            for item in (resp.json() or [])[:3]:
                name = str(item.get("name") or item.get("display_name") or "").strip()
                if not name:
                    continue
                lat = item.get("lat") or ""
                lon = item.get("lon") or ""
                out.append(
                    {
                        "business_name": name[:140],
                        "category": str(item.get("type") or item.get("category") or "Lokasi").replace("_", " ").title(),
                        "address": str(item.get("display_name") or "")[:240],
                        "rating": None,
                        "review_count": 0,
                        "phone_normalized": "",
                        "whatsapp_url": "",
                        "website_url": "",
                        "maps_url": f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}" if lat and lon else "",
                        "source": "OpenStreetMap",
                    }
                )
            return out
        except Exception:
            return []

    async def _investigate_topic(
        self,
        raw: str,
        on_progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        clean_target, extra_ctx = parse_person_query_context(raw)
        clean_target = clean_target or raw
        # Split slash aliases like 'Indonesia Trans Network / ITN' so primary query stays sharp
        alias_parts = [p.strip() for p in re.split(r"\s*/\s*", clean_target) if p.strip()]
        primary_q = alias_parts[0] if alias_parts else clean_target
        web_search_q = clean_maps_search_query(raw)
        city_ctx = extra_ctx[0] if len(extra_ctx) >= 1 else ""
        company_ctx = extra_ctx[1] if len(extra_ctx) >= 2 else ""

        await self._step(
            on_progress,
            "multi_source",
            f"Mencari '{primary_q}' di Web (Bing RSS/Yahoo/DDG), Google Maps, OpenStreetMap, Wikipedia, berita, dataset & profil sosial...",
        )
        finder = PeopleFinder(timeout_sec=self.timeout_sec)
        maps_scraper = GoogleMapsScraper()

        async with httpx.AsyncClient(
            headers=self._headers(),
            follow_redirects=True,
            timeout=httpx.Timeout(self.timeout_sec),
        ) as client:
            wiki, web_results_primary, web_results_full, maps_places, osm_places, people_res, hdx_files, zenodo_files, crossref_docs = await asyncio.gather(
                self._fetch_wikipedia(client, primary_q, strict_person=False),
                self._fetch_web_search(client, primary_q),
                self._fetch_web_search(client, web_search_q) if web_search_q.lower() != primary_q.lower() else asyncio.sleep(0, result=[]),
                maps_scraper.quick_search(primary_q, limit=3, timeout_sec=14.0),
                self._fetch_osm_places(client, primary_q),
                finder.lookup(
                    full_name=primary_q,
                    city=city_ctx,
                    company=company_ctx,
                    check_mx=False,
                    require_human_wikidata=False,
                ),
                search_hdx_datasets(client, primary_q, rows=4),
                search_zenodo_records(client, primary_q, size=4),
                search_crossref_works(client, primary_q, rows=4),
                return_exceptions=True,
            )

        wiki = wiki if isinstance(wiki, dict) else {}
        web_results_primary = web_results_primary if isinstance(web_results_primary, list) else []
        web_results_full = web_results_full if isinstance(web_results_full, list) else []
        maps_places = maps_places if isinstance(maps_places, list) else []
        osm_places = osm_places if isinstance(osm_places, list) else []
        people_res = people_res if isinstance(people_res, dict) else {}
        hdx_files = hdx_files if isinstance(hdx_files, list) else []
        zenodo_files = zenodo_files if isinstance(zenodo_files, list) else []
        crossref_docs = crossref_docs if isinstance(crossref_docs, list) else []

        web_results: list[dict[str, str]] = []
        seen_web: set[str] = set()
        for item in web_results_primary + web_results_full:
            u = item.get("url") or ""
            if u and u not in seen_web:
                seen_web.add(u)
                web_results.append(item)

        places_found: list[dict[str, Any]] = list(maps_places)
        if not places_found and osm_places:
            places_found = list(osm_places)

        summary_p = people_res.get("summary") or {}
        news = people_res.get("news_articles") or []
        academics = people_res.get("academic_profiles") or []
        wikidata = people_res.get("wikidata") or {}
        platforms = [
            p for p in (people_res.get("platforms") or [])
            if p.get("status") == "found" and int(p.get("confidence") or 0) >= 48
        ]
        direct_files = list(hdx_files) + list(zenodo_files)

        # Combine web search + Google News + Crossref publications cleanly
        merged_web: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for item in list(web_results) + list(news) + list(crossref_docs):
            u = item.get("url") or ""
            if u and u not in seen_urls:
                seen_urls.add(u)
                merged_web.append(item)

        # Prioritize official business website discovered on Google Maps, then top organic web results
        crawl_targets: list[str] = []
        for place in places_found:
            pw = place.get("website_url") or ""
            if pw and pw not in crawl_targets:
                crawl_targets.append(pw)
        for r in web_results:
            u = r["url"]
            if not any(skip in u.lower() for skip in ("wikipedia.org", "youtube.com", "facebook.com", "instagram.com", "tiktok.com", "linkedin.com")):
                if u not in crawl_targets:
                    crawl_targets.append(u)
        if summary_p.get("website_url") and summary_p["website_url"] not in crawl_targets:
            crawl_targets.append(summary_p["website_url"])
        crawl_targets = crawl_targets[:2]

        all_emails: list[str] = list(summary_p.get("emails") or [])
        wa_url = summary_p.get("whatsapp_url") or next((p.get("whatsapp_url") for p in places_found if p.get("whatsapp_url")), "")
        phone_norm = next((p.get("phone_normalized") for p in places_found if p.get("phone_normalized")), "")
        socials: dict[str, str] = {
            "instagram_url": summary_p.get("instagram_url") or "",
            "facebook_url": summary_p.get("facebook_url") or "",
            "tiktok_url": summary_p.get("tiktok_url") or "",
            "linkedin_url": summary_p.get("linkedin_url") or "",
        }
        people: list[dict[str, Any]] = list(people_res.get("website_team") or [])
        pages_checked: list[str] = []
        primary_site = (
            next((p.get("website_url") for p in places_found if p.get("website_url")), "")
            or summary_p.get("website_url")
            or (crawl_targets[0] if crawl_targets else "")
        )

        if crawl_targets:
            await self._step(on_progress, "deep_crawl", f"Mengambil kontak, email & medsos dari {len(crawl_targets)} situs web teratas...")
            enricher = WebsiteEnricher(timeout_sec=7.0)
            enrich_results = await asyncio.gather(
                *(enricher.enrich_url(u, check_mx=False) for u in crawl_targets),
                return_exceptions=True,
            )
            for item in enrich_results:
                if isinstance(item, Exception):
                    continue
                all_emails.extend(item.emails)
                wa_url = wa_url or item.whatsapp_url
                pages_checked.extend(item.pages_checked)
                for key in socials:
                    socials[key] = socials[key] or getattr(item, key, "")

            async with httpx.AsyncClient(headers=self._headers(), follow_redirects=True, timeout=6.0) as client:
                for u in crawl_targets[:1]:
                    try:
                        resp = await client.get(u)
                        if resp.status_code == 200:
                            people = extract_people_from_html(resp.text, str(resp.url)) or people
                    except Exception:
                        pass

        merged_emails = prioritize_emails(all_emails)
        mx_valid: bool | None = None
        if merged_emails:
            mx_valid = await asyncio.to_thread(check_email_mx, merged_emails[0])

        found_plat_count = len(platforms)
        top_place = places_found[0] if places_found else None
        headline = (
            (top_place.get("business_name") if top_place else "")
            or wiki.get("title")
            or (web_results[0].get("title") if web_results else "")
            or summary_p.get("full_name")
            or raw
        )
        place_summary = ""
        if top_place:
            parts = [
                top_place.get("category") or "",
                top_place.get("address") or "",
                f"Rating {top_place['rating']} ({top_place.get('review_count', 0)} ulasan)" if top_place.get("rating") else "",
            ]
            place_summary = " | ".join(p for p in parts if p)
        summary = (
            place_summary
            or wiki.get("extract")
            or (merged_web[0]["snippet"] if merged_web and merged_web[0].get("snippet") else "")
            or summary_p.get("bio")
            or f"Ditemukan {len(places_found)} lokasi Maps, {found_plat_count} akun terverifikasi, dan {len(merged_web)} hasil web untuk '{raw}'."
        )

        search_links = list(people_res.get("search_links") or build_public_search_links(
            full_name=primary_q, company=company_ctx, city=city_ctx
        ))
        maps_search_link = {
            "label": "Google Maps",
            "url": f"https://www.google.com/maps/search/{quote_plus(primary_q)}",
        }
        if not any(l.get("label") == "Google Maps" for l in search_links):
            search_links.insert(0, maps_search_link)

        return {
            "headline": headline,
            "summary": summary,
            "key_facts": [
                {"label": "Target", "value": raw},
                {
                    "label": "Google Maps / Lokasi",
                    "value": f"{top_place['business_name']} ({top_place['category'] or 'Bisnis'})" if top_place else "Tidak ditemukan langsung",
                },
                {"label": "Website Resmi", "value": primary_site or "-"},
                {"label": "Akun Terverifikasi", "value": str(found_plat_count)},
                {"label": "Hasil Web & Berita", "value": str(len(merged_web))},
                {"label": "Dataset / Akademik", "value": f"{len(direct_files)} file / {len(academics)} profil"},
            ],
            "technical": {
                "maps_places": places_found,
                "direct_files": direct_files,
                "wikipedia": wiki,
                "wikidata": wikidata,
                "academic_profiles": academics,
                "github_candidates": people_res.get("github_candidates") or [],
                "pages_crawled": pages_checked,
            },
            "contacts": {
                "emails": merged_emails,
                "primary_email": merged_emails[0] if merged_emails else "",
                "email_mx_valid": mx_valid,
                "whatsapp_url": wa_url,
                "phone_normalized": phone_norm,
                "website_url": primary_site,
                **socials,
            },
            "people": people,
            "platforms": platforms,
            "web_results": merged_web,
            "search_links": search_links,
            "maps_escalation_hint": primary_q,
        }
