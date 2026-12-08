from __future__ import annotations

from fastapi.testclient import TestClient

from leaddesk.deep_search import is_wikipedia_relevant
from leaddesk.main import create_app
from leaddesk.people_finder import (
    build_public_search_links,
    classify_platform_response,
    consonant_skeleton,
    derive_candidate_handles,
    extract_people_from_html,
    extract_social_profile_from_url,
    extract_wikidata_socials,
    generate_corporate_email_candidates,
    gravatar_md5,
    is_wikidata_human,
    normalize_handle,
    parse_bing_html_results,
    parse_google_news_rss,
    parse_person_query_context,
    score_person_match,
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


def test_person_accuracy_fuzzy_handles_and_false_positive_rejection():
    import base64

    # 1. Context parsing for ordinary people ('Nama, Kota')
    assert parse_person_query_context("orang:Rizky Pratama, Bandung") == ("Rizky Pratama", ["Bandung"])
    assert consonant_skeleton("pratama") == "prtm"

    # 2. Social profile URL canonicalization rejects posts/reels/login walls
    assert extract_social_profile_from_url("https://www.instagram.com/p/C9xyz123/") is None
    assert extract_social_profile_from_url("https://www.instagram.com/accounts/login/") is None
    ig_prof = extract_social_profile_from_url("https://www.instagram.com/rzky.prtm98/")
    assert ig_prof is not None and ig_prof["handle"] == "rzky.prtm98"
    tt_prof = extract_social_profile_from_url("https://www.tiktok.com/@budi.snts/video/7390001")
    assert tt_prof is not None and tt_prof["url"] == "https://www.tiktok.com/@budi.snts"
    x_prof = extract_social_profile_from_url("https://x.com/arif_dev/status/12345")
    assert x_prof is not None and x_prof["url"] == "https://x.com/arif_dev"

    # 3. Non-exact Instagram handle matches target person strongly when name + context align
    score_ok, label_ok, reasons_ok = score_person_match(
        target_name="Rizky Pratama",
        candidate_title="Rizky Pratama (@rzky.prtm98) • Instagram photos and videos",
        candidate_url="https://www.instagram.com/rzky.prtm98/",
        candidate_bio="Desainer grafis berbasis di Bandung",
        context_terms=["Bandung"],
        extracted_handle="rzky.prtm98",
    )
    assert score_ok >= 75
    assert label_ok == "Cocok Kuat"
    assert reasons_ok

    # 4. Different person sharing only first name MUST be rejected (< 42)
    score_wrong, label_wrong, _ = score_person_match(
        target_name="Rizky Pratama",
        candidate_title="Rizky Febian (@rizkyfbian) • Instagram",
        candidate_url="https://www.instagram.com/rizkyfbian/",
        candidate_bio="Penyanyi Indonesia",
        extracted_handle="rizkyfbian",
    )
    assert score_wrong < 42
    assert label_wrong == "Tidak Relevan"

    # 5. Soft-404s, curly apostrophes, and login walls MUST NEVER be marked found
    ig_wall = classify_platform_response(
        "instagram", "Instagram", "https://www.instagram.com/oranggaada/",
        "https://www.instagram.com/accounts/login/?next=/oranggaada/", 200,
        "<html><head><title>Login • Instagram</title></head></html>", "oranggaada",
    )
    assert ig_wall.status == "restricted"

    ig_soft404 = classify_platform_response(
        "instagram", "Instagram", "https://www.instagram.com/oranggaada/",
        "https://www.instagram.com/oranggaada/", 200,
        "<html><head><title>Instagram</title></head><body>Halaman ini tidak tersedia.</body></html>", "oranggaada",
    )
    assert ig_soft404.status == "not_found"

    lt_curly = classify_platform_response(
        "linktree", "Linktree", "https://linktr.ee/oranggaada",
        "https://linktr.ee/oranggaada", 200,
        "<html><head><title>Linktree</title></head><body>The page you\u2019re looking for doesn\u2019t exist.</body></html>",
        "oranggaada",
    )
    assert lt_curly.status == "not_found"

    # 6. Bing redirect base64 decoding
    target_u = "https://www.instagram.com/rzky.prtm98/"
    encoded = "a1" + base64.urlsafe_b64encode(target_u.encode("utf-8")).decode("ascii").rstrip("=")
    bing_html = f'<ul><li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u={encoded}">Rizky Pratama (@rzky.prtm98)</a></h2><div class="b_caption"><p>Bandung</p></div></li></ul>'
    bing_items = parse_bing_html_results(bing_html)
    assert len(bing_items) == 1
    assert bing_items[0]["url"] == target_u

    # 7. Wikidata human check & Wikipedia strict person relevance
    assert is_wikidata_human({"claims": {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}]}}) is True
    assert is_wikidata_human({"claims": {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q515"}}}}]}}) is False
    assert is_wikipedia_relevant("Rizky Pratama", "Daftar Kecamatan di Bandung", "Daftar wilayah", "Artikel daftar wilayah", strict_person=True) is False
    assert is_wikipedia_relevant("B. J. Habibie", "B. J. Habibie", "Presiden RI ke-3", "Bacharuddin Jusuf Habibie adalah Presiden Indonesia.", strict_person=True) is True
