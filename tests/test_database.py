from __future__ import annotations

from leaddesk.database import LeadFilter, LeadRepository, create_db_engine


def test_deduplication_by_phone_and_name_address(tmp_path):
    engine = create_db_engine(tmp_path / "test.db")
    repo = LeadRepository(engine)
    job = repo.create_job(keyword="Klinik Kecantikan", cities=["Bandung"])

    lead1, created1 = repo.upsert_lead(
        {
            "business_name": "Klinik Estetika Raya",
            "category": "Klinik Kecantikan",
            "address": "Jl. Dago No. 12",
            "city": "Bandung",
            "rating": 4.8,
            "review_count": 120,
            "phone_raw": "0812-2222-3333",
            "website_url": "",
        },
        job_id=job.id,
    )
    assert created1 is True
    assert lead1.phone_normalized == "6281222223333"
    assert lead1.whatsapp_url == "https://wa.me/6281222223333"

    lead2, created2 = repo.upsert_lead(
        {
            "business_name": "Klinik Estetika Raya Dago",
            "address": "Jl. Dago No. 12",
            "city": "Bandung",
            "phone_raw": "+62 812 2222 3333",
            "website_url": "https://estetikaraya.id",
            "emails": ["info@estetikaraya.id"],
        },
        job_id=job.id,
    )
    assert created2 is False
    assert lead2.id == lead1.id
    assert lead2.has_website is True
    assert lead2.primary_email == "info@estetikaraya.id"

    lead3, created3 = repo.upsert_lead(
        {
            "business_name": "Bengkel Maju Jaya",
            "address": "Jl. Sudirman 88",
            "city": "Surabaya",
        },
        job_id=job.id,
    )
    lead4, created4 = repo.upsert_lead(
        {
            "business_name": "bengkel maju jaya!",
            "address": "Jl Sudirman 88",
            "city": "Surabaya",
            "rating": 4.5,
        },
        job_id=job.id,
    )
    assert created3 is True
    assert created4 is False
    assert lead4.id == lead3.id
    assert lead4.rating == 4.5


def test_smart_filters_favorites_notes_and_stats(tmp_path):
    engine = create_db_engine(tmp_path / "filters.db")
    repo = LeadRepository(engine)

    lead_a, _ = repo.upsert_lead(
        {
            "business_name": "Kontraktor Alpha",
            "city": "Jakarta Selatan",
            "rating": 4.9,
            "review_count": 85,
            "phone_raw": "08111111111",
            "website_url": "https://alpha-kontraktor.id",
            "emails": ["sales@alpha-kontraktor.id"],
        }
    )
    repo.upsert_lead(
        {
            "business_name": "Kontraktor Beta",
            "city": "Bandung",
            "rating": 4.1,
            "review_count": 12,
            "phone_raw": "08222222222",
            "website_url": "",
        }
    )
    repo.upsert_lead(
        {
            "business_name": "Kontraktor Gamma",
            "city": "Bandung",
            "rating": 3.5,
            "review_count": 3,
            "website_url": "",
        }
    )

    updated = repo.update_lead_meta(lead_a.id, is_starred=True, notes="Sampel utama tugas riset")
    assert updated is not None
    assert updated.is_starred is True
    assert updated.notes == "Sampel utama tugas riset"

    stats = repo.get_stats()
    assert stats["total_leads"] == 3
    assert stats["with_whatsapp"] == 2
    assert stats["with_email"] == 1
    assert stats["without_website"] == 2
    assert stats["starred"] == 1

    starred_list, total_starred = repo.query_leads(LeadFilter(starred_only=True))
    assert total_starred == 1
    assert starred_list[0].business_name == "Kontraktor Alpha"

    by_note, _ = repo.query_leads(LeadFilter(search="sampel utama"))
    assert len(by_note) == 1

    no_web, total_no_web = repo.query_leads(LeadFilter(no_website=True))
    assert total_no_web == 2
    assert {item.business_name for item in no_web} == {"Kontraktor Beta", "Kontraktor Gamma"}

    bandung_wa, _ = repo.query_leads(LeadFilter(city="Bandung", has_whatsapp=True))
    assert len(bandung_wa) == 1
    assert bandung_wa[0].business_name == "Kontraktor Beta"


def test_extended_business_filters_and_api(tmp_path):
    from fastapi.testclient import TestClient
    from leaddesk.main import create_app

    app = create_app(db_path=tmp_path / "ext_filters.db")
    repo = app.state.repo

    kafe, _ = repo.upsert_lead(
        {
            "business_name": "Kopi Senja",
            "category": "Kafe",
            "city": "Bandung",
            "rating": 4.8,
            "review_count": 210,
            "phone_raw": "08123450001",
            "website_url": "https://kopisenja.id",
            "emails": ["halo@kopisenja.id"],
        }
    )
    repo.update_lead_enrichment(
        lead_id=kafe.id,
        emails=["halo@kopisenja.id"],
        email_mx_valid=True,
        whatsapp_url="https://wa.me/628123450001",
        instagram_url="https://instagram.com/kopisenja",
        facebook_url="",
        tiktok_url="",
        linkedin_url="",
        status="enriched",
    )
    repo.update_lead_meta(kafe.id, notes="Potensi kerjasama")

    bengkel, _ = repo.upsert_lead(
        {
            "business_name": "Bengkel Cepat",
            "category": "Bengkel",
            "city": "Surabaya",
            "rating": 3.7,
            "review_count": 15,
            "phone_raw": "08123450002",
            "website_url": "",
        }
    )

    with TestClient(app) as client:
        st = client.get("/api/stats").json()
        assert st["stats"]["with_website"] == 1
        assert st["stats"]["with_social"] == 1
        assert st["stats"]["high_rated"] == 1
        assert set(st["categories"]) == {"Bengkel", "Kafe"}

        assert client.get("/api/leads?category=Kafe").json()["total"] == 1
        assert client.get("/api/leads?has_website=true").json()["total"] == 1
        assert client.get("/api/leads?has_social=true&social_platform=instagram").json()["total"] == 1
        assert client.get("/api/leads?social_platform=tiktok").json()["total"] == 0
        assert client.get("/api/leads?mx_valid_only=true&has_notes=true").json()["total"] == 1
        assert client.get("/api/leads?max_rating=4.0&max_reviews=30").json()["items"][0]["id"] == bengkel.id
        assert client.get("/api/leads?enrichment_status=enriched").json()["total"] == 1

        exp = client.get("/api/export/xlsx?category=Kafe&has_social=true")
        assert exp.status_code == 200
        assert "kafe" in exp.headers["content-disposition"].lower()
        assert "punya-medsos" in exp.headers["content-disposition"].lower()

        # Lead with Instagram URL listed as Google Maps website automatically counts as social
        ig_only, _ = repo.upsert_lead(
            {
                "business_name": "Warung IG",
                "category": "Kuliner",
                "city": "Samarinda",
                "website_url": "https://www.instagram.com/warung_ig/",
            }
        )
        assert ig_only.instagram_url == "https://www.instagram.com/warung_ig/"
        assert client.get("/api/leads?has_social=true&social_platform=instagram").json()["total"] == 2
        assert client.get("/api/leads?enrichment_status=skipped").json()["total"] == 1
        assert client.get("/api/leads?enrichment_status=no_website").json()["total"] == 1

        st2 = client.get("/api/stats").json()["stats"]
        assert st2["with_website"] + st2["without_website"] == st2["total_leads"]
        assert client.get("/api/leads?has_website=true").json()["total"] == st2["with_website"]
        assert client.get("/api/leads?no_website=true").json()["total"] == st2["without_website"]

        # Filtered empty export must be rejected with 400 instead of downloading an empty file
        assert client.get("/api/export/xlsx?city=KotaTidakAda").status_code == 400
        assert client.get("/api/export/csv?city=KotaTidakAda").status_code == 400
        assert client.get("/api/export/json?city=KotaTidakAda").status_code == 400


def test_empty_database_blocks_empty_exports_and_backup(tmp_path):
    from fastapi.testclient import TestClient
    from leaddesk.main import create_app

    app = create_app(db_path=tmp_path / "empty_guards.db")
    with TestClient(app) as client:
        assert client.get("/api/export/xlsx").status_code == 400
        assert client.get("/api/export/csv").status_code == 400
        assert client.get("/api/export/json").status_code == 400
        assert client.get("/api/people/export/xlsx").status_code == 400
        assert client.get("/api/people/export/csv").status_code == 400
        assert client.get("/api/people/export/json").status_code == 400
        assert client.get("/api/backup/db").status_code == 400
