from __future__ import annotations

import io
import json
import struct
import zipfile

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from leaddesk.deep_search import (
    classify_query,
    detect_mail_provider,
    detect_tech_stack,
    extract_page_metadata,
    identify_id_phone_meta,
    parse_ddg_html_results,
)
from leaddesk.file_source_engine import (
    inspect_local_directory,
    inspect_local_file,
    parse_file_query,
    parse_github_repo_ref,
    parse_pe_summary,
    parse_shapefile_header,
    parse_source_query,
    search_local_workspace,
)
from leaddesk.main import create_app


def test_classify_query_all_types_and_overrides():
    assert classify_query("https://www.github.com/fastapi") == "domain"
    assert classify_query("kopinusantara.co.id") == "domain"
    assert classify_query("halo@kopinusantara.co.id") == "email"
    assert classify_query("1.1.1.1") == "ip"
    assert classify_query("192.168.1.1") == "ip"
    assert classify_query("0812-3456-7890") == "phone"
    assert classify_query("+62 21 5550123") == "phone"
    assert classify_query("@rakapratama") == "username"
    assert classify_query("rakapratama") == "username"
    assert classify_query("Kedai Kopi Bandung") == "topic"

    assert classify_query("Kedai Kopi Bandung", requested_mode="domain") == "domain"
    assert classify_query("github.com", requested_mode="topic") == "topic"


def test_identify_id_phone_meta_carriers_and_area_codes():
    tsel = identify_id_phone_meta("0812-3456-7890")
    assert tsel["normalized"] == "6281234567890"
    assert tsel["is_mobile_id"] is True
    assert "Telkomsel" in tsel["operator_or_region"]
    assert tsel["whatsapp_url"] == "https://wa.me/6281234567890"

    isat = identify_id_phone_meta("+62 857 1122 3344")
    assert "Indosat" in isat["operator_or_region"]

    xl = identify_id_phone_meta("0817-9988-7766")
    assert "XL Axiata" in xl["operator_or_region"]

    jkt = identify_id_phone_meta("(021) 555-8899")
    assert jkt["is_mobile_id"] is False
    assert "Jabodetabek" in jkt["operator_or_region"]

    bdg = identify_id_phone_meta("022-4231234")
    assert "Bandung" in bdg["operator_or_region"]

    us_num = identify_id_phone_meta("+1 415 555 0199")
    assert us_num["international"] == "+14155550199"
    assert "Amerika Serikat" in us_num["country"]
    assert us_num["whatsapp_url"] == "https://wa.me/14155550199"

    uk_num = identify_id_phone_meta("+44 20 7946 0958")
    assert "Inggris Raya" in uk_num["country"]

    sg_num = identify_id_phone_meta("+65 9123 4567")
    assert "Singapura" in sg_num["country"]


def test_detect_tech_stack_mail_provider_and_parsers():
    html = """
    <html>
      <head>
        <title>Kopi Nusantara | Roastery Bandung</title>
        <meta name="description" content="Roastery kopi lokal asal Bandung.">
        <meta name="generator" content="Next.js">
        <link rel="canonical" href="https://kopi.id/">
        <script src="/_next/static/chunks/main.js"></script>
        <script src="https://www.googletagmanager.com/gtag/js?id=G-123"></script>
      </head>
      <body class="bg-slate-900"></body>
    </html>
    """
    headers = {"server": "cloudflare", "x-vercel-id": "sin1::123"}
    stack = detect_tech_stack(html, headers)
    names = {item["name"] for item in stack}
    assert {"Next.js", "Google Analytics / GTM", "Cloudflare", "Vercel"} <= names

    meta = extract_page_metadata(html, "https://kopi.id")
    assert meta["title"] == "Kopi Nusantara | Roastery Bandung"
    assert "Bandung" in meta["description"]
    assert meta["generator"] == "Next.js"

    assert detect_mail_provider(["10 aspmx.l.google.com."]) == "Google Workspace"
    assert detect_mail_provider(["0 example-com.mail.protection.outlook.com."]) == "Microsoft 365"
    assert detect_mail_provider(["10 mx.zoho.com."]) == "Zoho Mail"
    assert detect_mail_provider([]) == "Tidak ditemukan MX"

    ddg_html = """
    <div class="result">
      <a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Ffastapi.tiangolo.com%2F">FastAPI Official Docs</a>
      <a class="result__snippet">Modern Python web framework.</a>
    </div>
    <div class="result">
      <a class="result__a" href="https://github.com/fastapi/fastapi">FastAPI GitHub</a>
      <a class="result__snippet">Source repository for FastAPI.</a>
    </div>
    """
    parsed = parse_ddg_html_results(ddg_html)
    assert len(parsed) == 2
    assert parsed[0]["url"] == "https://fastapi.tiangolo.com/"
    assert parsed[1]["title"] == "FastAPI GitHub"


def test_maps_query_sanitization_google_unwrap_and_bing_rss_yahoo_parsers():
    from leaddesk.people_finder import parse_bing_rss_results, parse_yahoo_html_results
    from leaddesk.scraper_maps import clean_maps_search_query, unwrap_google_redirect_url

    assert clean_maps_search_query("Indonesia Trans Network / ITN", "Indonesia") == "Indonesia Trans Network ITN"
    assert clean_maps_search_query("Indonesia Trans Network / ITN", "Samarinda") == "Indonesia Trans Network ITN Samarinda"
    assert (
        unwrap_google_redirect_url("https://www.google.com/url?q=https%3A%2F%2Findonesiatransnetwork.co.id%2F&sa=U")
        == "https://indonesiatransnetwork.co.id/"
    )

    rss_xml = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>PT Indonesia Trans Network (ITN) - Official Website</title>
        <link>https://indonesiatransnetwork.co.id/</link>
        <description>Layanan jaringan dan infrastruktur telekomunikasi Indonesia Trans Network.</description>
      </item>
    </channel></rss>"""
    rss_items = parse_bing_rss_results(rss_xml)
    assert len(rss_items) == 1
    assert rss_items[0]["url"] == "https://indonesiatransnetwork.co.id/"

    yahoo_html = """
    <div class="algo">
      <h3><a href="https://r.search.yahoo.com/_ylt=abc/RV=2/RE=1/RO=10/RU=https%3A%2F%2Findonesiatransnetwork.co.id%2F/RK=2/RS=xyz">Indonesia Trans Network</a></h3>
      <div class="compText"><p>Profil perusahaan ITN.</p></div>
    </div>
    """
    yahoo_items = parse_yahoo_html_results(yahoo_html)
    assert len(yahoo_items) == 1
    assert yahoo_items[0]["url"] == "https://indonesiatransnetwork.co.id/"


def test_deep_search_api_offline_safe_persistence_stream_and_exports(tmp_path):
    app = create_app(db_path=tmp_path / "deep_api.db")
    with TestClient(app) as client:
        # Seed a local business lead so local cross-match is verified too.
        client.post(
            "/api/leads",
            json={
                "business_name": "Kopi Lokal 0812",
                "city": "Bandung",
                "phone_raw": "0812-3456-7890",
            },
        )

        # 0. Whitespace-only query must be rejected with 422
        assert client.post("/api/deep/search", json={"query": "   ", "mode": "auto"}).status_code == 422
        assert client.get("/api/deep/stream?q=%20%20%20").status_code == 422

        # 1. Phone deep search (fully deterministic offline)
        res_phone = client.post("/api/deep/search", json={"query": "0812-3456-7890", "mode": "auto"})
        assert res_phone.status_code == 200
        payload = res_phone.json()
        inv_id = payload["investigation"]["id"]
        assert payload["result"]["detected_type"] == "phone"
        assert "Telkomsel" in payload["result"]["summary"]
        assert payload["result"]["contacts"]["whatsapp_url"] == "https://wa.me/6281234567890"
        assert len(payload["result"]["local_matches"]["leads"]) == 1
        assert payload["result"]["local_matches"]["leads"][0]["business_name"] == "Kopi Lokal 0812"

        # 2. Private IP deep search via SSE stream (no external RDAP/geo call for private IP)
        with client.stream("GET", "/api/deep/stream?q=192.168.1.1&mode=ip") as sse:
            assert sse.status_code == 200
            events = []
            for line in sse.iter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))
        assert any(e["type"] == "progress" for e in events)
        complete_events = [e for e in events if e["type"] == "complete"]
        assert len(complete_events) == 1
        assert complete_events[0]["result"]["detected_type"] == "ip"
        assert complete_events[0]["result"]["technical"]["ip_info"]["is_private"] is True

        # 3. List and retrieve saved investigations
        listed = client.get("/api/investigations")
        assert listed.status_code == 200
        assert len(listed.json()["items"]) == 2

        detail = client.get(f"/api/investigations/{inv_id}")
        assert detail.status_code == 200
        assert detail.json()["result"]["query"] == "0812-3456-7890"

        # 4. Verify multi-sheet XLSX & JSON exports
        xlsx_resp = client.get(f"/api/investigations/{inv_id}/export/xlsx")
        assert xlsx_resp.status_code == 200
        assert xlsx_resp.content[:2] == b"PK"
        wb = load_workbook(io.BytesIO(xlsx_resp.content))
        assert wb.sheetnames == ["Ringkasan", "Teknis & Akar", "Kontak & Platform", "Sumber Web"]

        json_resp = client.get(f"/api/investigations/{inv_id}/export/json")
        assert json_resp.status_code == 200
        assert json_resp.json()["query"] == "0812-3456-7890"

        # 5. Delete saved investigation
        assert client.delete(f"/api/investigations/{inv_id}").status_code == 200
        assert client.get(f"/api/investigations/{inv_id}").status_code == 404


def test_file_and_source_classification_and_parsers():
    assert classify_query("README.md") == "file"
    assert classify_query(r"D:\Codes\new\README.md") == "file"
    assert classify_query("local:validator") == "file"
    assert classify_query("pdf:laporan keuangan") == "file"
    assert classify_query("dataset umkm filetype:csv") == "file"
    assert classify_query("indonesia administrative boundaries shp") == "file"
    assert classify_query("template kontrak kerja docs") == "file"
    assert classify_query("shp:world rivers") == "file"

    assert classify_query("fastapi/fastapi") == "source"
    assert classify_query("https://github.com/fastapi/fastapi") == "source"
    assert classify_query("pypi:httpx") == "source"
    assert classify_query("npm:axios") == "source"
    assert classify_query("CVE-2024-3094") == "source"
    assert classify_query("orang:Sandhika Galih") == "person"
    assert classify_query("Sandhika Galih", requested_mode="person") == "person"

    assert parse_file_query("pdf:laporan tahunan") == ("laporan tahunan", "pdf", False)
    assert parse_file_query("indonesia administrative shp") == ("indonesia administrative", "shp", False)
    assert parse_file_query("template surat docs") == ("template surat", "docx", False)
    assert parse_file_query("local:deep_search") == ("deep_search", "", True)
    assert parse_github_repo_ref("https://github.com/fastapi/fastapi.git") == ("fastapi", "fastapi")
    assert parse_source_query("CVE-2024-3094") == ("cve", "CVE-2024-3094")
    assert parse_source_query("pypi:fastapi") == ("pypi", "fastapi")


def test_local_file_zip_pe_directory_and_api_inspection(tmp_path):
    # 1. Text / Python source inspection
    py_file = tmp_path / "sample_tool.py"
    py_file.write_text(
        "import os\nfrom pathlib import Path\n# Contact: dev@example.id\nURL = 'https://example.id/api'\n",
        encoding="utf-8",
    )
    py_info = inspect_local_file(py_file)
    assert py_info["is_binary"] is False
    assert py_info["line_count"] == 4
    assert len(py_info["sha256"]) == 64
    assert "import os" in py_info["imports"]
    assert "dev@example.id" in py_info["emails"]
    assert "https://example.id/api" in py_info["urls"]

    # 2. ZIP inspection
    zip_file = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_file, "w") as zf:
        zf.writestr("docs/hello.txt", "hello world")
    zip_info = inspect_local_file(zip_file)
    assert zip_info["magic_format"] == "ZIP Archive"
    assert zip_info["zip_entries"][0]["name"] == "docs/hello.txt"

    # 3. Synthetic minimal PE32+ (x64) binary inspection
    pe_offset = 0x80
    buf = bytearray(0x200)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, pe_offset)
    buf[pe_offset : pe_offset + 4] = b"PE\x00\x00"
    opt_size = 0x10
    struct.pack_into("<HHIIIHH", buf, pe_offset + 4, 0x8664, 1, 1700000000, 0, 0, opt_size, 0x0022)
    struct.pack_into("<H", buf, pe_offset + 24, 0x20B)  # PE32+
    sec_off = pe_offset + 24 + opt_size
    buf[sec_off : sec_off + 5] = b".text"
    struct.pack_into("<IIII", buf, sec_off + 8, 0x1000, 0x1000, 0x400, 0x200)
    struct.pack_into("<I", buf, sec_off + 36, 0x60000020)  # R-X
    pe_summary = parse_pe_summary(bytes(buf))
    assert pe_summary["format"] == "PE32+"
    assert pe_summary["machine"] == "x64 (AMD64)"
    assert pe_summary["sections"][0]["name"] == ".text"
    assert pe_summary["sections"][0]["perms"] == "R-X"

    # 3b. Synthetic ESRI Shapefile (.shp) 100-byte header + GeoJSON inspection
    shp_buf = bytearray(120)
    struct.pack_into(">i", shp_buf, 0, 9994)  # ESRI magic
    struct.pack_into(">i", shp_buf, 24, 60)   # 60 words = 120 bytes
    struct.pack_into("<ii", shp_buf, 28, 1000, 5)  # version 1000, Polygon (5)
    struct.pack_into("<8d", shp_buf, 36, 106.0, -7.0, 108.0, -6.0, 0.0, 0.0, 0.0, 0.0)
    shp_file = tmp_path / "batas_wilayah.shp"
    shp_file.write_bytes(bytes(shp_buf))
    shp_parsed = parse_shapefile_header(bytes(shp_buf))
    assert shp_parsed["shape_type"] == "Polygon"
    assert shp_parsed["bbox"]["xmin"] == 106.0
    shp_info = inspect_local_file(shp_file)
    assert "Shapefile" in shp_info["magic_format"]
    assert shp_info["gis_info"]["shape_type"] == "Polygon"

    geojson_file = tmp_path / "titik.geojson"
    geojson_file.write_text(
        '{"type":"FeatureCollection","features":[{"type":"Feature","geometry":{"type":"Point","coordinates":[107.6,-6.9]},"properties":{}}]}',
        encoding="utf-8",
    )
    gj_info = inspect_local_file(geojson_file)
    assert gj_info["gis_info"]["feature_count"] == 1
    assert gj_info["gis_info"]["geometry_types"] == ["Point"]

    # 4. Directory scan & workspace search
    dir_info = inspect_local_directory(tmp_path)
    assert dir_info["file_count_scanned"] == 4
    hits = search_local_workspace("dev@example.id", base_dir=tmp_path)
    assert len(hits) == 1
    assert hits[0]["name"] == "sample_tool.py"

    # 5. FastAPI /api/deep/search on local file + XLSX export
    app = create_app(db_path=tmp_path / "deep_file.db")
    with TestClient(app) as client:
        resp = client.post("/api/deep/search", json={"query": str(py_file), "mode": "auto"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["result"]["detected_type"] == "file"
        assert body["result"]["technical"]["file_inspection"]["name"] == "sample_tool.py"
        inv_id = body["investigation"]["id"]
        xlsx = client.get(f"/api/investigations/{inv_id}/export/xlsx")
        assert xlsx.status_code == 200
        wb = load_workbook(io.BytesIO(xlsx.content))
        tech_values = [row[1] for row in wb["Teknis & Akar"].iter_rows(min_row=2, values_only=True)]
        assert any(str(py_info["sha256"]) in str(v) for v in tech_values)

