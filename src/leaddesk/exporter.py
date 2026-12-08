from __future__ import annotations

import io
import json
import re
from collections import Counter
from datetime import datetime
from typing import Iterable

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from leaddesk.database import Investigation, Lead, PersonProfile, ScrapeJob, serialize_lead, serialize_person


def slugify_filename(text: str, max_len: int = 48) -> str:
    """Convert any query, keyword, or title into a clean, cross-platform filename slug."""
    cleaned = (text or "").strip().lower()
    cleaned = re.sub(r"^https?://(?:www\.)?", "", cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("-")
    return cleaned


def build_leads_export_filename(
    ext: str,
    leads: list[Lead],
    job: ScrapeJob | None = None,
    city: str | None = None,
    category: str | None = None,
    search: str | None = None,
    starred_only: bool = False,
    has_whatsapp: bool = False,
    has_email: bool = False,
    has_website: bool = False,
    no_website: bool = False,
    has_social: bool = False,
    social_platform: str | None = None,
    mx_valid_only: bool = False,
) -> str:
    """Build a descriptive export filename based on scraped keyword, city, and active filters."""
    parts: list[str] = []

    if job and job.keyword:
        parts.append(slugify_filename(job.keyword, max_len=32))
    elif category:
        parts.append(slugify_filename(category, max_len=32))
    elif search:
        parts.append(slugify_filename(search, max_len=32))
    elif leads:
        cats = Counter(lead.category.strip() for lead in leads if lead.category and lead.category.strip())
        if cats:
            parts.append(slugify_filename(cats.most_common(1)[0][0], max_len=28))

    if city:
        parts.append(slugify_filename(city, max_len=24))
    elif job and job.cities:
        city_slug = slugify_filename("-".join(job.cities[:2]), max_len=24)
        if city_slug:
            parts.append(city_slug)
    elif leads:
        cities_found = {lead.city.strip() for lead in leads if lead.city and lead.city.strip()}
        if len(cities_found) == 1:
            parts.append(slugify_filename(next(iter(cities_found)), max_len=24))

    if starred_only:
        parts.append("favorit")
    if has_whatsapp:
        parts.append("punya-wa")
    if has_email:
        parts.append("punya-email")
    if mx_valid_only:
        parts.append("mx-valid")
    if has_website:
        parts.append("punya-web")
    if no_website:
        parts.append("tanpa-web")
    if social_platform:
        parts.append(slugify_filename(social_platform, max_len=16))
    elif has_social:
        parts.append("punya-medsos")

    parts = [p for p in dict.fromkeys(parts) if p]
    base = "-".join(parts) if parts else "data-bisnis"
    stamp = datetime.now().strftime("%Y%m%d")
    return f"{base}-{stamp}.{ext.lstrip('.')}"


def build_people_export_filename(
    ext: str,
    people: list[PersonProfile],
    search: str | None = None,
    starred_only: bool = False,
) -> str:
    """Build a descriptive export filename for public profiles."""
    parts: list[str] = ["profil"]
    if search:
        parts.append(slugify_filename(search, max_len=32))
    elif len(people) == 1 and people[0].full_name:
        parts.append(slugify_filename(people[0].full_name, max_len=32))
    elif starred_only:
        parts.append("favorit")
    else:
        parts.append("publik")

    if starred_only and "favorit" not in parts:
        parts.append("favorit")

    base = "-".join(p for p in parts if p)
    stamp = datetime.now().strftime("%Y%m%d")
    return f"{base}-{stamp}.{ext.lstrip('.')}"


def build_investigation_export_filename(inv: Investigation, ext: str) -> str:
    """Build a descriptive export filename from the investigated query or headline."""
    slug = slugify_filename(inv.query or inv.headline, max_len=48) or f"eksplorasi-{inv.id}"
    stamp = datetime.now().strftime("%Y%m%d")
    return f"{slug}-{stamp}.{ext.lstrip('.')}"

EXPORT_COLUMNS = [
    ("business_name", "Nama Bisnis"),
    ("category", "Kategori"),
    ("city", "Kota"),
    ("address", "Alamat Lengkap"),
    ("rating", "Rating"),
    ("review_count", "Jumlah Ulasan"),
    ("phone_normalized", "Telepon (628xxx)"),
    ("whatsapp_url", "Link WhatsApp"),
    ("primary_email", "Email Utama"),
    ("all_emails", "Semua Email"),
    ("email_mx_status", "Validasi MX Email"),
    ("website_status", "Status Website"),
    ("website_url", "Website"),
    ("instagram_url", "Instagram"),
    ("facebook_url", "Facebook"),
    ("tiktok_url", "TikTok"),
    ("linkedin_url", "LinkedIn"),
    ("maps_url", "Link Google Maps"),
    ("is_starred", "Favorit"),
    ("notes", "Catatan"),
    ("enrichment_status", "Status Enrich"),
]

HYPERLINK_COLUMNS = {
    "Link WhatsApp",
    "Website",
    "Instagram",
    "Facebook",
    "TikTok",
    "LinkedIn",
    "Link Google Maps",
}


def leads_to_dataframe(leads: Iterable[Lead]) -> pd.DataFrame:
    rows = []
    for lead in leads:
        if lead.email_mx_valid is True:
            mx_label = "Valid (MX)"
        elif lead.email_mx_valid is False:
            mx_label = "Tidak Valid"
        else:
            mx_label = "Belum Dicek"

        rows.append(
            {
                "Nama Bisnis": lead.business_name,
                "Kategori": lead.category,
                "Kota": lead.city,
                "Alamat Lengkap": lead.address,
                "Rating": lead.rating if lead.rating is not None else "",
                "Jumlah Ulasan": lead.review_count,
                "Telepon (628xxx)": lead.phone_normalized or lead.phone_raw,
                "Link WhatsApp": lead.whatsapp_url,
                "Email Utama": lead.primary_email,
                "Semua Email": ", ".join(lead.emails),
                "Validasi MX Email": mx_label,
                "Status Website": "Punya Website" if lead.has_website else "Belum Punya Website",
                "Website": lead.website_url,
                "Instagram": lead.instagram_url,
                "Facebook": lead.facebook_url,
                "TikTok": lead.tiktok_url,
                "LinkedIn": lead.linkedin_url,
                "Link Google Maps": lead.maps_url,
                "Favorit": "Ya" if lead.is_starred else "Tidak",
                "Catatan": lead.notes or "",
                "Status Enrich": lead.enrichment_status,
            }
        )
    headers = [label for _, label in EXPORT_COLUMNS]
    return pd.DataFrame(rows, columns=headers)


def export_leads_csv(leads: Iterable[Lead]) -> bytes:
    """Export leads to UTF-8 BOM CSV so Microsoft Excel opens Indonesian characters cleanly."""
    df = leads_to_dataframe(leads)
    buffer = io.StringIO()
    df.to_csv(buffer, index=False)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def export_leads_json(leads: Iterable[Lead]) -> bytes:
    """Export leads as formatted UTF-8 JSON for coding, analysis, or assignment notebooks."""
    payload = [serialize_lead(lead) for lead in leads]
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


def export_leads_xlsx(leads: Iterable[Lead]) -> bytes:
    """Export leads to formatted XLSX with styled header, auto-filter, hyperlinks, and auto-width."""
    df = leads_to_dataframe(leads)
    wb = Workbook()
    ws = wb.active
    ws.title = "Data Leads"

    header_fill = PatternFill(start_color="181B1F", end_color="181B1F", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="F2F4F7")
    body_font = Font(name="Calibri", size=10, color="16181C")
    link_font = Font(name="Calibri", size=10, color="0B57D0", underline="single")
    zebra_fill = PatternFill(start_color="F6F5F1", end_color="F6F5F1", fill_type="solid")

    headers = list(df.columns)
    ws.append(headers)
    ws.row_dimensions[1].height = 24
    for col_idx, _ in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center", horizontal="left")

    col_widths: dict[int, int] = {idx: len(title) + 4 for idx, title in enumerate(headers, start=1)}

    for row_idx, row_values in enumerate(df.itertuples(index=False, name=None), start=2):
        ws.append(list(row_values))
        ws.row_dimensions[row_idx].height = 20
        is_even = row_idx % 2 == 0
        for col_idx, value in enumerate(row_values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx)
            text = "" if value is None else str(value)
            col_name = headers[col_idx - 1]
            if col_name in HYPERLINK_COLUMNS and text.startswith(("http://", "https://")):
                cell.hyperlink = text
                cell.font = link_font
            else:
                cell.font = body_font
            if is_even:
                cell.fill = zebra_fill
            cell.alignment = Alignment(vertical="center", horizontal="left")
            col_widths[col_idx] = max(col_widths[col_idx], min(len(text) + 3, 48))

    for col_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = max(12, width)

    ws.freeze_panes = "A2"
    last_col = get_column_letter(len(headers))
    ws.auto_filter.ref = f"A1:{last_col}{max(1, len(df) + 1)}"

    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def people_to_dataframe(people: Iterable[PersonProfile]) -> pd.DataFrame:
    rows = []
    for person in people:
        profile_links = ", ".join(
            f"{item.get('label', 'Profil')}: {item.get('url', '')}"
            for item in person.profiles
            if isinstance(item, dict) and item.get("url")
        )
        rows.append(
            {
                "Nama Lengkap": person.full_name,
                "Username": person.username,
                "Peran / Jabatan": person.role,
                "Perusahaan / Organisasi": person.company,
                "Lokasi": person.location,
                "Email Publik": person.primary_email,
                "Website": person.website_url,
                "Bio": person.bio,
                "Tautan Profil Publik": profile_links,
                "Favorit": "Ya" if person.is_starred else "Tidak",
                "Catatan": person.notes or "",
            }
        )
    headers = [
        "Nama Lengkap",
        "Username",
        "Peran / Jabatan",
        "Perusahaan / Organisasi",
        "Lokasi",
        "Email Publik",
        "Website",
        "Bio",
        "Tautan Profil Publik",
        "Favorit",
        "Catatan",
    ]
    return pd.DataFrame(rows, columns=headers)


def export_people_csv(people: Iterable[PersonProfile]) -> bytes:
    df = people_to_dataframe(people)
    buffer = io.StringIO()
    df.to_csv(buffer, index=False)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def export_people_json(people: Iterable[PersonProfile]) -> bytes:
    payload = [serialize_person(person) for person in people]
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


def export_people_xlsx(people: Iterable[PersonProfile]) -> bytes:
    df = people_to_dataframe(people)
    wb = Workbook()
    ws = wb.active
    ws.title = "Profil Publik"

    header_fill = PatternFill(start_color="171613", end_color="171613", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="F5F2EB")
    body_font = Font(name="Calibri", size=10, color="171512")
    zebra_fill = PatternFill(start_color="F4F0E8", end_color="F4F0E8", fill_type="solid")

    headers = list(df.columns)
    ws.append(headers)
    ws.row_dimensions[1].height = 24
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center", horizontal="left")

    col_widths: dict[int, int] = {idx: len(title) + 4 for idx, title in enumerate(headers, start=1)}
    for row_idx, row_values in enumerate(df.itertuples(index=False, name=None), start=2):
        ws.append(list(row_values))
        ws.row_dimensions[row_idx].height = 20
        for col_idx, value in enumerate(row_values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = body_font
            if row_idx % 2 == 0:
                cell.fill = zebra_fill
            cell.alignment = Alignment(vertical="center", horizontal="left")
            text = "" if value is None else str(value)
            col_widths[col_idx] = max(col_widths[col_idx], min(len(text) + 3, 52))

    for col_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = max(12, width)

    ws.freeze_panes = "A2"
    last_col = get_column_letter(len(headers))
    ws.auto_filter.ref = f"A1:{last_col}{max(1, len(df) + 1)}"

    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def export_investigation_json(result: dict) -> bytes:
    return json.dumps(result, indent=2, ensure_ascii=False).encode("utf-8")


def export_investigation_xlsx(result: dict) -> bytes:
    """Export a deep search dossier into a multi-sheet formatted Excel workbook."""
    wb = Workbook()
    header_fill = PatternFill(start_color="171613", end_color="171613", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="F5F2EB")
    body_font = Font(name="Calibri", size=10, color="171512")

    def style_sheet(ws, headers: list[str], rows: list[list]) -> None:
        ws.append(headers)
        ws.row_dimensions[1].height = 24
        for c_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=c_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(vertical="center", horizontal="left")
        widths = {idx: len(h) + 4 for idx, h in enumerate(headers, start=1)}
        for r_idx, r_vals in enumerate(rows, start=2):
            ws.append(r_vals)
            for c_idx, val in enumerate(r_vals, start=1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.font = body_font
                text = "" if val is None else str(val)
                widths[c_idx] = max(widths[c_idx], min(len(text) + 3, 60))
        for c_idx, width in widths.items():
            ws.column_dimensions[get_column_letter(c_idx)].width = max(14, width)
        ws.freeze_panes = "A2"

    ws_sum = wb.active
    ws_sum.title = "Ringkasan"
    sum_rows = [
        ["Query", result.get("query", "")],
        ["Jenis Target", result.get("detected_type", "")],
        ["Judul", result.get("headline", "")],
        ["Ringkasan", result.get("summary", "")],
    ]
    for fact in result.get("key_facts") or []:
        sum_rows.append([fact.get("label", ""), fact.get("value", "")])
    style_sheet(ws_sum, ["Kunci", "Nilai"], sum_rows)

    ws_tech = wb.create_sheet("Teknis & Akar")
    tech_rows: list[list] = []
    tech = result.get("technical") or {}
    dns_map = tech.get("dns") or {}
    for rtype, vals in dns_map.items():
        for val in vals:
            tech_rows.append([f"DNS {rtype}", val])
    for item in tech.get("tech_stack") or []:
        tech_rows.append([f"Tech ({item.get('category', '')})", item.get("name", "")])
    for sub in tech.get("subdomains") or []:
        tech_rows.append(["Subdomain CT", sub])
    tls = tech.get("tls") or {}
    if tls.get("available"):
        tech_rows.append(["TLS Issuer", tls.get("issuer", "")])
        tech_rows.append(["TLS Valid Until", tls.get("not_after", "")])
    if tech.get("ip_info"):
        for k, v in tech["ip_info"].items():
            tech_rows.append([f"IP {k}", str(v)])
    if tech.get("file_inspection"):
        fi = tech["file_inspection"]
        for k in ("path", "magic_format", "size_human", "sha256", "md5", "modified_at"):
            if fi.get(k):
                tech_rows.append([f"File {k}", str(fi[k])])
    if tech.get("pe_info") and tech["pe_info"].get("sections"):
        for sec in tech["pe_info"]["sections"]:
            tech_rows.append([f"PE Section {sec.get('name', '')}", f"VA {sec.get('virtual_address', '')} / {sec.get('perms', '')} / raw {sec.get('raw_size', 0)}"])
    if tech.get("gis_info"):
        for k, v in tech["gis_info"].items():
            tech_rows.append([f"GIS {k}", str(v)])
    for df_item in tech.get("direct_files") or []:
        tech_rows.append([f"File {df_item.get('format', '')} ({df_item.get('source', '')})", df_item.get("download_url", "")])
    for z in tech.get("zip_entries") or []:
        tech_rows.append(["ZIP Entry", f"{z.get('name', '')} ({z.get('size', 0)} B)"])
    for lf in tech.get("local_files") or []:
        tech_rows.append(["File Lokal", f"{lf.get('rel_path', '')} [{lf.get('match_type', '')}]"])
    for pkg in tech.get("packages") or []:
        tech_rows.append([f"Paket {pkg.get('registry', '')}", f"{pkg.get('name', '')} v{pkg.get('version', '')} ({pkg.get('url', '')})"])
    for entry in tech.get("repo_tree") or []:
        tech_rows.append([f"Repo {entry.get('type', 'file')}", f"{entry.get('name', '')} ({entry.get('size_human', '')})"])
    if tech.get("cve") and tech["cve"].get("affected"):
        for aff in tech["cve"]["affected"]:
            tech_rows.append(["CVE Terdampak", str(aff)])
    style_sheet(ws_tech, ["Kategori", "Detail"], tech_rows or [["Info", "Tidak ada data teknis tambahan"]])

    ws_contacts = wb.create_sheet("Kontak & Platform")
    contact_rows: list[list] = []
    contacts = result.get("contacts") or {}
    for email in contacts.get("emails") or []:
        contact_rows.append(["Email", email, ""])
    if contacts.get("whatsapp_url"):
        contact_rows.append(["WhatsApp", contacts["whatsapp_url"], ""])
    for key in ("website_url", "instagram_url", "facebook_url", "tiktok_url", "linkedin_url"):
        if contacts.get(key):
            contact_rows.append([key, contacts[key], ""])
    for plat in result.get("platforms") or []:
        contact_rows.append([plat.get("label", ""), plat.get("url", ""), plat.get("status", "")])
    for person in result.get("people") or []:
        contact_rows.append([f"Tim: {person.get('name', '')}", person.get("email") or person.get("profile_url", ""), person.get("role", "")])
    style_sheet(ws_contacts, ["Jenis", "Nilai / URL", "Keterangan"], contact_rows or [["Info", "Belum ada kontak terdeteksi", ""]])

    ws_sources = wb.create_sheet("Sumber Web")
    src_rows = [
        [item.get("title", ""), item.get("url", ""), item.get("snippet", "")]
        for item in (result.get("web_results") or [])
    ]
    for arc in tech.get("archive_files") or []:
        src_rows.append([arc.get("title", ""), arc.get("url", ""), f"Internet Archive ({arc.get('mediatype', '')}) {arc.get('year', '')}".strip()])
    for repo in tech.get("repositories") or []:
        src_rows.append([repo.get("full_name", ""), repo.get("url", ""), f"{repo.get('language', '')} | {repo.get('stars', 0)} stars | {repo.get('description', '')}"])
    for link in result.get("search_links") or []:
        src_rows.append([link.get("label", ""), link.get("url", ""), "Tautan penelusuran publik"])
    style_sheet(ws_sources, ["Judul", "URL", "Ringkasan"], src_rows or [["Info", "-", "-"]])

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
