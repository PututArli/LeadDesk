from __future__ import annotations

from fastapi.testclient import TestClient

from b2b_leads.enricher import decode_cfemail, extract_contacts_from_html
from b2b_leads.main import create_app
from b2b_leads.scraper_maps import parse_playwright_proxy, parse_rating_and_reviews


def _encode_cfemail(email: str, key: int = 0x5A) -> str:
    return f"{key:02x}" + "".join(f"{ord(ch) ^ key:02x}" for ch in email)


def test_extract_contacts_from_html_including_cfemail_and_socials():
    cf_encoded = _encode_cfemail("sales@klinikprima.id")
    html = f"""
    <html>
      <body>
        <a href="/hubungi-kami">Hubungi Kami</a>
        <a href="mailto:info@klinikprima.id">Email Kami</a>
        <span data-cfemail="{cf_encoded}">[email protected]</span>
        <a href="https://wa.me/081234567890?text=Halo">Chat WA</a>
        <a href="https://instagram.com/klinikprima.id/">Instagram</a>
        <a href="https://www.facebook.com/sharer/sharer.php?u=test">Share</a>
        <a href="https://www.facebook.com/klinikprima.official">Facebook</a>
        <a href="https://www.tiktok.com/@klinikprima">TikTok</a>
        <a href="https://www.linkedin.com/company/klinik-prima/">LinkedIn</a>
      </body>
    </html>
    """
    extracted = extract_contacts_from_html(html, "https://klinikprima.id")
    assert extracted.emails == ["sales@klinikprima.id", "info@klinikprima.id"]
    assert extracted.whatsapp_url == "https://wa.me/6281234567890"
    assert extracted.instagram_url == "https://instagram.com/klinikprima.id"
    assert extracted.facebook_url == "https://www.facebook.com/klinikprima.official"
    assert extracted.tiktok_url == "https://www.tiktok.com/@klinikprima"
    assert extracted.linkedin_url == "https://www.linkedin.com/company/klinik-prima"
    assert "https://klinikprima.id/hubungi-kami" in extracted.discovered_subpages
    assert decode_cfemail(cf_encoded) == "sales@klinikprima.id"


def test_maps_parsers():
    assert parse_rating_and_reviews("4,8 (1.245)") == (4.8, 1245)
    assert parse_rating_and_reviews("4.6 (320 reviews)") == (4.6, 320)
    assert parse_rating_and_reviews("") == (None, 0)

    proxy = parse_playwright_proxy("http://admin:secret@10.0.0.5:8080")
    assert proxy == {
        "server": "http://10.0.0.5:8080",
        "username": "admin",
        "password": "secret",
    }


def test_fastapi_personal_crud_exports_backup_and_reset(tmp_path):
    app = create_app(db_path=tmp_path / "personal.db")
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["mode"] == "personal-free"

        created = client.post(
            "/api/leads",
            json={
                "business_name": "Kedai Kopi Riset",
                "category": "Kafe",
                "city": "Yogyakarta",
                "address": "Jl. Malioboro 15",
                "phone_raw": "0819-0000-5555",
                "rating": 4.9,
                "review_count": 40,
                "website_url": "",
                "notes": "Sampel awal",
            },
        )
        assert created.status_code == 201
        lead_id = created.json()["lead"]["id"]

        patched = client.patch(
            f"/api/leads/{lead_id}",
            json={"is_starred": True, "notes": "Sudah diwawancara"},
        )
        assert patched.status_code == 200
        assert patched.json()["lead"]["is_starred"] is True
        assert patched.json()["lead"]["notes"] == "Sudah diwawancara"
        assert patched.json()["stats"]["starred"] == 1

        listed = client.get("/api/leads?starred_only=true&no_website=true&has_whatsapp=true")
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        xlsx = client.get("/api/export/xlsx?starred_only=true")
        assert xlsx.status_code == 200
        assert xlsx.content[:2] == b"PK"

        csv_resp = client.get("/api/export/csv")
        assert csv_resp.status_code == 200
        assert "Kedai Kopi Riset" in csv_resp.content.decode("utf-8-sig")

        json_resp = client.get("/api/export/json")
        assert json_resp.status_code == 200
        assert json_resp.json()[0]["notes"] == "Sudah diwawancara"

        backup = client.get("/api/backup/db")
        assert backup.status_code == 200
        assert backup.content.startswith(b"SQLite format 3")

        reset = client.delete("/api/data/reset")
        assert reset.status_code == 200
        assert reset.json()["stats"]["total_leads"] == 0
