from __future__ import annotations

import csv
import io
import json

from openpyxl import load_workbook

from leaddesk.database import Investigation, Lead, PersonProfile, ScrapeJob
from leaddesk.exporter import (
    build_investigation_export_filename,
    build_leads_export_filename,
    build_people_export_filename,
    export_leads_csv,
    export_leads_json,
    export_leads_xlsx,
    slugify_filename,
)


def _sample_leads() -> list[Lead]:
    return [
        Lead(
            business_name="PT Karya Bangun Mandiri",
            category="Kontraktor",
            city="Surabaya",
            address="Jl. Basuki Rahmat No. 50",
            rating=4.7,
            review_count=64,
            phone_raw="0813-9000-1122",
            phone_normalized="6281390001122",
            whatsapp_url="https://wa.me/6281390001122",
            maps_url="https://www.google.com/maps/place/example",
            website_url="https://karyabangun.co.id",
            has_website=True,
            emails_json='["sales@karyabangun.co.id", "info@karyabangun.co.id"]',
            primary_email="sales@karyabangun.co.id",
            email_mx_valid=True,
            instagram_url="https://instagram.com/karyabangun",
            is_starred=True,
            notes="Prioritas wawancara",
            enrichment_status="enriched",
        ),
        Lead(
            business_name="Warung Kopi Nusantara",
            category="Restoran",
            city="Bandung",
            address="Jl. Braga No. 11",
            rating=4.4,
            review_count=210,
            phone_raw="",
            phone_normalized="",
            whatsapp_url="",
            website_url="",
            has_website=False,
            is_starred=False,
            notes="",
            enrichment_status="skipped",
        ),
    ]


def test_export_leads_xlsx_structure_and_hyperlinks():
    raw = export_leads_xlsx(_sample_leads())
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active

    assert ws.title == "Data Leads"
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:U3"
    assert ws.cell(row=1, column=1).value == "Nama Bisnis"
    assert ws.cell(row=2, column=1).value == "PT Karya Bangun Mandiri"
    assert ws.cell(row=2, column=8).hyperlink.target == "https://wa.me/6281390001122"
    assert ws.cell(row=2, column=13).hyperlink.target == "https://karyabangun.co.id"
    assert ws.cell(row=2, column=19).value == "Ya"
    assert ws.cell(row=2, column=20).value == "Prioritas wawancara"
    assert ws.cell(row=3, column=12).value == "Belum Punya Website"
    assert ws.column_dimensions["A"].width >= 12


def test_export_leads_csv_and_json():
    raw_csv = export_leads_csv(_sample_leads())
    assert raw_csv.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(raw_csv.decode("utf-8-sig"))))
    assert len(rows) == 2
    assert rows[0]["Nama Bisnis"] == "PT Karya Bangun Mandiri"
    assert rows[0]["Favorit"] == "Ya"
    assert rows[0]["Catatan"] == "Prioritas wawancara"

    raw_json = export_leads_json(_sample_leads())
    parsed = json.loads(raw_json.decode("utf-8"))
    assert len(parsed) == 2
    assert parsed[0]["is_starred"] is True
    assert parsed[0]["notes"] == "Prioritas wawancara"


def test_dynamic_export_filenames():
    assert slugify_filename("https://www.github.com/fastapi/fastapi") == "github-com-fastapi-fastapi"
    assert slugify_filename("Kedai Kopi & Roastery!") == "kedai-kopi-roastery"

    job = ScrapeJob(keyword="Kedai Kopi", cities_json='["Bandung", "Surabaya"]')
    fname_job = build_leads_export_filename("xlsx", leads=_sample_leads(), job=job, starred_only=True)
    assert fname_job.startswith("kedai-kopi-bandung-surabaya-favorit-")
    assert fname_job.endswith(".xlsx")

    fname_search = build_leads_export_filename("csv", leads=_sample_leads(), search="Klinik Kecantikan", city="Jakarta")
    assert fname_search.startswith("klinik-kecantikan-jakarta-")
    assert fname_search.endswith(".csv")

    inv = Investigation(id=7, query="indonesia administrative boundaries shp", detected_type="file", headline="SHP")
    fname_inv = build_investigation_export_filename(inv, "xlsx")
    assert fname_inv.startswith("indonesia-administrative-boundaries-shp-")
    assert fname_inv.endswith(".xlsx")

    person = PersonProfile(full_name="Sandhika Galih")
    fname_person = build_people_export_filename("json", people=[person])
    assert fname_person.startswith("profil-sandhika-galih-")
    assert fname_person.endswith(".json")
