from __future__ import annotations

import io
import json
from typing import Iterable

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from b2b_leads.database import Lead, serialize_lead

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
