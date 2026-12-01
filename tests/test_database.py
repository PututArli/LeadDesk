from __future__ import annotations

from b2b_leads.database import LeadFilter, LeadRepository, create_db_engine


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
