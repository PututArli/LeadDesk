from __future__ import annotations

from fastapi.testclient import TestClient

from leaddesk.main import create_app
from leaddesk.people_finder import (
    build_public_search_links,
    derive_candidate_handles,
    extract_people_from_html,
    extract_wikidata_socials,
    generate_corporate_email_candidates,
    gravatar_md5,
    normalize_handle,
    parse_google_news_rss,
)


def test_people_pure_helpers():
    assert normalize_handle(" @Raka_Pratama! ") == "Raka_Pratama"
    assert gravatar_md5("Test@Example.com ") == gravatar_md5("test@example.com")
    assert "sandhikagalih" in derive_candidate_handles("Sandhika Galih")
    assert "sandhika.galih" in derive_candidate_handles("Sandhika Galih")

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss><channel><item>
      <title>Developer Indonesia Berprestasi</title>
      <link>https://news.example.id/artikel-1</link>
      <pubDate>Mon, 01 Dec 2026 07:00:00 GMT</pubDate>
      <source>TechID</source>
    </item></channel></rss>"""
    news = parse_google_news_rss(rss_xml)
    assert len(news) == 1
    assert news[0]["source"] == "TechID"

    wd_entity = {
        "claims": {
            "P2003": [{"mainsnak": {"datavalue": {"value": "prabowo"}}}],
            "P2002": [{"mainsnak": {"datavalue": {"value": "prabowo"}}}],
        }
    }
    socials = extract_wikidata_socials(wd_entity)
    assert any(s["label"] == "Instagram" and "instagram.com/prabowo/" in s["url"] for s in socials)

    emails = generate_corporate_email_candidates("Raka Pratama", "https://www.nusantara.co.id/about")
    assert "raka.pratama@nusantara.co.id" in emails
    assert "r.pratama@nusantara.co.id" in emails

    links = build_public_search_links(full_name="Raka Pratama", company="PT Nusantara", city="Bandung")
    assert len(links) >= 5
    assert any("linkedin.com" in item["url"] for item in links)


def test_extract_people_from_html_jsonld_and_linkedin():
    html = """
    <html>
      <head>
        <meta name="author" content="Dina Kartika">
        <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Person",
            "name": "Budi Santoso",
            "jobTitle": "Head of Operations",
            "email": "mailto:budi@perusahaan.co.id",
            "sameAs": ["https://www.linkedin.com/in/budi-santoso/"]
          }
        </script>
      </head>
      <body>
        <a href="https://www.linkedin.com/in/siti-rahma/">Siti Rahma</a>
      </body>
    </html>
    """
    people = extract_people_from_html(html, "https://perusahaan.co.id/team")
    names = {p["name"] for p in people}
    assert {"Budi Santoso", "Dina Kartika", "Siti Rahma"} <= names
    budi = next(p for p in people if p["name"] == "Budi Santoso")
    assert budi["role"] == "Head of Operations"
    assert budi["email"] == "budi@perusahaan.co.id"


def test_people_api_crud_exports_and_global_search(tmp_path):
    app = create_app(db_path=tmp_path / "people_api.db")
    with TestClient(app) as client:
        # Empty lookup fails with 422
        assert client.post("/api/people/lookup", json={}).status_code == 422

        saved = client.post(
            "/api/people",
            json={
                "full_name": "Raka Pratama",
                "username": "rakapratama",
                "role": "Peneliti Data",
                "company": "Studio Riset",
                "location": "Bandung",
                "primary_email": "raka@studioriset.id",
                "profiles": [{"label": "GitHub", "url": "https://github.com/rakapratama"}],
                "notes": "Narasumber wawancara",
            },
        )
        assert saved.status_code == 201
        person_id = saved.json()["person"]["id"]

        patched = client.patch(
            f"/api/people/{person_id}",
            json={"is_starred": True, "notes": "Sudah konfirmasi jadwal"},
        )
        assert patched.status_code == 200
        assert patched.json()["person"]["is_starred"] is True

        listed = client.get("/api/people?starred_only=true&search=raka")
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        global_res = client.get("/api/search/global?q=raka")
        assert global_res.status_code == 200
        assert len(global_res.json()["people"]) == 1

        assert client.get("/api/people/export/xlsx").content[:2] == b"PK"
        assert "Raka Pratama" in client.get("/api/people/export/csv").content.decode("utf-8-sig")
        assert client.get("/api/people/export/json").json()[0]["username"] == "rakapratama"

        assert client.delete(f"/api/people/{person_id}").status_code == 200
        assert client.get("/api/people").json()["total"] == 0
