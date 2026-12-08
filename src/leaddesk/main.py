from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from leaddesk import __version__
from leaddesk.database import (
    LeadFilter,
    LeadRepository,
    create_db_engine,
    resolve_db_path,
    serialize_investigation,
    serialize_job,
    serialize_lead,
    serialize_person,
)
from leaddesk.deep_search import DeepSearchEngine
from leaddesk.enricher import WebsiteEnricher
from leaddesk.exporter import (
    build_investigation_export_filename,
    build_leads_export_filename,
    build_people_export_filename,
    export_investigation_json,
    export_investigation_xlsx,
    export_leads_csv,
    export_leads_json,
    export_leads_xlsx,
    export_people_csv,
    export_people_json,
    export_people_xlsx,
)
from leaddesk.job_manager import JobManager
from leaddesk.people_finder import PeopleFinder

def _resolve_static_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "leaddesk" / "static"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()


class CreateJobRequest(BaseModel):
    keyword: str = Field(min_length=2, max_length=120)
    cities: list[str] = Field(min_length=1)
    max_leads_per_city: int = Field(default=30, ge=1, le=500)
    headless: bool = True
    enrich_websites: bool = True
    check_mx: bool = False


class CreateLeadRequest(BaseModel):
    business_name: str = Field(min_length=1, max_length=200)
    category: str = ""
    address: str = ""
    city: str = ""
    rating: float | None = Field(default=None, ge=0.0, le=5.0)
    review_count: int = Field(default=0, ge=0)
    phone_raw: str = ""
    maps_url: str = ""
    website_url: str = ""
    emails: list[str] = Field(default_factory=list)
    notes: str = ""


class UpdateLeadMetaRequest(BaseModel):
    is_starred: bool | None = None
    notes: str | None = Field(default=None, max_length=1000)


class EnrichUrlRequest(BaseModel):
    url: str = Field(min_length=3, max_length=500)
    check_mx: bool = False


class UpdateSettingsRequest(BaseModel):
    proxies: list[str] | None = None
    delay_min_sec: float | None = Field(default=None, ge=0.2, le=30.0)
    delay_max_sec: float | None = Field(default=None, ge=0.2, le=60.0)
    enrich_concurrency: int | None = Field(default=None, ge=1, le=20)
    rotate_user_agent: bool | None = None
    default_headless: bool | None = None


class PeopleLookupRequest(BaseModel):
    full_name: str = ""
    username: str = ""
    email: str = ""
    domain: str = ""
    company: str = ""
    city: str = ""
    check_mx: bool = True


class SavePersonRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    username: str = ""
    role: str = ""
    company: str = ""
    location: str = ""
    primary_email: str = ""
    email_mx_valid: bool | None = None
    website_url: str = ""
    bio: str = ""
    profiles: list[dict] = Field(default_factory=list)
    notes: str = ""


class UpdatePersonMetaRequest(BaseModel):
    is_starred: bool | None = None
    notes: str | None = Field(default=None, max_length=1000)


class DeepSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    mode: str = Field(default="auto")


def create_app(db_path: str | Path | None = None) -> FastAPI:
    resolved_path = resolve_db_path(db_path)
    engine = create_db_engine(resolved_path)
    repo = LeadRepository(engine, db_path=resolved_path)
    manager = JobManager(repo)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await manager.shutdown()

    app = FastAPI(
        title="LeadDesk Pribadi",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.repo = repo
    app.state.manager = manager

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def no_stale_ui_cache(request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.get("/", include_in_schema=False)
    async def serve_dashboard():
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Dashboard UI tidak ditemukan")
        return FileResponse(index_file)

    @app.get("/api/health")
    async def health():
        return {
            "status": "ok",
            "version": __version__,
            "mode": "personal-free",
            "db_path": str(resolved_path),
        }

    @app.get("/api/stats")
    async def get_stats():
        return {
            "stats": repo.get_stats(),
            "cities": repo.list_cities(),
            "categories": repo.list_categories(),
        }

    @app.get("/api/settings")
    async def get_settings():
        return repo.get_settings()

    @app.put("/api/settings")
    async def update_settings(payload: UpdateSettingsRequest):
        updates = payload.model_dump(exclude_none=True)
        if "proxies" in updates:
            updates["proxies"] = [p.strip() for p in updates["proxies"] if p.strip()]
        if "delay_min_sec" in updates and "delay_max_sec" in updates:
            if updates["delay_max_sec"] < updates["delay_min_sec"]:
                updates["delay_max_sec"] = updates["delay_min_sec"]
        return repo.save_settings(updates)

    @app.get("/api/backup/db")
    async def download_database_backup():
        if not resolved_path.exists():
            raise HTTPException(status_code=404, detail="File database belum tersedia")
        st = repo.get_stats()
        total_records = (
            st.get("total_leads", 0)
            + st.get("total_people", 0)
            + st.get("total_jobs", 0)
            + st.get("total_investigations", 0)
        )
        if total_records == 0:
            raise HTTPException(status_code=400, detail="Database masih kosong, belum ada data untuk di-backup.")
        stamp = datetime.now().strftime("%Y%m%d")
        return Response(
            content=resolved_path.read_bytes(),
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="leaddesk-backup-{stamp}.db"'},
        )

    @app.delete("/api/data/reset")
    async def reset_all_data():
        await manager.shutdown()
        repo.clear_all_data()
        return {"reset": True, "stats": repo.get_stats()}

    @app.get("/api/jobs")
    async def list_jobs(limit: int = Query(default=50, ge=1, le=200)):
        jobs = repo.list_jobs(limit=limit)
        return {"items": [serialize_job(job) for job in jobs]}

    @app.post("/api/jobs", status_code=201)
    async def create_job(payload: CreateJobRequest):
        cities = [c.strip() for c in payload.cities if c.strip()]
        if not cities:
            raise HTTPException(status_code=422, detail="Masukkan minimal satu kota tujuan")

        active_id = manager.get_active_job_id()
        if active_id is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Proses scraping #{active_id} masih berjalan. Hentikan atau tunggu selesai terlebih dahulu.",
            )

        job = repo.create_job(
            keyword=payload.keyword,
            cities=cities,
            max_leads_per_city=payload.max_leads_per_city,
            headless=payload.headless,
            enrich_websites=payload.enrich_websites,
            check_mx=payload.check_mx,
        )
        try:
            manager.start_scrape_job(job.id)
        except RuntimeError as exc:
            repo.delete_job(job.id, delete_leads=False)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"job": serialize_job(job)}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: int):
        job = repo.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job tidak ditemukan")
        return {
            "job": serialize_job(job),
            "logs": manager.get_logs(job_id),
        }

    @app.post("/api/jobs/{job_id}/pause")
    async def pause_job(job_id: int):
        if not await manager.pause_job(job_id):
            raise HTTPException(status_code=409, detail="Job tidak sedang berjalan")
        return {"job": serialize_job(repo.get_job(job_id))}

    @app.post("/api/jobs/{job_id}/resume")
    async def resume_job(job_id: int):
        if not await manager.resume_job(job_id):
            raise HTTPException(status_code=409, detail="Job tidak sedang dijeda")
        return {"job": serialize_job(repo.get_job(job_id))}

    @app.post("/api/jobs/{job_id}/stop")
    async def stop_job(job_id: int):
        if not await manager.stop_job(job_id):
            raise HTTPException(status_code=409, detail="Job tidak dapat dihentikan")
        return {"job": serialize_job(repo.get_job(job_id))}

    @app.post("/api/jobs/{job_id}/enrich")
    async def enrich_job(job_id: int):
        job = repo.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job tidak ditemukan")
        active_id = manager.get_active_job_id()
        if active_id is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Proses #{active_id} masih aktif. Hentikan atau tunggu selesai terlebih dahulu.",
            )
        try:
            manager.start_enrichment_only(job_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"job": serialize_job(repo.get_job(job_id) or job)}

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: int, delete_leads: bool = Query(default=False)):
        await manager.stop_job(job_id)
        if not repo.delete_job(job_id, delete_leads=delete_leads):
            raise HTTPException(status_code=404, detail="Job tidak ditemukan")
        return {"deleted": True, "job_id": job_id}

    @app.get("/api/events")
    async def stream_all_events():
        return StreamingResponse(
            manager.event_stream(job_id=None),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/jobs/{job_id}/events")
    async def stream_job_events(job_id: int):
        if not repo.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job tidak ditemukan")
        return StreamingResponse(
            manager.event_stream(job_id=job_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    def _build_filter(
        job_id: int | None,
        city: str | None,
        search: str | None,
        has_whatsapp: bool,
        has_email: bool,
        no_website: bool,
        starred_only: bool,
        min_rating: float | None,
        min_reviews: int | None,
        limit: int,
        offset: int,
        sort_by: str = "newest",
        category: str | None = None,
        has_website: bool = False,
        has_social: bool = False,
        social_platform: str | None = None,
        mx_valid_only: bool = False,
        has_notes: bool = False,
        enrichment_status: str | None = None,
        max_rating: float | None = None,
        max_reviews: int | None = None,
    ) -> LeadFilter:
        return LeadFilter(
            job_id=job_id,
            city=city or None,
            category=category or None,
            search=search or None,
            has_whatsapp=has_whatsapp,
            has_email=has_email,
            has_website=has_website,
            no_website=no_website,
            has_social=has_social,
            social_platform=social_platform or None,
            mx_valid_only=mx_valid_only,
            has_notes=has_notes,
            enrichment_status=enrichment_status or None,
            starred_only=starred_only,
            min_rating=min_rating,
            max_rating=max_rating,
            min_reviews=min_reviews,
            max_reviews=max_reviews,
            sort_by=sort_by,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/leads")
    async def list_leads(
        job_id: int | None = None,
        city: str | None = None,
        category: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        has_website: bool = False,
        no_website: bool = False,
        has_social: bool = False,
        social_platform: str | None = None,
        mx_valid_only: bool = False,
        has_notes: bool = False,
        enrichment_status: str | None = None,
        starred_only: bool = False,
        min_rating: float | None = None,
        max_rating: float | None = None,
        min_reviews: int | None = None,
        max_reviews: int | None = None,
        sort_by: str = Query(default="newest"),
        limit: int = Query(default=100, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit, offset,
            sort_by=sort_by,
            category=category,
            has_website=has_website,
            has_social=has_social,
            social_platform=social_platform,
            mx_valid_only=mx_valid_only,
            has_notes=has_notes,
            enrichment_status=enrichment_status,
            max_rating=max_rating,
            max_reviews=max_reviews,
        )
        leads, total = repo.query_leads(flt)
        return {
            "items": [serialize_lead(lead) for lead in leads],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.post("/api/leads", status_code=201)
    async def create_lead_manual(payload: CreateLeadRequest):
        lead, created = repo.upsert_lead(payload.model_dump())
        return {
            "lead": serialize_lead(lead),
            "created": created,
            "stats": repo.get_stats(),
        }

    @app.patch("/api/leads/{lead_id}")
    async def update_lead_meta(lead_id: int, payload: UpdateLeadMetaRequest):
        updated = repo.update_lead_meta(
            lead_id=lead_id,
            is_starred=payload.is_starred,
            notes=payload.notes,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Lead tidak ditemukan")
        return {"lead": serialize_lead(updated), "stats": repo.get_stats()}

    @app.post("/api/leads/{lead_id}/enrich")
    async def enrich_single_lead(lead_id: int, check_mx: bool = Query(default=True)):
        lead = repo.get_lead(lead_id)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead tidak ditemukan")
        if not lead.website_url:
            raise HTTPException(status_code=400, detail="Lead ini tidak memiliki website")
        settings = repo.get_settings()
        enricher = WebsiteEnricher(
            proxies=settings.get("proxies") or [],
            rotate_user_agent=bool(settings.get("rotate_user_agent", True)),
        )
        res = await enricher.enrich_url(lead.website_url, check_mx=check_mx)
        updated = repo.update_lead_enrichment(
            lead_id=lead.id,
            emails=res.emails,
            email_mx_valid=res.email_mx_valid,
            whatsapp_url=res.whatsapp_url,
            instagram_url=res.instagram_url,
            facebook_url=res.facebook_url,
            tiktok_url=res.tiktok_url,
            linkedin_url=res.linkedin_url,
            status=res.status,
        )
        return {"lead": serialize_lead(updated), "enrichment": res.__dict__}

    @app.delete("/api/leads/{lead_id}")
    async def delete_lead(lead_id: int):
        if not repo.delete_lead(lead_id):
            raise HTTPException(status_code=404, detail="Lead tidak ditemukan")
        return {"deleted": True, "lead_id": lead_id, "stats": repo.get_stats()}

    @app.post("/api/tools/enrich-url")
    async def tool_enrich_url(payload: EnrichUrlRequest):
        settings = repo.get_settings()
        enricher = WebsiteEnricher(
            proxies=settings.get("proxies") or [],
            rotate_user_agent=bool(settings.get("rotate_user_agent", True)),
        )
        res = await enricher.enrich_url(payload.url, check_mx=payload.check_mx)
        return res.__dict__

    def _resolve_export_job(job_id: int | None, leads: list) -> object | None:
        if job_id is not None:
            return repo.get_job(job_id)
        lead_job_ids = {lead.job_id for lead in leads if lead.job_id is not None}
        if len(lead_job_ids) == 1:
            return repo.get_job(next(iter(lead_job_ids)))
        return None

    @app.get("/api/export/xlsx")
    async def export_xlsx(
        job_id: int | None = None,
        city: str | None = None,
        category: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        has_website: bool = False,
        no_website: bool = False,
        has_social: bool = False,
        social_platform: str | None = None,
        mx_valid_only: bool = False,
        has_notes: bool = False,
        enrichment_status: str | None = None,
        starred_only: bool = False,
        min_rating: float | None = None,
        max_rating: float | None = None,
        min_reviews: int | None = None,
        max_reviews: int | None = None,
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit=5000, offset=0,
            category=category, has_website=has_website, has_social=has_social,
            social_platform=social_platform, mx_valid_only=mx_valid_only,
            has_notes=has_notes, enrichment_status=enrichment_status,
            max_rating=max_rating, max_reviews=max_reviews,
        )
        leads, _ = repo.query_leads(flt)
        if not leads:
            raise HTTPException(status_code=400, detail="Tidak ada data bisnis yang cocok untuk diekspor.")
        content = export_leads_xlsx(leads)
        filename = build_leads_export_filename(
            "xlsx",
            leads=leads,
            job=_resolve_export_job(job_id, leads),
            city=city,
            category=category,
            search=search,
            starred_only=starred_only,
            has_whatsapp=has_whatsapp,
            has_email=has_email,
            has_website=has_website,
            no_website=no_website,
            has_social=has_social,
            social_platform=social_platform,
            mx_valid_only=mx_valid_only,
        )
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/export/csv")
    async def export_csv(
        job_id: int | None = None,
        city: str | None = None,
        category: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        has_website: bool = False,
        no_website: bool = False,
        has_social: bool = False,
        social_platform: str | None = None,
        mx_valid_only: bool = False,
        has_notes: bool = False,
        enrichment_status: str | None = None,
        starred_only: bool = False,
        min_rating: float | None = None,
        max_rating: float | None = None,
        min_reviews: int | None = None,
        max_reviews: int | None = None,
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit=5000, offset=0,
            category=category, has_website=has_website, has_social=has_social,
            social_platform=social_platform, mx_valid_only=mx_valid_only,
            has_notes=has_notes, enrichment_status=enrichment_status,
            max_rating=max_rating, max_reviews=max_reviews,
        )
        leads, _ = repo.query_leads(flt)
        if not leads:
            raise HTTPException(status_code=400, detail="Tidak ada data bisnis yang cocok untuk diekspor.")
        content = export_leads_csv(leads)
        filename = build_leads_export_filename(
            "csv",
            leads=leads,
            job=_resolve_export_job(job_id, leads),
            city=city,
            category=category,
            search=search,
            starred_only=starred_only,
            has_whatsapp=has_whatsapp,
            has_email=has_email,
            has_website=has_website,
            no_website=no_website,
            has_social=has_social,
            social_platform=social_platform,
            mx_valid_only=mx_valid_only,
        )
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/export/json")
    async def export_json(
        job_id: int | None = None,
        city: str | None = None,
        category: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        has_website: bool = False,
        no_website: bool = False,
        has_social: bool = False,
        social_platform: str | None = None,
        mx_valid_only: bool = False,
        has_notes: bool = False,
        enrichment_status: str | None = None,
        starred_only: bool = False,
        min_rating: float | None = None,
        max_rating: float | None = None,
        min_reviews: int | None = None,
        max_reviews: int | None = None,
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit=5000, offset=0,
            category=category, has_website=has_website, has_social=has_social,
            social_platform=social_platform, mx_valid_only=mx_valid_only,
            has_notes=has_notes, enrichment_status=enrichment_status,
            max_rating=max_rating, max_reviews=max_reviews,
        )
        leads, _ = repo.query_leads(flt)
        if not leads:
            raise HTTPException(status_code=400, detail="Tidak ada data bisnis yang cocok untuk diekspor.")
        content = export_leads_json(leads)
        filename = build_leads_export_filename(
            "json",
            leads=leads,
            job=_resolve_export_job(job_id, leads),
            city=city,
            category=category,
            search=search,
            starred_only=starred_only,
            has_whatsapp=has_whatsapp,
            has_email=has_email,
            has_website=has_website,
            no_website=no_website,
            has_social=has_social,
            social_platform=social_platform,
            mx_valid_only=mx_valid_only,
        )
        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.post("/api/people/lookup")
    async def lookup_person_public(payload: PeopleLookupRequest):
        if not any(
            [
                payload.full_name.strip(),
                payload.username.strip(),
                payload.email.strip(),
                payload.domain.strip(),
            ]
        ):
            raise HTTPException(
                status_code=422,
                detail="Isi minimal satu kolom: Nama, Username, Email, atau Domain website.",
            )
        settings = repo.get_settings()
        finder = PeopleFinder(rotate_user_agent=bool(settings.get("rotate_user_agent", True)))
        return await finder.lookup(
            full_name=payload.full_name,
            username=payload.username,
            email=payload.email,
            domain=payload.domain,
            company=payload.company,
            city=payload.city,
            check_mx=payload.check_mx,
        )

    @app.get("/api/people")
    async def list_people(
        search: str | None = None,
        starred_only: bool = False,
        limit: int = Query(default=200, ge=1, le=1000),
    ):
        items = repo.list_people(search=search, starred_only=starred_only, limit=limit)
        return {"items": [serialize_person(p) for p in items], "total": len(items)}

    @app.post("/api/people", status_code=201)
    async def save_person(payload: SavePersonRequest):
        person, created = repo.upsert_person(payload.model_dump())
        return {"person": serialize_person(person), "created": created, "stats": repo.get_stats()}

    @app.patch("/api/people/{person_id}")
    async def update_person(person_id: int, payload: UpdatePersonMetaRequest):
        updated = repo.update_person_meta(
            person_id=person_id,
            is_starred=payload.is_starred,
            notes=payload.notes,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Profil tidak ditemukan")
        return {"person": serialize_person(updated), "stats": repo.get_stats()}

    @app.delete("/api/people/{person_id}")
    async def delete_person(person_id: int):
        if not repo.delete_person(person_id):
            raise HTTPException(status_code=404, detail="Profil tidak ditemukan")
        return {"deleted": True, "person_id": person_id, "stats": repo.get_stats()}

    @app.get("/api/people/export/xlsx")
    async def export_people_to_xlsx(search: str | None = None, starred_only: bool = False):
        items = repo.list_people(search=search, starred_only=starred_only, limit=5000)
        if not items:
            raise HTTPException(status_code=400, detail="Tidak ada profil tersimpan yang cocok untuk diekspor.")
        filename = build_people_export_filename("xlsx", people=items, search=search, starred_only=starred_only)
        return Response(
            content=export_people_xlsx(items),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/people/export/csv")
    async def export_people_to_csv(search: str | None = None, starred_only: bool = False):
        items = repo.list_people(search=search, starred_only=starred_only, limit=5000)
        if not items:
            raise HTTPException(status_code=400, detail="Tidak ada profil tersimpan yang cocok untuk diekspor.")
        filename = build_people_export_filename("csv", people=items, search=search, starred_only=starred_only)
        return Response(
            content=export_people_csv(items),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/people/export/json")
    async def export_people_to_json(search: str | None = None, starred_only: bool = False):
        items = repo.list_people(search=search, starred_only=starred_only, limit=5000)
        if not items:
            raise HTTPException(status_code=400, detail="Tidak ada profil tersimpan yang cocok untuk diekspor.")
        filename = build_people_export_filename("json", people=items, search=search, starred_only=starred_only)
        return Response(
            content=export_people_json(items),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/search/global")
    async def global_search(q: str = Query(default="", max_length=120)):
        query = q.strip()
        leads, _ = repo.query_leads(LeadFilter(search=query or None, limit=6))
        people = repo.list_people(search=query or None, limit=6)
        return {
            "leads": [serialize_lead(item) for item in leads],
            "people": [serialize_person(item) for item in people],
        }

    @app.post("/api/deep/search")
    async def deep_search(payload: DeepSearchRequest):
        if not payload.query.strip():
            raise HTTPException(status_code=422, detail="Kolom pencarian tidak boleh kosong")
        engine = DeepSearchEngine(repo=repo)
        result = await engine.investigate(payload.query, mode=payload.mode)
        saved = repo.save_investigation(result)
        return {
            "investigation": serialize_investigation(saved, include_result=False),
            "result": result,
        }

    @app.get("/api/deep/stream")
    async def deep_search_stream(
        q: str = Query(min_length=1, max_length=300),
        mode: str = Query(default="auto"),
    ):
        if not q.strip():
            raise HTTPException(status_code=422, detail="Kolom pencarian tidak boleh kosong")
        queue: asyncio.Queue[dict | None] = asyncio.Queue()

        async def on_progress(stage: str, message: str) -> None:
            await queue.put({"type": "progress", "stage": stage, "message": message})

        async def runner() -> None:
            try:
                engine = DeepSearchEngine(repo=repo)
                result = await engine.investigate(q, mode=mode, on_progress=on_progress)
                saved = repo.save_investigation(result)
                await queue.put(
                    {
                        "type": "complete",
                        "investigation": serialize_investigation(saved, include_result=False),
                        "result": result,
                    }
                )
            except Exception as exc:
                await queue.put({"type": "error", "message": str(exc)})
            finally:
                await queue.put(None)

        async def event_gen():
            task = asyncio.create_task(runner())
            try:
                while True:
                    event = await queue.get()
                    if event is None:
                        break
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/investigations")
    async def list_investigations(limit: int = Query(default=30, ge=1, le=100)):
        items = repo.list_investigations(limit=limit)
        return {"items": [serialize_investigation(item, include_result=False) for item in items]}

    @app.get("/api/investigations/{inv_id}")
    async def get_investigation(inv_id: int):
        inv = repo.get_investigation(inv_id)
        if not inv:
            raise HTTPException(status_code=404, detail="Riwayat investigasi tidak ditemukan")
        return serialize_investigation(inv, include_result=True)

    @app.delete("/api/investigations/{inv_id}")
    async def delete_investigation(inv_id: int):
        if not repo.delete_investigation(inv_id):
            raise HTTPException(status_code=404, detail="Riwayat investigasi tidak ditemukan")
        return {"deleted": True, "id": inv_id}

    @app.get("/api/investigations/{inv_id}/export/xlsx")
    async def export_inv_xlsx(inv_id: int):
        inv = repo.get_investigation(inv_id)
        if not inv:
            raise HTTPException(status_code=404, detail="Riwayat investigasi tidak ditemukan")
        filename = build_investigation_export_filename(inv, "xlsx")
        return Response(
            content=export_investigation_xlsx(inv.result),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/investigations/{inv_id}/export/json")
    async def export_inv_json(inv_id: int):
        inv = repo.get_investigation(inv_id)
        if not inv:
            raise HTTPException(status_code=404, detail="Riwayat investigasi tidak ditemukan")
        filename = build_investigation_export_filename(inv, "json")
        return Response(
            content=export_investigation_json(inv.result),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return app


app = create_app()


def _open_browser_later(url: str) -> None:
    time.sleep(1.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _find_available_port(host: str, preferred_port: int, max_tries: int = 20) -> int:
    for offset in range(max_tries):
        candidate = preferred_port + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, candidate))
                return candidate
            except OSError:
                continue
    return preferred_port


def cli(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m leaddesk",
        description="Jalankan LeadDesk Pribadi di browser lokal.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host server lokal (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port server lokal (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Jangan buka browser otomatis")
    parser.add_argument("--db", default=None, help="Path file SQLite kustom")
    args = parser.parse_args(argv)

    if args.db:
        os.environ["LEADDESK_DB_PATH"] = args.db

    actual_port = _find_available_port(args.host, args.port)
    if actual_port != args.port:
        print(f"[LeadDesk] Port {args.port} sedang terpakai, otomatis memakai port {actual_port}.")

    url = f"http://{args.host}:{actual_port}"
    print(f"LeadDesk berjalan di {url} (tekan Ctrl+C atau tutup jendela ini untuk berhenti)")
    if not args.no_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()

    uvicorn.run(
        create_app(db_path=args.db),
        host=args.host,
        port=actual_port,
        log_level="info",
    )


if __name__ == "__main__":
    cli()
