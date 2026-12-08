from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, text
from sqlmodel import Field, Session, SQLModel, create_engine, select

from leaddesk.validator import (
    build_dedupe_key,
    normalize_id_phone,
    normalize_website_url,
    prioritize_emails,
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "proxies": [],
    "delay_min_sec": 1.2,
    "delay_max_sec": 3.0,
    "enrich_concurrency": 6,
    "rotate_user_agent": True,
    "default_headless": True,
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ScrapeJob(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    keyword: str = Field(index=True)
    cities_json: str = Field(default="[]")
    max_leads_per_city: int = Field(default=30)
    headless: bool = Field(default=True)
    enrich_websites: bool = Field(default=True)
    check_mx: bool = Field(default=False)
    status: str = Field(default="queued", index=True)
    total_found: int = Field(default=0)
    total_saved: int = Field(default=0)
    total_enriched: int = Field(default=0)
    progress_message: str = Field(default="Menunggu antrean")
    error_message: str = Field(default="")
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = Field(default=None)

    @property
    def cities(self) -> list[str]:
        try:
            data = json.loads(self.cities_json)
            return [str(item) for item in data if str(item).strip()]
        except ValueError:
            return []


class Lead(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: int | None = Field(default=None, foreign_key="scrapejob.id", index=True)
    business_name: str = Field(index=True)
    category: str = Field(default="")
    address: str = Field(default="")
    city: str = Field(default="", index=True)
    rating: float | None = Field(default=None, index=True)
    review_count: int = Field(default=0, index=True)
    phone_raw: str = Field(default="")
    phone_normalized: str = Field(default="", index=True)
    whatsapp_url: str = Field(default="")
    maps_url: str = Field(default="")
    website_url: str = Field(default="")
    has_website: bool = Field(default=False, index=True)
    emails_json: str = Field(default="[]")
    primary_email: str = Field(default="", index=True)
    email_mx_valid: bool | None = Field(default=None)
    instagram_url: str = Field(default="")
    facebook_url: str = Field(default="")
    tiktok_url: str = Field(default="")
    linkedin_url: str = Field(default="")
    enrichment_status: str = Field(default="pending", index=True)
    is_starred: bool = Field(default=False, index=True)
    notes: str = Field(default="")
    dedupe_key: str = Field(default="", index=True)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @property
    def emails(self) -> list[str]:
        try:
            data = json.loads(self.emails_json)
            return [str(item) for item in data if str(item).strip()]
        except ValueError:
            return []


class AppSetting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value_json: str = Field(default="null")
    updated_at: datetime = Field(default_factory=utc_now)


class PersonProfile(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    full_name: str = Field(index=True)
    username: str = Field(default="", index=True)
    role: str = Field(default="")
    company: str = Field(default="", index=True)
    location: str = Field(default="", index=True)
    primary_email: str = Field(default="", index=True)
    email_mx_valid: bool | None = Field(default=None)
    website_url: str = Field(default="")
    bio: str = Field(default="")
    profiles_json: str = Field(default="[]")
    is_starred: bool = Field(default=False, index=True)
    notes: str = Field(default="")
    dedupe_key: str = Field(default="", index=True)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @property
    def profiles(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.profiles_json)
            return data if isinstance(data, list) else []
        except ValueError:
            return []


class Investigation(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    query: str = Field(index=True)
    detected_type: str = Field(default="topic", index=True)
    headline: str = Field(default="")
    summary: str = Field(default="")
    result_json: str = Field(default="{}")
    created_at: datetime = Field(default_factory=utc_now)

    @property
    def result(self) -> dict[str, Any]:
        try:
            data = json.loads(self.result_json)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}


@dataclass
class LeadFilter:
    job_id: int | None = None
    city: str | None = None
    category: str | None = None
    search: str | None = None
    has_whatsapp: bool = False
    has_email: bool = False
    has_website: bool = False
    no_website: bool = False
    has_social: bool = False
    social_platform: str | None = None
    mx_valid_only: bool = False
    has_notes: bool = False
    enrichment_status: str | None = None
    starred_only: bool = False
    min_rating: float | None = None
    max_rating: float | None = None
    min_reviews: int | None = None
    max_reviews: int | None = None
    sort_by: str = "newest"
    limit: int = 200
    offset: int = 0


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    if db_path is not None:
        path = Path(db_path)
    else:
        env_path = os.environ.get("LEADDESK_DB_PATH")
        if env_path:
            path = Path(env_path)
        elif getattr(sys, "frozen", False):
            path = Path(sys.executable).resolve().parent / "data" / "leaddesk.db"
        else:
            path = Path.cwd() / "data" / "leaddesk.db"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        if db_path is not None:
            raise
        fallback_root = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "LeadDesk" / "data"
        fallback_root.mkdir(parents=True, exist_ok=True)
        path = fallback_root / "leaddesk.db"
    return path


def _infer_social_from_website(website_url: str) -> dict[str, str]:
    """Detect when a Google Maps website link actually points to a social media profile."""
    if not website_url:
        return {}
    lower = website_url.lower()
    if "instagram.com/" in lower and not any(x in lower for x in ("/p/", "/reel/", "/explore/", "/accounts/")):
        return {"instagram_url": website_url}
    if ("facebook.com/" in lower or "fb.com/" in lower) and not any(x in lower for x in ("/sharer", "/share", "/login")):
        return {"facebook_url": website_url}
    if "tiktok.com/@" in lower:
        return {"tiktok_url": website_url}
    if "linkedin.com/" in lower and ("/company/" in lower or "/in/" in lower):
        return {"linkedin_url": website_url}
    return {}


def _migrate_lead_columns(engine) -> None:
    """Add new personal-use columns safely when opening an older SQLite database."""
    with engine.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(lead)")).fetchall()}
        if "is_starred" not in cols:
            conn.execute(text("ALTER TABLE lead ADD COLUMN is_starred BOOLEAN DEFAULT 0"))
        if "notes" not in cols:
            conn.execute(text("ALTER TABLE lead ADD COLUMN notes TEXT DEFAULT ''"))
        # Backfill social URLs if Google Maps saved an Instagram/Facebook/TikTok/LinkedIn URL in website_url.
        rows = conn.execute(
            text(
                "SELECT id, website_url, instagram_url, facebook_url, tiktok_url, linkedin_url "
                "FROM lead WHERE website_url != ''"
            )
        ).fetchall()
        for row in rows:
            lead_id, web_url, ig, fb, tt, li = row
            inferred = _infer_social_from_website(str(web_url or ""))
            if not inferred:
                continue
            current_map = {"instagram_url": ig, "facebook_url": fb, "tiktok_url": tt, "linkedin_url": li}
            for col_name, val in inferred.items():
                if not current_map.get(col_name):
                    conn.execute(
                        text(f"UPDATE lead SET {col_name} = :val WHERE id = :lid"),
                        {"val": val, "lid": lead_id},
                    )
        conn.commit()


def create_db_engine(db_path: str | Path | None = None):
    path = resolve_db_path(db_path)
    engine = create_engine(
        f"sqlite:///{path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    SQLModel.metadata.create_all(engine)
    _migrate_lead_columns(engine)
    return engine


def serialize_job(job: ScrapeJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "keyword": job.keyword,
        "cities": job.cities,
        "max_leads_per_city": job.max_leads_per_city,
        "headless": job.headless,
        "enrich_websites": job.enrich_websites,
        "check_mx": job.check_mx,
        "status": job.status,
        "total_found": job.total_found,
        "total_saved": job.total_saved,
        "total_enriched": job.total_enriched,
        "progress_message": job.progress_message,
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def serialize_lead(lead: Lead) -> dict[str, Any]:
    return {
        "id": lead.id,
        "job_id": lead.job_id,
        "business_name": lead.business_name,
        "category": lead.category,
        "address": lead.address,
        "city": lead.city,
        "rating": lead.rating,
        "review_count": lead.review_count,
        "phone_raw": lead.phone_raw,
        "phone_normalized": lead.phone_normalized,
        "whatsapp_url": lead.whatsapp_url,
        "maps_url": lead.maps_url,
        "website_url": lead.website_url,
        "has_website": lead.has_website,
        "emails": lead.emails,
        "primary_email": lead.primary_email,
        "email_mx_valid": lead.email_mx_valid,
        "instagram_url": lead.instagram_url,
        "facebook_url": lead.facebook_url,
        "tiktok_url": lead.tiktok_url,
        "linkedin_url": lead.linkedin_url,
        "enrichment_status": lead.enrichment_status,
        "is_starred": bool(lead.is_starred),
        "notes": lead.notes or "",
        "created_at": lead.created_at.isoformat() if lead.created_at else None,
        "updated_at": lead.updated_at.isoformat() if lead.updated_at else None,
    }


def serialize_person(person: PersonProfile) -> dict[str, Any]:
    return {
        "id": person.id,
        "full_name": person.full_name,
        "username": person.username,
        "role": person.role,
        "company": person.company,
        "location": person.location,
        "primary_email": person.primary_email,
        "email_mx_valid": person.email_mx_valid,
        "website_url": person.website_url,
        "bio": person.bio,
        "profiles": person.profiles,
        "is_starred": bool(person.is_starred),
        "notes": person.notes or "",
        "created_at": person.created_at.isoformat() if person.created_at else None,
        "updated_at": person.updated_at.isoformat() if person.updated_at else None,
    }


def serialize_investigation(inv: Investigation, include_result: bool = False) -> dict[str, Any]:
    data = {
        "id": inv.id,
        "query": inv.query,
        "detected_type": inv.detected_type,
        "headline": inv.headline,
        "summary": inv.summary,
        "created_at": inv.created_at.isoformat() if inv.created_at else None,
    }
    if include_result:
        data["result"] = inv.result
    return data


class LeadRepository:
    """SQLite persistence layer with automatic lead deduplication."""

    def __init__(self, engine, db_path: Path | None = None):
        self.engine = engine
        self.db_path = db_path

    def create_job(
        self,
        keyword: str,
        cities: list[str],
        max_leads_per_city: int = 30,
        headless: bool = True,
        enrich_websites: bool = True,
        check_mx: bool = False,
    ) -> ScrapeJob:
        clean_cities = [city.strip() for city in cities if city.strip()]
        job = ScrapeJob(
            keyword=keyword.strip(),
            cities_json=json.dumps(clean_cities, ensure_ascii=False),
            max_leads_per_city=max(1, min(500, max_leads_per_city)),
            headless=headless,
            enrich_websites=enrich_websites,
            check_mx=check_mx,
            status="queued",
            progress_message="Job dibuat dan siap berjalan",
        )
        with Session(self.engine) as session:
            session.add(job)
            session.commit()
            session.refresh(job)
            return job

    def get_job(self, job_id: int) -> ScrapeJob | None:
        with Session(self.engine) as session:
            return session.get(ScrapeJob, job_id)

    def list_jobs(self, limit: int = 50) -> list[ScrapeJob]:
        with Session(self.engine) as session:
            stmt = select(ScrapeJob).order_by(ScrapeJob.created_at.desc()).limit(limit)
            return list(session.exec(stmt).all())

    def update_job(self, job_id: int, **fields: Any) -> ScrapeJob | None:
        with Session(self.engine) as session:
            job = session.get(ScrapeJob, job_id)
            if not job:
                return None
            for key, value in fields.items():
                if hasattr(job, key):
                    setattr(job, key, value)
            job.updated_at = utc_now()
            session.add(job)
            session.commit()
            session.refresh(job)
            return job

    def delete_job(self, job_id: int, delete_leads: bool = False) -> bool:
        with Session(self.engine) as session:
            job = session.get(ScrapeJob, job_id)
            if not job:
                return False
            leads = list(session.exec(select(Lead).where(Lead.job_id == job_id)).all())
            for lead in leads:
                if delete_leads:
                    session.delete(lead)
                else:
                    lead.job_id = None
                    session.add(lead)
            session.delete(job)
            session.commit()
            return True

    def upsert_lead(self, data: dict[str, Any], job_id: int | None = None) -> tuple[Lead, bool]:
        """Insert a lead or merge into an existing match by normalized phone or name+address."""
        business_name = str(data.get("business_name", "")).strip()
        if not business_name:
            raise ValueError("business_name wajib diisi")

        address = str(data.get("address", "")).strip()
        city = str(data.get("city", "")).strip()
        phone_info = normalize_id_phone(data.get("phone_raw") or data.get("phone_normalized"))
        whatsapp_url = str(data.get("whatsapp_url") or "").strip() or phone_info.whatsapp_url
        website_url = normalize_website_url(data.get("website_url"))
        has_website = bool(website_url)
        inferred_socials = _infer_social_from_website(website_url)
        social_values = {
            field: str(data.get(field, "")).strip() or inferred_socials.get(field, "")
            for field in ("instagram_url", "facebook_url", "tiktok_url", "linkedin_url")
        }
        dedupe_key = build_dedupe_key(business_name, address, city)

        raw_emails = data.get("emails") or []
        if isinstance(raw_emails, str):
            raw_emails = [raw_emails]
        emails = prioritize_emails(list(raw_emails))
        primary_email = emails[0] if emails else ""
        notes = str(data.get("notes", "")).strip()

        with Session(self.engine) as session:
            existing: Lead | None = None
            if phone_info.normalized:
                existing = session.exec(
                    select(Lead).where(Lead.phone_normalized == phone_info.normalized)
                ).first()
            if existing is None:
                existing = session.exec(
                    select(Lead).where(Lead.dedupe_key == dedupe_key)
                ).first()

            if existing is not None:
                # Merge newer non-empty fields without erasing previously enriched contacts.
                existing.category = existing.category or str(data.get("category", "")).strip()
                existing.address = existing.address or address
                existing.city = existing.city or city
                if data.get("rating") is not None:
                    existing.rating = float(data["rating"])
                if data.get("review_count"):
                    existing.review_count = max(existing.review_count, int(data["review_count"]))
                if phone_info.normalized and not existing.phone_normalized:
                    existing.phone_raw = phone_info.raw
                    existing.phone_normalized = phone_info.normalized
                if whatsapp_url and not existing.whatsapp_url:
                    existing.whatsapp_url = whatsapp_url
                if website_url and not existing.website_url:
                    existing.website_url = website_url
                    existing.has_website = True
                if data.get("maps_url") and not existing.maps_url:
                    existing.maps_url = str(data["maps_url"]).strip()

                merged_emails = prioritize_emails(existing.emails + emails)
                if merged_emails:
                    existing.emails_json = json.dumps(merged_emails)
                    existing.primary_email = merged_emails[0]
                if data.get("email_mx_valid") is not None:
                    existing.email_mx_valid = bool(data["email_mx_valid"])
                for social_field, new_val in social_values.items():
                    if new_val and not getattr(existing, social_field):
                        setattr(existing, social_field, new_val)
                if notes and not existing.notes:
                    existing.notes = notes
                if data.get("enrichment_status") and existing.enrichment_status == "pending":
                    existing.enrichment_status = str(data["enrichment_status"])
                existing.updated_at = utc_now()
                session.add(existing)
                session.commit()
                session.refresh(existing)
                return existing, False

            enrichment_status = str(
                data.get("enrichment_status") or ("pending" if has_website else "skipped")
            )
            lead = Lead(
                job_id=job_id if job_id is not None else data.get("job_id"),
                business_name=business_name,
                category=str(data.get("category", "")).strip(),
                address=address,
                city=city,
                rating=float(data["rating"]) if data.get("rating") is not None else None,
                review_count=int(data.get("review_count") or 0),
                phone_raw=phone_info.raw,
                phone_normalized=phone_info.normalized,
                whatsapp_url=whatsapp_url,
                maps_url=str(data.get("maps_url", "")).strip(),
                website_url=website_url,
                has_website=has_website,
                emails_json=json.dumps(emails),
                primary_email=primary_email,
                email_mx_valid=data.get("email_mx_valid"),
                instagram_url=social_values["instagram_url"],
                facebook_url=social_values["facebook_url"],
                tiktok_url=social_values["tiktok_url"],
                linkedin_url=social_values["linkedin_url"],
                enrichment_status=enrichment_status,
                is_starred=bool(data.get("is_starred", False)),
                notes=notes,
                dedupe_key=dedupe_key,
            )
            session.add(lead)
            session.commit()
            session.refresh(lead)
            return lead, True

    def update_lead_meta(
        self,
        lead_id: int,
        is_starred: bool | None = None,
        notes: str | None = None,
    ) -> Lead | None:
        with Session(self.engine) as session:
            lead = session.get(Lead, lead_id)
            if not lead:
                return None
            if is_starred is not None:
                lead.is_starred = bool(is_starred)
            if notes is not None:
                lead.notes = notes.strip()
            lead.updated_at = utc_now()
            session.add(lead)
            session.commit()
            session.refresh(lead)
            return lead

    def update_lead_enrichment(
        self,
        lead_id: int,
        emails: list[str],
        email_mx_valid: bool | None,
        whatsapp_url: str,
        instagram_url: str,
        facebook_url: str,
        tiktok_url: str,
        linkedin_url: str,
        status: str,
    ) -> Lead | None:
        with Session(self.engine) as session:
            lead = session.get(Lead, lead_id)
            if not lead:
                return None
            merged = prioritize_emails(lead.emails + emails)
            lead.emails_json = json.dumps(merged)
            lead.primary_email = merged[0] if merged else ""
            if email_mx_valid is not None:
                lead.email_mx_valid = email_mx_valid
            if whatsapp_url and not lead.whatsapp_url:
                lead.whatsapp_url = whatsapp_url
                if not lead.phone_normalized:
                    phone = normalize_id_phone(whatsapp_url.rsplit("/", 1)[-1])
                    if phone.normalized:
                        lead.phone_normalized = phone.normalized
            if instagram_url:
                lead.instagram_url = instagram_url
            if facebook_url:
                lead.facebook_url = facebook_url
            if tiktok_url:
                lead.tiktok_url = tiktok_url
            if linkedin_url:
                lead.linkedin_url = linkedin_url
            lead.enrichment_status = status
            lead.updated_at = utc_now()
            session.add(lead)
            session.commit()
            session.refresh(lead)
            return lead

    def get_lead(self, lead_id: int) -> Lead | None:
        with Session(self.engine) as session:
            return session.get(Lead, lead_id)

    def delete_lead(self, lead_id: int) -> bool:
        with Session(self.engine) as session:
            lead = session.get(Lead, lead_id)
            if not lead:
                return False
            session.delete(lead)
            session.commit()
            return True

    def clear_all_data(self) -> None:
        with Session(self.engine) as session:
            for lead in session.exec(select(Lead)).all():
                session.delete(lead)
            for job in session.exec(select(ScrapeJob)).all():
                session.delete(job)
            for person in session.exec(select(PersonProfile)).all():
                session.delete(person)
            for inv in session.exec(select(Investigation)).all():
                session.delete(inv)
            session.commit()

    def save_investigation(self, result: dict[str, Any]) -> Investigation:
        inv = Investigation(
            query=str(result.get("query", "")).strip(),
            detected_type=str(result.get("detected_type", "topic")),
            headline=str(result.get("headline", ""))[:200],
            summary=str(result.get("summary", ""))[:500],
            result_json=json.dumps(result, ensure_ascii=False),
        )
        with Session(self.engine) as session:
            session.add(inv)
            session.commit()
            session.refresh(inv)
            return inv

    def list_investigations(self, limit: int = 30) -> list[Investigation]:
        with Session(self.engine) as session:
            stmt = select(Investigation).order_by(Investigation.created_at.desc()).limit(limit)
            return list(session.exec(stmt).all())

    def get_investigation(self, inv_id: int) -> Investigation | None:
        with Session(self.engine) as session:
            return session.get(Investigation, inv_id)

    def delete_investigation(self, inv_id: int) -> bool:
        with Session(self.engine) as session:
            inv = session.get(Investigation, inv_id)
            if not inv:
                return False
            session.delete(inv)
            session.commit()
            return True

    def upsert_person(self, data: dict[str, Any]) -> tuple[PersonProfile, bool]:
        full_name = str(data.get("full_name", "")).strip()
        if not full_name:
            raise ValueError("full_name wajib diisi")

        username = str(data.get("username", "")).strip().lstrip("@")
        primary_email = str(data.get("primary_email", "")).strip().lower()
        company = str(data.get("company", "")).strip()
        location = str(data.get("location", "")).strip()
        website_url = normalize_website_url(data.get("website_url"))
        profiles = data.get("profiles") or []
        if not isinstance(profiles, list):
            profiles = []
        dedupe_key = build_dedupe_key(full_name, username or primary_email or company, location)

        with Session(self.engine) as session:
            existing: PersonProfile | None = None
            if primary_email:
                existing = session.exec(
                    select(PersonProfile).where(PersonProfile.primary_email == primary_email)
                ).first()
            if existing is None and username:
                existing = session.exec(
                    select(PersonProfile).where(func.lower(PersonProfile.username) == username.lower())
                ).first()
            if existing is None:
                existing = session.exec(
                    select(PersonProfile).where(PersonProfile.dedupe_key == dedupe_key)
                ).first()

            if existing is not None:
                existing.full_name = full_name or existing.full_name
                existing.username = username or existing.username
                existing.role = str(data.get("role", "")).strip() or existing.role
                existing.company = company or existing.company
                existing.location = location or existing.location
                existing.primary_email = primary_email or existing.primary_email
                if data.get("email_mx_valid") is not None:
                    existing.email_mx_valid = bool(data["email_mx_valid"])
                existing.website_url = website_url or existing.website_url
                existing.bio = str(data.get("bio", "")).strip() or existing.bio
                if profiles:
                    seen_urls = {p.get("url") for p in existing.profiles if isinstance(p, dict)}
                    merged = list(existing.profiles)
                    for item in profiles:
                        if isinstance(item, dict) and item.get("url") not in seen_urls:
                            seen_urls.add(item.get("url"))
                            merged.append(item)
                    existing.profiles_json = json.dumps(merged, ensure_ascii=False)
                if data.get("notes"):
                    existing.notes = str(data["notes"]).strip()
                existing.updated_at = utc_now()
                session.add(existing)
                session.commit()
                session.refresh(existing)
                return existing, False

            person = PersonProfile(
                full_name=full_name,
                username=username,
                role=str(data.get("role", "")).strip(),
                company=company,
                location=location,
                primary_email=primary_email,
                email_mx_valid=data.get("email_mx_valid"),
                website_url=website_url,
                bio=str(data.get("bio", "")).strip(),
                profiles_json=json.dumps(profiles, ensure_ascii=False),
                is_starred=bool(data.get("is_starred", False)),
                notes=str(data.get("notes", "")).strip(),
                dedupe_key=dedupe_key,
            )
            session.add(person)
            session.commit()
            session.refresh(person)
            return person, True

    def list_people(
        self,
        search: str | None = None,
        starred_only: bool = False,
        limit: int = 200,
    ) -> list[PersonProfile]:
        with Session(self.engine) as session:
            stmt = select(PersonProfile)
            if starred_only:
                stmt = stmt.where(PersonProfile.is_starred == True)  # noqa: E712
            if search:
                pattern = f"%{search.strip().lower()}%"
                stmt = stmt.where(
                    or_(
                        func.lower(PersonProfile.full_name).like(pattern),
                        func.lower(PersonProfile.username).like(pattern),
                        func.lower(PersonProfile.company).like(pattern),
                        func.lower(PersonProfile.location).like(pattern),
                        func.lower(PersonProfile.primary_email).like(pattern),
                        func.lower(PersonProfile.notes).like(pattern),
                    )
                )
            stmt = stmt.order_by(PersonProfile.is_starred.desc(), PersonProfile.created_at.desc()).limit(limit)
            return list(session.exec(stmt).all())

    def update_person_meta(
        self,
        person_id: int,
        is_starred: bool | None = None,
        notes: str | None = None,
    ) -> PersonProfile | None:
        with Session(self.engine) as session:
            person = session.get(PersonProfile, person_id)
            if not person:
                return None
            if is_starred is not None:
                person.is_starred = bool(is_starred)
            if notes is not None:
                person.notes = notes.strip()
            person.updated_at = utc_now()
            session.add(person)
            session.commit()
            session.refresh(person)
            return person

    def delete_person(self, person_id: int) -> bool:
        with Session(self.engine) as session:
            person = session.get(PersonProfile, person_id)
            if not person:
                return False
            session.delete(person)
            session.commit()
            return True

    def _apply_lead_filters(self, stmt, flt: LeadFilter):
        if flt.job_id is not None:
            stmt = stmt.where(Lead.job_id == flt.job_id)
        if flt.city:
            stmt = stmt.where(func.lower(Lead.city) == flt.city.strip().lower())
        if flt.category:
            stmt = stmt.where(func.lower(Lead.category) == flt.category.strip().lower())
        if flt.has_whatsapp:
            stmt = stmt.where(or_(Lead.whatsapp_url != "", Lead.phone_normalized != ""))
        if flt.has_email:
            stmt = stmt.where(Lead.primary_email != "")
        if flt.has_website:
            stmt = stmt.where(Lead.has_website == True, Lead.website_url != "")  # noqa: E712
        if flt.no_website:
            stmt = stmt.where(or_(Lead.has_website == False, Lead.website_url == "", Lead.website_url == None))  # noqa: E711, E712
        if flt.has_social:
            stmt = stmt.where(
                or_(
                    Lead.instagram_url != "",
                    Lead.facebook_url != "",
                    Lead.tiktok_url != "",
                    Lead.linkedin_url != "",
                )
            )
        if flt.social_platform:
            plat = flt.social_platform.strip().lower()
            if plat == "instagram":
                stmt = stmt.where(Lead.instagram_url != "")
            elif plat == "facebook":
                stmt = stmt.where(Lead.facebook_url != "")
            elif plat == "tiktok":
                stmt = stmt.where(Lead.tiktok_url != "")
            elif plat == "linkedin":
                stmt = stmt.where(Lead.linkedin_url != "")
        if flt.mx_valid_only:
            stmt = stmt.where(Lead.email_mx_valid == True)  # noqa: E712
        if flt.has_notes:
            stmt = stmt.where(Lead.notes != "")
        if flt.enrichment_status:
            estatus = flt.enrichment_status.strip().lower()
            if estatus in ("skipped", "no_website"):
                stmt = stmt.where(
                    or_(
                        func.lower(Lead.enrichment_status).in_(["skipped", "no_website"]),
                        Lead.has_website == False,  # noqa: E712
                    )
                )
            else:
                stmt = stmt.where(func.lower(Lead.enrichment_status) == estatus)
        if flt.starred_only:
            stmt = stmt.where(Lead.is_starred == True)  # noqa: E712
        if flt.min_rating is not None:
            stmt = stmt.where(Lead.rating != None, Lead.rating >= flt.min_rating)  # noqa: E711
        if flt.max_rating is not None:
            stmt = stmt.where(Lead.rating != None, Lead.rating <= flt.max_rating)  # noqa: E711
        if flt.min_reviews is not None:
            stmt = stmt.where(Lead.review_count >= flt.min_reviews)
        if flt.max_reviews is not None:
            stmt = stmt.where(Lead.review_count <= flt.max_reviews)
        if flt.search:
            pattern = f"%{flt.search.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(Lead.business_name).like(pattern),
                    func.lower(Lead.category).like(pattern),
                    func.lower(Lead.address).like(pattern),
                    func.lower(Lead.primary_email).like(pattern),
                    func.lower(Lead.phone_normalized).like(pattern),
                    func.lower(Lead.website_url).like(pattern),
                    func.lower(Lead.notes).like(pattern),
                )
            )
        return stmt

    def query_leads(self, flt: LeadFilter) -> tuple[list[Lead], int]:
        with Session(self.engine) as session:
            count_stmt = self._apply_lead_filters(select(func.count()).select_from(Lead), flt)
            total = int(session.exec(count_stmt).one())

            items_stmt = self._apply_lead_filters(select(Lead), flt)
            if flt.sort_by == "name":
                order_cols = (Lead.is_starred.desc(), func.lower(Lead.business_name).asc())
            elif flt.sort_by == "rating":
                order_cols = (Lead.is_starred.desc(), Lead.rating.desc(), Lead.review_count.desc())
            elif flt.sort_by == "rating_asc":
                order_cols = (Lead.is_starred.desc(), Lead.rating.asc(), Lead.review_count.asc())
            elif flt.sort_by == "reviews":
                order_cols = (Lead.is_starred.desc(), Lead.review_count.desc(), Lead.rating.desc())
            elif flt.sort_by == "oldest":
                order_cols = (Lead.is_starred.desc(), Lead.created_at.asc())
            else:
                order_cols = (Lead.is_starred.desc(), Lead.created_at.desc())

            items_stmt = (
                items_stmt.order_by(*order_cols)
                .offset(max(0, flt.offset))
                .limit(max(1, min(5000, flt.limit)))
            )
            items = list(session.exec(items_stmt).all())
            return items, total

    def get_job_leads_for_enrichment(self, job_id: int, only_pending: bool = True) -> list[Lead]:
        with Session(self.engine) as session:
            stmt = select(Lead).where(Lead.job_id == job_id, Lead.has_website == True)  # noqa: E712
            if only_pending:
                stmt = stmt.where(Lead.enrichment_status.in_(["pending", "failed"]))
            return list(session.exec(stmt).all())

    def list_cities(self) -> list[str]:
        with Session(self.engine) as session:
            rows = session.exec(
                select(Lead.city).where(Lead.city != "").distinct().order_by(Lead.city)
            ).all()
            return [str(city) for city in rows if city]

    def list_categories(self) -> list[str]:
        with Session(self.engine) as session:
            rows = session.exec(
                select(Lead.category).where(Lead.category != "").distinct().order_by(Lead.category)
            ).all()
            return [str(cat) for cat in rows if cat]

    def get_stats(self) -> dict[str, int]:
        with Session(self.engine) as session:
            total_leads = int(session.exec(select(func.count()).select_from(Lead)).one())
            with_whatsapp = int(
                session.exec(
                    select(func.count())
                    .select_from(Lead)
                    .where(or_(Lead.whatsapp_url != "", Lead.phone_normalized != ""))
                ).one()
            )
            with_email = int(
                session.exec(
                    select(func.count())
                    .select_from(Lead)
                    .where(Lead.primary_email != "")
                ).one()
            )
            with_website = int(
                session.exec(
                    select(func.count())
                    .select_from(Lead)
                    .where(Lead.has_website == True, Lead.website_url != "")  # noqa: E712
                ).one()
            )
            without_website = int(
                session.exec(
                    select(func.count())
                    .select_from(Lead)
                    .where(or_(Lead.has_website == False, Lead.website_url == "", Lead.website_url == None))  # noqa: E711, E712
                ).one()
            )
            with_social = int(
                session.exec(
                    select(func.count())
                    .select_from(Lead)
                    .where(
                        or_(
                            Lead.instagram_url != "",
                            Lead.facebook_url != "",
                            Lead.tiktok_url != "",
                            Lead.linkedin_url != "",
                        )
                    )
                ).one()
            )
            high_rated = int(
                session.exec(
                    select(func.count())
                    .select_from(Lead)
                    .where(Lead.rating != None, Lead.rating >= 4.5)  # noqa: E711
                ).one()
            )
            starred = int(
                session.exec(
                    select(func.count())
                    .select_from(Lead)
                    .where(Lead.is_starred == True)  # noqa: E712
                ).one()
            )
            total_jobs = int(session.exec(select(func.count()).select_from(ScrapeJob)).one())
            running_jobs = int(
                session.exec(
                    select(func.count())
                    .select_from(ScrapeJob)
                    .where(ScrapeJob.status.in_(["running", "paused", "queued"]))
                ).one()
            )
            total_people = int(session.exec(select(func.count()).select_from(PersonProfile)).one())
            total_investigations = int(session.exec(select(func.count()).select_from(Investigation)).one())
            return {
                "total_leads": total_leads,
                "with_whatsapp": with_whatsapp,
                "with_email": with_email,
                "with_website": with_website,
                "without_website": without_website,
                "with_social": with_social,
                "high_rated": high_rated,
                "starred": starred,
                "total_people": total_people,
                "total_investigations": total_investigations,
                "total_jobs": total_jobs,
                "running_jobs": running_jobs,
            }

    def get_settings(self) -> dict[str, Any]:
        merged = dict(DEFAULT_SETTINGS)
        with Session(self.engine) as session:
            rows = session.exec(select(AppSetting)).all()
            for row in rows:
                if row.key not in DEFAULT_SETTINGS:
                    continue
                try:
                    merged[row.key] = json.loads(row.value_json)
                except ValueError:
                    continue
        return merged

    def save_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with Session(self.engine) as session:
            for key, value in updates.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                encoded = json.dumps(value, ensure_ascii=False)
                row = session.get(AppSetting, key)
                if row is None:
                    row = AppSetting(key=key, value_json=encoded)
                else:
                    row.value_json = encoded
                    row.updated_at = utc_now()
                session.add(row)
            session.commit()
        return self.get_settings()
