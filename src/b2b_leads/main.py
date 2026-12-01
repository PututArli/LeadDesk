from __future__ import annotations

import argparse
import os
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from b2b_leads import __version__
from b2b_leads.database import (
    LeadFilter,
    LeadRepository,
    create_db_engine,
    resolve_db_path,
    serialize_job,
    serialize_lead,
)
from b2b_leads.enricher import WebsiteEnricher
from b2b_leads.exporter import export_leads_csv, export_leads_json, export_leads_xlsx
from b2b_leads.job_manager import JobManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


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
        return Response(
            content=resolved_path.read_bytes(),
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="b2b_leads_backup.db"'},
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

        job = repo.create_job(
            keyword=payload.keyword,
            cities=cities,
            max_leads_per_city=payload.max_leads_per_city,
            headless=payload.headless,
            enrich_websites=payload.enrich_websites,
            check_mx=payload.check_mx,
        )
        manager.start_scrape_job(job.id)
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
        manager.start_enrichment_only(job_id)
        return {"job": serialize_job(job)}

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
    ) -> LeadFilter:
        return LeadFilter(
            job_id=job_id,
            city=city or None,
            search=search or None,
            has_whatsapp=has_whatsapp,
            has_email=has_email,
            no_website=no_website,
            starred_only=starred_only,
            min_rating=min_rating,
            min_reviews=min_reviews,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/leads")
    async def list_leads(
        job_id: int | None = None,
        city: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        no_website: bool = False,
        starred_only: bool = False,
        min_rating: float | None = None,
        min_reviews: int | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit, offset,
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

    @app.get("/api/export/xlsx")
    async def export_xlsx(
        job_id: int | None = None,
        city: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        no_website: bool = False,
        starred_only: bool = False,
        min_rating: float | None = None,
        min_reviews: int | None = None,
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit=5000, offset=0,
        )
        leads, _ = repo.query_leads(flt)
        content = export_leads_xlsx(leads)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="data-leads.xlsx"'},
        )

    @app.get("/api/export/csv")
    async def export_csv(
        job_id: int | None = None,
        city: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        no_website: bool = False,
        starred_only: bool = False,
        min_rating: float | None = None,
        min_reviews: int | None = None,
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit=5000, offset=0,
        )
        leads, _ = repo.query_leads(flt)
        content = export_leads_csv(leads)
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="data-leads.csv"'},
        )

    @app.get("/api/export/json")
    async def export_json(
        job_id: int | None = None,
        city: str | None = None,
        search: str | None = None,
        has_whatsapp: bool = False,
        has_email: bool = False,
        no_website: bool = False,
        starred_only: bool = False,
        min_rating: float | None = None,
        min_reviews: int | None = None,
    ):
        flt = _build_filter(
            job_id, city, search, has_whatsapp, has_email, no_website, starred_only,
            min_rating, min_reviews, limit=5000, offset=0,
        )
        leads, _ = repo.query_leads(flt)
        content = export_leads_json(leads)
        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="data-leads.json"'},
        )

    return app


app = create_app()


def _open_browser_later(url: str) -> None:
    time.sleep(1.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def cli(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m b2b_leads",
        description="Jalankan LeadDesk Pribadi di browser lokal.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host server lokal (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port server lokal (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Jangan buka browser otomatis")
    parser.add_argument("--db", default=None, help="Path file SQLite kustom")
    args = parser.parse_args(argv)

    if args.db:
        os.environ["B2B_LEADS_DB_PATH"] = args.db

    url = f"http://{args.host}:{args.port}"
    print(f"LeadDesk Pribadi berjalan di {url} (tekan Ctrl+C untuk berhenti)")
    if not args.no_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()

    uvicorn.run(
        create_app(db_path=args.db),
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    cli()
