from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from leaddesk.database import LeadRepository, create_db_engine
from leaddesk.job_manager import JobManager
from leaddesk.main import create_app


@pytest.mark.asyncio
async def test_job_manager_single_active_lock_and_log_freeze(tmp_path):
    engine = create_db_engine(tmp_path / "lifecycle.db")
    repo = LeadRepository(engine)
    manager = JobManager(repo)

    job1 = repo.create_job(keyword="Kafe", cities=["Bandung"], max_leads_per_city=5)
    job2 = repo.create_job(keyword="Klinik", cities=["Jakarta"], max_leads_per_city=5)

    # Simulate an active long-running task for job1
    gate = asyncio.Event()

    async def fake_worker():
        try:
            await gate.wait()
        except asyncio.CancelledError:
            return

    from leaddesk.scraper_maps import JobControl

    control = JobControl()
    manager._controls[job1.id] = control
    manager._tasks[job1.id] = asyncio.create_task(fake_worker())

    # 1. Second scrape or enrichment job must be rejected while job1 is active
    assert manager.get_active_job_id() == job1.id
    with pytest.raises(RuntimeError):
        manager.start_scrape_job(job2.id)
    with pytest.raises(RuntimeError):
        manager.start_enrichment_only(job2.id)

    # 2. Logs work while active
    await manager._log(job1.id, "Sedang scraping Bandung")
    assert len(manager.get_logs(job1.id)) == 1

    # 3. Strict pause/resume state transitions
    assert await manager.resume_job(job1.id) is False  # cannot resume while running
    assert await manager.pause_job(job1.id) is True
    assert await manager.pause_job(job1.id) is False   # cannot double-pause
    assert await manager.resume_job(job1.id) is True

    # 4. Stop freezes logs immediately and prevents double-stop
    sub = manager.subscribe()
    assert await manager.stop_job(job1.id) is True
    assert await manager.stop_job(job1.id) is False
    await asyncio.sleep(0.05)

    # Drain stop broadcast
    while not sub.empty():
        sub.get_nowait()

    # Late log after stop must be silently dropped (zero DB/SSE leak)
    await manager._log(job1.id, "Log telat yang tidak boleh muncul")
    assert len(manager.get_logs(job1.id)) == 1
    assert sub.empty()

    # Active lock is released after stop
    assert manager.get_active_job_id() is None
    manager.unsubscribe(sub)


def test_api_blocks_concurrent_scrape_with_409(tmp_path, monkeypatch):
    app = create_app(db_path=tmp_path / "api_lock.db")

    with TestClient(app) as client:
        manager = app.state.manager
        repo = app.state.repo
        existing = repo.create_job(keyword="Bengkel", cities=["Surabaya"], max_leads_per_city=5)

        monkeypatch.setattr(manager, "get_active_job_id", lambda: existing.id)

        resp_new = client.post(
            "/api/jobs",
            json={"keyword": "Kafe", "cities": ["Bandung"], "max_leads_per_city": 10},
        )
        assert resp_new.status_code == 409
        assert f"#{existing.id}" in resp_new.json()["detail"]

        resp_enrich = client.post(f"/api/jobs/{existing.id}/enrich")
        assert resp_enrich.status_code == 409
