from __future__ import annotations

import dns.resolver

from b2b_leads.validator import (
    build_dedupe_key,
    check_email_mx,
    clear_mx_cache,
    is_valid_email_syntax,
    normalize_id_phone,
    normalize_website_url,
    prioritize_emails,
)


def test_normalize_id_phone_mobile_variants():
    for raw in ("0812-3456-7890", "+62 812 3456 7890", "62081234567890", "81234567890"):
        res = normalize_id_phone(raw)
        assert res.normalized == "6281234567890"
        assert res.whatsapp_url == "https://wa.me/6281234567890"
        assert res.is_mobile_id is True


def test_normalize_id_phone_landline_and_invalid():
    landline = normalize_id_phone("(021) 555-1234")
    assert landline.normalized == "62215551234"
    assert landline.whatsapp_url == ""
    assert landline.is_mobile_id is False

    invalid = normalize_id_phone("123")
    assert invalid.normalized == ""
    assert invalid.whatsapp_url == ""


def test_email_syntax_and_prioritization():
    assert is_valid_email_syntax("sales@klinikcantik.co.id") is True
    assert is_valid_email_syntax("icon@2x.png") is False
    assert is_valid_email_syntax("test@example.com") is False
    assert is_valid_email_syntax("broken@@domain.com") is False

    ordered = prioritize_emails(
        [
            "owner@bisnis.id",
            "info@bisnis.id",
            "sales@bisnis.id",
            "SALES@bisnis.id",
            "logo@2x.webp",
        ]
    )
    assert ordered == ["sales@bisnis.id", "info@bisnis.id", "owner@bisnis.id"]


def test_check_email_mx_with_mocked_resolver(monkeypatch):
    clear_mx_cache()
    calls = {"count": 0}

    def fake_resolve(self, domain, rdtype):
        calls["count"] += 1
        assert rdtype == "MX"
        if domain == "valid-company.co.id":
            return ["10 mail.valid-company.co.id."]
        raise dns.resolver.NXDOMAIN()

    monkeypatch.setattr(dns.resolver.Resolver, "resolve", fake_resolve)

    assert check_email_mx("sales@valid-company.co.id") is True
    assert check_email_mx("admin@valid-company.co.id") is True
    assert calls["count"] == 1
    assert check_email_mx("sales@missing-domain.invalid") is False


def test_normalize_website_and_dedupe_key():
    assert normalize_website_url("klinikcantik.co.id/") == "https://klinikcantik.co.id"
    assert normalize_website_url("not a url") == ""

    key_a = build_dedupe_key("Klinik Sentosa!", "Jl. Riau No. 10", "Bandung")
    key_b = build_dedupe_key("klinik sentosa", "Jl Riau No 10", "Bandung")
    assert key_a == key_b
