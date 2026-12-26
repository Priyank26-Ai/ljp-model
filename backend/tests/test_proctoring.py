import io
import os
from datetime import timedelta

import pytest
from PIL import Image

from app import jobs
from app.config import get_settings
from app.models import Attempt, ProctorSnapshot, ViolationEvent, utcnow
from tests.test_attempts import FORBIDDEN, assign, keys_in, login, start, students  # noqa: F401
from tests.test_exams_api import body, mat  # noqa: F401


def jpeg(size=(64, 48), fmt="JPEG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "gray").save(buf, fmt)
    return buf.getvalue()


def make(admin, mat, mode="basic", max_violations=3):  # noqa: F811
    r = admin.post("/api/admin/exams", json=body(mat, proctoring_mode=mode, max_violations=max_violations))
    assert r.status_code == 201, r.text
    jobs.drain()
    eid = r.json()["id"]
    assert admin.post(f"/api/admin/exams/{eid}/publish").status_code == 200
    return admin.get(f"/api/admin/exams/{eid}").json()


@pytest.fixture
def no_dedupe(monkeypatch):
    monkeypatch.setattr(get_settings(), "violation_dedupe_seconds", 0)


@pytest.fixture
def no_throttle(monkeypatch):
    monkeypatch.setattr(get_settings(), "snapshot_min_interval_seconds", 0)


def report(c, exam, vtype, detail=None):
    return c.post(f"/api/student/exams/{exam['id']}/attempt/violations", json={"type": vtype, "detail": detail})


def snap(c, exam, data=None, faces=1, name="s.jpg"):
    return c.post(
        f"/api/student/exams/{exam['id']}/attempt/snapshots",
        files={"image": (name, io.BytesIO(data if data is not None else jpeg()), "image/jpeg")},
        data={"faces": str(faces)} if faces is not None else {},
    )


def begin(admin, mat, mode="basic", max_violations=3, consent=True):  # noqa: F811
    exam = make(admin, mat, mode, max_violations)
    assign(admin, exam)
    c = login("s0@x.com")
    r = c.post(f"/api/student/exams/{exam['id']}/start", json={"camera_consent": consent})
    assert r.status_code == 200, r.text
    return exam, c, r.json()


# ------------------------------------------------------------------ exam settings
def test_max_violations_setting(admin, mat, fake_ai):  # noqa: F811
    assert make(admin, mat)["max_violations"] == 3
    r = admin.post("/api/admin/exams", json=body(mat))
    assert r.json()["max_violations"] == 5  # default
    eid = r.json()["id"]
    assert admin.patch(f"/api/admin/exams/{eid}", json={"max_violations": 8}).json()["max_violations"] == 8
    assert admin.patch(f"/api/admin/exams/{eid}", json={"max_violations": 0}).json()["max_violations"] == 0
    assert admin.patch(f"/api/admin/exams/{eid}", json={"max_violations": 51}).status_code == 422
    assert admin.post("/api/admin/exams", json=body(mat, max_violations=-1)).status_code == 422


def test_attempt_view_exposes_limit_but_no_secrets(admin, mat, fake_ai, students):  # noqa: F811
    exam, c, v = begin(admin, mat)
    assert v["max_violations"] == 3 and v["violation_count"] == 0 and v["snapshot_interval_seconds"] == 30
    assert not keys_in(v) & FORBIDDEN


# ------------------------------------------------------------------ violations
def test_not_proctored_exam_rejects_reports(admin, mat, fake_ai, students):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="off")
    assert report(c, exam, "tab_hidden").status_code == 409
    assert snap(c, exam).status_code == 409


def test_counted_violation_increments(admin, mat, fake_ai, students, no_dedupe):  # noqa: F811
    exam, c, _ = begin(admin, mat)
    r = report(c, exam, "tab_hidden", "left the tab")
    assert r.status_code == 200 and r.json() == {"counted": True, "violation_count": 1, "max_violations": 3, "status": "in_progress"}
    assert c.get(f"/api/student/exams/{exam['id']}/attempt").json()["violation_count"] == 1


def test_burst_of_events_counts_once(admin, mat, fake_ai, students):  # noqa: F811
    exam, c, _ = begin(admin, mat, max_violations=10)
    assert report(c, exam, "tab_hidden").json()["counted"] is True
    r = report(c, exam, "window_blur")  # fires together with tab_hidden in real browsers
    assert r.json()["counted"] is False and r.json()["violation_count"] == 1


def test_blocked_actions_are_logged_not_counted(admin, mat, fake_ai, students, no_dedupe):  # noqa: F811
    exam, c, _ = begin(admin, mat)
    for t in ("copy_attempt", "paste_attempt", "cut_attempt", "context_menu"):
        r = report(c, exam, t)
        assert r.status_code == 200 and r.json()["counted"] is False and r.json()["violation_count"] == 0
    rep = admin.get(f"/api/admin/exams/{exam['id']}/attempts/{students[0].id}/proctoring").json()
    assert [e["type"] for e in rep["events"]] == ["copy_attempt", "paste_attempt", "cut_attempt", "context_menu"]


def test_invalid_types_rejected(admin, mat, fake_ai, students):  # noqa: F811
    exam, c, _ = begin(admin, mat)
    assert report(c, exam, "made_up").status_code == 422
    assert report(c, exam, "no_face").status_code == 422  # camera event on a non-strict exam
    assert c.post(f"/api/student/exams/{exam['id']}/attempt/violations", json={"type": "x" * 40}).status_code == 422


def test_limit_auto_submits(admin, mat, fake_ai, students, no_dedupe, db):  # noqa: F811
    exam, c, _ = begin(admin, mat, max_violations=3)
    assert report(c, exam, "tab_hidden").json()["status"] == "in_progress"
    assert report(c, exam, "fullscreen_exit").json()["status"] == "in_progress"
    r = report(c, exam, "tab_hidden")
    assert r.json() == {"counted": True, "violation_count": 3, "max_violations": 3, "status": "submitted"}
    assert report(c, exam, "tab_hidden").status_code == 409
    assert c.put(f"/api/student/exams/{exam['id']}/attempt/answers", json={"answers": []}).status_code == 409
    db.expire_all()
    a = db.query(Attempt).one()
    assert a.status == "submitted" and a.submit_reason == "violations"
    row = admin.get(f"/api/admin/exams/{exam['id']}/assignments").json()[0]
    assert row["submit_reason"] == "violations" and row["violation_count"] == 3


def test_limit_zero_never_auto_submits(admin, mat, fake_ai, students, no_dedupe):  # noqa: F811
    exam, c, _ = begin(admin, mat, max_violations=0)
    for _ in range(8):
        r = report(c, exam, "tab_hidden")
    assert r.json()["status"] == "in_progress" and r.json()["violation_count"] == 8


def test_event_cap_protects_database(admin, mat, fake_ai, students, no_dedupe, monkeypatch, db):  # noqa: F811
    monkeypatch.setattr(get_settings(), "max_events_per_attempt", 5)
    exam, c, _ = begin(admin, mat, max_violations=0)
    for _ in range(9):
        assert report(c, exam, "tab_hidden").status_code == 200
    assert db.query(ViolationEvent).count() == 5


def test_reports_need_a_started_attempt_and_own_exam(admin, mat, fake_ai, students):  # noqa: F811
    exam = make(admin, mat)
    assign(admin, exam, all_students=True, emails=[])
    c = login("s1@x.com")
    assert report(c, exam, "tab_hidden").status_code == 404  # not started
    other = login("s2@x.com")
    start(login("s0@x.com"), exam)
    assert report(other, exam, "tab_hidden").status_code == 404  # s2 has no attempt of their own


def test_late_violation_after_deadline_is_refused(admin, mat, fake_ai, students, db):  # noqa: F811
    exam, c, _ = begin(admin, mat)
    a = db.query(Attempt).one()
    a.deadline_at = utcnow() - timedelta(minutes=5)
    db.commit()
    assert report(c, exam, "tab_hidden").status_code == 409


# ------------------------------------------------------------------ strict mode: consent + snapshots
def test_strict_requires_consent_to_start(admin, mat, fake_ai, students, db):  # noqa: F811
    exam = make(admin, mat, mode="strict")
    assign(admin, exam)
    c = login("s0@x.com")
    assert c.post(f"/api/student/exams/{exam['id']}/start").status_code == 400
    assert c.post(f"/api/student/exams/{exam['id']}/start", json={"camera_consent": False}).status_code == 400
    assert db.query(Attempt).count() == 0
    assert c.post(f"/api/student/exams/{exam['id']}/start", json={"camera_consent": True}).status_code == 200
    assert db.query(Attempt).one().proctoring_consent_at is not None
    assert c.post(f"/api/student/exams/{exam['id']}/start").status_code == 200  # resuming needs no new consent


def test_basic_exam_needs_no_consent(admin, mat, fake_ai, students, db):  # noqa: F811
    exam = make(admin, mat, mode="basic")
    assign(admin, exam)
    assert login("s0@x.com").post(f"/api/student/exams/{exam['id']}/start").status_code == 200
    assert db.query(Attempt).one().proctoring_consent_at is None


def test_camera_violations_allowed_in_strict(admin, mat, fake_ai, students, no_dedupe):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict", max_violations=10)
    for t in ("camera_lost", "no_face", "multiple_faces"):
        assert report(c, exam, t).json()["counted"] is True


def test_snapshot_upload_and_admin_review(admin, mat, fake_ai, students, no_throttle, db):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    assert snap(c, exam, faces=1).status_code == 201
    assert snap(c, exam, faces=0).status_code == 201
    assert snap(c, exam, faces=None).status_code == 201
    rep = admin.get(f"/api/admin/exams/{exam['id']}/attempts/{students[0].id}/proctoring").json()
    assert rep["proctoring_mode"] == "strict" and rep["consent_at"] and rep["student_email"] == "s0@x.com"
    assert [s["faces"] for s in rep["snapshots"]] == [1, 0, None]
    sid = rep["snapshots"][0]["id"]
    img = admin.get(f"/api/admin/proctoring/snapshots/{sid}/image")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert "no-store" in img.headers["cache-control"] and img.content.startswith(b"\xff\xd8\xff")
    assert admin.get("/api/admin/proctoring/snapshots/9999/image").status_code == 404
    row = admin.get(f"/api/admin/exams/{exam['id']}/assignments").json()[0]
    assert row["snapshot_count"] == 3


def test_snapshot_rate_limited(admin, mat, fake_ai, students):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    assert snap(c, exam).status_code == 201
    assert snap(c, exam).status_code == 429  # a script cannot flood storage


def test_snapshot_cap_per_attempt(admin, mat, fake_ai, students, no_throttle, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "max_snapshots_per_attempt", 2)
    exam, c, _ = begin(admin, mat, mode="strict")
    assert [snap(c, exam).status_code for _ in range(3)] == [201, 201, 429]


def test_snapshot_validation(admin, mat, fake_ai, students, no_throttle, monkeypatch):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    assert snap(c, exam, data=b"not an image").status_code == 400
    assert snap(c, exam, data=jpeg(fmt="PNG")).status_code == 400  # a PNG pretending to be a JPEG
    assert snap(c, exam, data=jpeg()[:30]).status_code == 400  # truncated/corrupt
    assert snap(c, exam, data=b"\xff\xd8\xff" + b"\x00" * 100).status_code == 400  # JPEG magic only
    assert snap(c, exam, data=jpeg(size=(2500, 100))).status_code == 400  # absurd dimensions
    monkeypatch.setattr(get_settings(), "snapshot_max_bytes", 100)
    assert snap(c, exam, data=jpeg(size=(200, 200))).status_code == 413


def test_no_snapshot_rows_for_rejected_uploads(admin, mat, fake_ai, students, no_throttle, db):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    snap(c, exam, data=b"junk")
    assert db.query(ProctorSnapshot).count() == 0


def test_snapshot_after_submit_refused(admin, mat, fake_ai, students, no_throttle):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    c.post(f"/api/student/exams/{exam['id']}/attempt/submit")
    assert snap(c, exam).status_code == 409


def test_snapshot_faces_value_sanitised(admin, mat, fake_ai, students, no_throttle, db):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    snap(c, exam, faces=999)
    assert db.query(ProctorSnapshot).one().faces is None


# ------------------------------------------------------------------ admin-only + retention
def test_proctoring_data_is_admin_only(admin, mat, fake_ai, students, no_throttle, anon):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    snap(c, exam)
    sid = admin.get(f"/api/admin/exams/{exam['id']}/attempts/{students[0].id}/proctoring").json()["snapshots"][0]["id"]
    paths = [
        ("get", f"/api/admin/exams/{exam['id']}/attempts/{students[0].id}/proctoring"),
        ("get", f"/api/admin/proctoring/snapshots/{sid}/image"),
        ("delete", f"/api/admin/exams/{exam['id']}/attempts/{students[0].id}/snapshots"),
    ]
    for method, url in paths:
        assert getattr(anon, method)(url).status_code == 401
        assert getattr(c, method)(url).status_code == 403  # not even the student who owns the data


def test_admin_report_404s(admin, mat, fake_ai, students):  # noqa: F811
    exam = make(admin, mat)
    assert admin.get(f"/api/admin/exams/{exam['id']}/attempts/{students[0].id}/proctoring").status_code == 404


def test_admin_can_delete_snapshots_and_files_are_removed(admin, mat, fake_ai, students, no_throttle, db):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    snap(c, exam)
    path = os.path.join(get_settings().upload_dir, db.query(ProctorSnapshot).one().storage_path)
    assert os.path.exists(path)
    assert admin.delete(f"/api/admin/exams/{exam['id']}/attempts/{students[0].id}/snapshots").status_code == 204
    assert not os.path.exists(path) and db.query(ProctorSnapshot).count() == 0


def test_old_snapshots_are_purged(admin, mat, fake_ai, students, no_throttle, db):  # noqa: F811
    exam, c, _ = begin(admin, mat, mode="strict")
    snap(c, exam)
    snap_row = db.query(ProctorSnapshot).one()
    path = os.path.join(get_settings().upload_dir, snap_row.storage_path)
    snap_row.taken_at = utcnow() - timedelta(days=get_settings().snapshot_retention_days + 1)
    db.commit()
    snap(c, exam)  # a fresh one must survive
    from app.worker import purge_snapshots_task

    assert purge_snapshots_task.apply().get() == 1
    assert not os.path.exists(path) and db.query(ProctorSnapshot).count() == 1


def test_beat_schedule_includes_all_jobs():
    from app.worker import celery_app

    assert {"expire-attempts", "purge-snapshots"} <= set(celery_app.conf.beat_schedule)
