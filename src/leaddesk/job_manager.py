from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from leaddesk.database import LeadRepository, serialize_job
from leaddesk.enricher import EnrichmentResult, WebsiteEnricher
from leaddesk.scraper_maps import GoogleMapsScraper, JobControl, ScraperConfig


class JobManager:
    """Runs background scrape and enrichment tasks and fans out SSE progress events."""

    def __init__(self, repo: LeadRepository) -> None:
        self.repo = repo
        self._tasks: dict[int, asyncio.Task[Any]] = {}
        self._controls: dict[int, JobControl] = {}
        self._logs: dict[int, deque[dict[str, str]]] = {}
        self._finalized_jobs: set[int] = set()
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=250)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def get_logs(self, job_id: int) -> list[dict[str, str]]:
        return list(self._logs.get(job_id, []))

    def get_active_job_id(self) -> int | None:
        """Return the ID of the currently running/paused job task, cleaning finished tasks."""
        finished = [jid for jid, task in self._tasks.items() if task.done()]
        for jid in finished:
            self._tasks.pop(jid, None)
            self._controls.pop(jid, None)
        for jid, task in self._tasks.items():
            if not task.done() and jid not in self._finalized_jobs:
                return jid
        return None

    async def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    async def _log(self, job_id: int, message: str) -> None:
        if job_id in self._finalized_jobs:
            return
        control = self._controls.get(job_id)
        if control is not None and control.is_stopped:
            return
        bucket = self._logs.setdefault(job_id, deque(maxlen=200))
        entry = {
            "time": datetime.now(timezone.utc).strftime("%H:%M:%S"),
            "message": message,
        }
        bucket.append(entry)
        self.repo.update_job(job_id, progress_message=message)
        await self.emit("log", {"job_id": job_id, "entry": entry})

    async def _broadcast_job(self, job_id: int) -> None:
        job = self.repo.get_job(job_id)
        if job:
            await self.emit(
                "job_update",
                {
                    "job": serialize_job(job),
                    "stats": self.repo.get_stats(),
                    "cities": self.repo.list_cities(),
                    "categories": self.repo.list_categories(),
                },
            )

    def start_scrape_job(self, job_id: int) -> None:
        active_id = self.get_active_job_id()
        if active_id is not None:
            raise RuntimeError(
                f"Masih ada proses scraping/enrichment aktif (#{active_id}). Hentikan atau tunggu selesai terlebih dahulu."
            )
        self._finalized_jobs.discard(job_id)
        control = JobControl()
        self._controls[job_id] = control
        self._logs[job_id] = deque(maxlen=200)
        self._tasks[job_id] = asyncio.create_task(self._run_full_job(job_id, control))

    def start_enrichment_only(self, job_id: int) -> None:
        active_id = self.get_active_job_id()
        if active_id is not None:
            raise RuntimeError(
                f"Masih ada proses aktif (#{active_id}). Hentikan atau tunggu selesai sebelum menjalankan enrichment ulang."
            )
        self._finalized_jobs.discard(job_id)
        control = JobControl()
        self._controls[job_id] = control
        self._logs[job_id] = deque(maxlen=200)
        self._tasks[job_id] = asyncio.create_task(self._run_enrichment_only(job_id, control))

    async def pause_job(self, job_id: int) -> bool:
        control = self._controls.get(job_id)
        if not control or control.is_stopped or control.is_paused or job_id in self._finalized_jobs:
            return False
        control.pause()
        self.repo.update_job(job_id, status="paused", progress_message="Job dijeda oleh pengguna")
        await self._broadcast_job(job_id)
        return True

    async def resume_job(self, job_id: int) -> bool:
        control = self._controls.get(job_id)
        if not control or control.is_stopped or not control.is_paused or job_id in self._finalized_jobs:
            return False
        control.resume()
        self.repo.update_job(job_id, status="running", progress_message="Melanjutkan job")
        await self._broadcast_job(job_id)
        return True

    async def stop_job(self, job_id: int) -> bool:
        if job_id in self._finalized_jobs:
            return False
        control = self._controls.get(job_id)
        task = self._tasks.get(job_id)
        if not control and (not task or task.done()):
            job = self.repo.get_job(job_id)
            if job and job.status in ("queued", "running", "paused"):
                self._finalized_jobs.add(job_id)
                self.repo.update_job(
                    job_id,
                    status="stopped",
                    progress_message="Job dihentikan",
                    finished_at=datetime.now(timezone.utc),
                )
                await self._broadcast_job(job_id)
                return True
            return False

        self._finalized_jobs.add(job_id)
        if control:
            control.stop()
        self._controls.pop(job_id, None)
        if task and not task.done():
            task.cancel()
        self.repo.update_job(
            job_id,
            status="stopped",
            progress_message="Job dihentikan oleh pengguna",
            finished_at=datetime.now(timezone.utc),
        )
        await self._broadcast_job(job_id)
        return True

    async def shutdown(self) -> None:
        for jid, control in list(self._controls.items()):
            self._finalized_jobs.add(jid)
            control.stop()
        tasks = [task for task in self._tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._controls.clear()
        self._logs.clear()

    async def _run_full_job(self, job_id: int, control: JobControl) -> None:
        job = self.repo.get_job(job_id)
        if not job:
            return
        settings = self.repo.get_settings()
        self.repo.update_job(job_id, status="running", progress_message="Memulai tahap scraping Maps")
        await self._broadcast_job(job_id)

        found_count = job.total_found
        saved_count = job.total_saved

        async def handle_batch(batch: list[dict[str, Any]]) -> None:
            nonlocal found_count, saved_count
            if job_id in self._finalized_jobs or control.is_stopped:
                return
            for item in batch:
                found_count += 1
                _, created = self.repo.upsert_lead(item, job_id=job_id)
                if created:
                    saved_count += 1
            self.repo.update_job(
                job_id,
                total_found=found_count,
                total_saved=saved_count,
            )
            await self._broadcast_job(job_id)

        scraper = GoogleMapsScraper(
            ScraperConfig(
                headless=job.headless,
                proxies=settings.get("proxies") or [],
                delay_min_sec=float(settings.get("delay_min_sec", 1.2)),
                delay_max_sec=float(settings.get("delay_max_sec", 3.0)),
                rotate_user_agent=bool(settings.get("rotate_user_agent", True)),
            )
        )

        try:
            await scraper.scrape(
                keyword=job.keyword,
                cities=job.cities,
                max_leads_per_city=job.max_leads_per_city,
                control=control,
                on_batch=handle_batch,
                on_log=lambda msg: self._log(job_id, msg),
            )

            if control.is_stopped or job_id in self._finalized_jobs:
                if job_id not in self._finalized_jobs:
                    self._finalized_jobs.add(job_id)
                    self.repo.update_job(
                        job_id,
                        status="stopped",
                        progress_message=f"Dihentikan. Tersimpan {saved_count} leads unik.",
                        finished_at=datetime.now(timezone.utc),
                    )
                    await self._broadcast_job(job_id)
                return

            if job.enrich_websites:
                await self._run_enrichment_stage(job_id, control, check_mx=job.check_mx)

            if job_id in self._finalized_jobs:
                return

            final_status = "stopped" if control.is_stopped else "completed"
            self._finalized_jobs.add(job_id)
            refreshed = self.repo.get_job(job_id)
            enriched_total = refreshed.total_enriched if refreshed else 0
            self.repo.update_job(
                job_id,
                status=final_status,
                progress_message=f"Selesai. {saved_count} leads unik tersimpan, {enriched_total} website diperkaya.",
                finished_at=datetime.now(timezone.utc),
            )
            await self._broadcast_job(job_id)
        except asyncio.CancelledError:
            if job_id not in self._finalized_jobs:
                self._finalized_jobs.add(job_id)
                self.repo.update_job(
                    job_id,
                    status="stopped",
                    progress_message="Job dihentikan",
                    finished_at=datetime.now(timezone.utc),
                )
            return
        except Exception as exc:
            if job_id not in self._finalized_jobs:
                await self._log(job_id, f"Terjadi error: {exc}")
                self._finalized_jobs.add(job_id)
                self.repo.update_job(
                    job_id,
                    status="failed",
                    error_message=str(exc),
                    progress_message=f"Gagal: {exc}",
                    finished_at=datetime.now(timezone.utc),
                )
                await self._broadcast_job(job_id)
        finally:
            self._controls.pop(job_id, None)
            self._tasks.pop(job_id, None)

    async def _run_enrichment_only(self, job_id: int, control: JobControl) -> None:
        job = self.repo.get_job(job_id)
        if not job:
            return
        self.repo.update_job(job_id, status="running", progress_message="Memulai enrichment website")
        await self._broadcast_job(job_id)
        try:
            await self._run_enrichment_stage(job_id, control, check_mx=job.check_mx)
            if job_id in self._finalized_jobs:
                return
            status = "stopped" if control.is_stopped else "completed"
            self._finalized_jobs.add(job_id)
            self.repo.update_job(
                job_id,
                status=status,
                progress_message="Enrichment website selesai",
                finished_at=datetime.now(timezone.utc),
            )
            await self._broadcast_job(job_id)
        except asyncio.CancelledError:
            if job_id not in self._finalized_jobs:
                self._finalized_jobs.add(job_id)
                self.repo.update_job(
                    job_id,
                    status="stopped",
                    progress_message="Enrichment dihentikan",
                    finished_at=datetime.now(timezone.utc),
                )
            return
        except Exception as exc:
            if job_id not in self._finalized_jobs:
                self._finalized_jobs.add(job_id)
                self.repo.update_job(
                    job_id,
                    status="failed",
                    error_message=str(exc),
                    progress_message=f"Enrichment gagal: {exc}",
                    finished_at=datetime.now(timezone.utc),
                )
                await self._broadcast_job(job_id)
        finally:
            self._controls.pop(job_id, None)
            self._tasks.pop(job_id, None)

    async def _run_enrichment_stage(
        self,
        job_id: int,
        control: JobControl,
        check_mx: bool,
    ) -> None:
        targets = self.repo.get_job_leads_for_enrichment(job_id, only_pending=True)
        if not targets:
            await self._log(job_id, "Tidak ada website baru yang perlu di-enrich")
            return

        settings = self.repo.get_settings()
        enricher = WebsiteEnricher(
            proxies=settings.get("proxies") or [],
            rotate_user_agent=bool(settings.get("rotate_user_agent", True)),
        )
        await self._log(job_id, f"Memulai deep enrichment untuk {len(targets)} website")

        job = self.repo.get_job(job_id)
        enriched_count = job.total_enriched if job else 0

        async def handle_result(lead: Any, res: EnrichmentResult) -> None:
            nonlocal enriched_count
            if job_id in self._finalized_jobs or control.is_stopped:
                return
            self.repo.update_lead_enrichment(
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
            if res.status == "enriched":
                enriched_count += 1
                self.repo.update_job(job_id, total_enriched=enriched_count)
                await self._broadcast_job(job_id)

        await enricher.enrich_leads(
            leads=targets,
            concurrency=int(settings.get("enrich_concurrency", 6)),
            check_mx=check_mx,
            control=control,
            on_result=handle_result,
            on_log=lambda msg: self._log(job_id, msg),
        )

    async def event_stream(self, job_id: int | None = None) -> AsyncIterator[str]:
        import json

        queue = self.subscribe()
        try:
            yield f"data: {json.dumps({'type': 'connected', 'stats': self.repo.get_stats(), 'cities': self.repo.list_cities(), 'categories': self.repo.list_categories()}, ensure_ascii=False)}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if job_id is not None and event.get("job_id") not in (None, job_id):
                        if event.get("job", {}).get("id") != job_id:
                            continue
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            self.unsubscribe(queue)
