"""
Load test: N students log in, start, autosave and submit one exam at (almost) the same moment.

    # server already running with a seeded admin:
    BASE_URL=http://localhost:8000 ADMIN_EMAIL=... ADMIN_PASSWORD=... python loadtest/load.py --students 500 --ramp 10

Students are created straight in the database (needs DATABASE_URL, run from backend/ so `app` imports) to avoid
hashing 500 temporary passwords through the API; every student logs in through the real /api/auth/login.
"""
import argparse
import asyncio
import os
import random
import statistics
import sys
import time

import httpx

BASE = os.environ.get("BASE_URL", "http://localhost:8000")
ADMIN_EMAIL = os.environ["ADMIN_EMAIL"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
PASSWORD = "LoadTest12345"
TEXT = " ".join(f"Fact {i}: process {i} turns input {i} into output {i} in stage {i}." for i in range(1, 80))

lat: dict[str, list[float]] = {}
errors: dict[str, int] = {}


def seed_students(n, tag):
    sys.path.insert(0, os.getcwd())
    from app.database import SessionLocal
    from app.models import Role, User
    from app.security import hash_password

    h = hash_password(PASSWORD)
    with SessionLocal() as db:
        db.add_all([User(email=f"load{i}.{tag}@example.com", full_name=f"Load {i}", role=Role.STUDENT, password_hash=h, must_change_password=False) for i in range(n)])
        db.commit()


async def call(c, name, method, url, **kw):
    t = time.perf_counter()
    exc = None
    try:
        r = await c.request(method, url, **kw)
        ok = r.status_code < 400
    except Exception as e:  # noqa: BLE001
        r, ok, exc = None, False, type(e).__name__
    lat.setdefault(name, []).append(time.perf_counter() - t)
    if not ok:
        key = f"{name}:{exc or (r.status_code if r is not None else 'EXC')}"
        errors[key] = errors.get(key, 0) + 1
    return r if ok else None


async def student(i, tag, exam_id, delay):
    await asyncio.sleep(delay)
    async with httpx.AsyncClient(base_url=BASE, timeout=60) as c:
        if not await call(c, "login", "POST", "/api/auth/login", json={"email": f"load{i}.{tag}@example.com", "password": PASSWORD}):
            return False
        await call(c, "list_exams", "GET", "/api/student/exams")
        r = await call(c, "start", "POST", f"/api/student/exams/{exam_id}/start")
        if not r:
            return False
        qs = r.json()["questions"]
        for _ in range(3):
            await asyncio.sleep(random.uniform(1, 3))
            q = random.choice(qs)
            body = {"question_id": q["id"], **({"selected_option": 0} if q["type"] in ("mcq", "true_false") else {"text_answer": "load test answer"})}
            await call(c, "autosave", "PUT", f"/api/student/exams/{exam_id}/attempt/answers", json={"answers": [body]})
        return bool(await call(c, "submit", "POST", f"/api/student/exams/{exam_id}/attempt/submit"))


async def main(n, ramp):
    tag = f"{int(time.time())}"
    async with httpx.AsyncClient(base_url=BASE, timeout=60) as a:
        assert (await a.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})).status_code == 200
        m = (await a.post("/api/admin/materials/text", json={"title": "Load notes", "text": TEXT})).json()
        for _ in range(60):
            if (await a.get(f"/api/admin/materials/{m['id']}")).json()["status"] == "ready":
                break
            await asyncio.sleep(0.5)
        e = (await a.post("/api/admin/exams", json={"title": f"Load {tag}", "duration_minutes": 60, "proctoring_mode": "off",
              "config": {"material_ids": [m["id"]], "counts": {"mcq": 10, "true_false": 3, "short": 2}, "difficulty": {"easy": 40, "medium": 40, "hard": 20}}})).json()
        for _ in range(120):
            e = (await a.get(f"/api/admin/exams/{e['id']}")).json()
            if e["generation_status"] in ("done", "failed"):
                break
            await asyncio.sleep(0.5)
        assert e["generation_status"] == "done", e
        assert (await a.post(f"/api/admin/exams/{e['id']}/publish")).status_code == 200
        seed_students(n, tag)
        emails = [f"load{i}.{tag}@example.com" for i in range(n)]
        r = await a.post(f"/api/admin/exams/{e['id']}/assign", json={"emails": emails})
        assert r.status_code == 200, r.text
        print(f"setup done: exam {e['id']}, {n} students", flush=True)

        t0 = time.perf_counter()
        results = await asyncio.gather(*(student(i, tag, e["id"], random.uniform(0, ramp)) for i in range(n)))
        wall = time.perf_counter() - t0

        res = (await a.get(f"/api/admin/exams/{e['id']}/results")).json()
    ok = sum(results)
    print(f"\n{ok}/{n} students completed in {wall:.1f}s; admin sees {res['submitted_count']} submitted")
    print(f"{'endpoint':12} {'n':>6} {'p50':>7} {'p95':>7} {'max':>7}  (seconds)")
    for k, v in lat.items():
        v = sorted(v)
        print(f"{k:12} {len(v):6} {statistics.median(v):7.2f} {v[int(len(v) * .95) - 1]:7.2f} {v[-1]:7.2f}")
    print("errors:", errors or "none")
    return 0 if ok == n and res["submitted_count"] == n and not errors else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--students", type=int, default=500)
    ap.add_argument("--ramp", type=float, default=10, help="seconds over which students arrive")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.students, a.ramp)))
