from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import app
from app.models import Attempt, utcnow
from app.services import attempts as svc
from tests.test_exams_api import body, mat  # noqa: F401  (fixture)

FORBIDDEN = {"correct_option", "model_answer", "explanation", "source_excerpt", "grounded", "score", "marks_obtained", "difficulty", "topic", "percentage", "result"}


def keys_in(obj):
    found = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(k)
            found |= keys_in(v)
    elif isinstance(obj, list):
        for v in obj:
            found |= keys_in(v)
    return found


def login(email, password="Password123"):
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"email": email, "password": password}).status_code == 200
    return c


@pytest.fixture
def exam(admin, mat, fake_ai):  # noqa: F811
    r = admin.post("/api/admin/exams", json=body(mat, duration_minutes=30))
    jobs.drain()
    eid = r.json()["id"]
    assert admin.post(f"/api/admin/exams/{eid}/publish").status_code == 200
    return admin.get(f"/api/admin/exams/{eid}").json()


@pytest.fixture
def students(make_user):
    return [make_user(f"s{i}@x.com", name=f"Student {i}") for i in range(3)]


def assign(admin, exam, **kw):
    kw.setdefault("emails", ["s0@x.com"])
    return admin.post(f"/api/admin/exams/{exam['id']}/assign", json=kw)


def start(c, exam):
    return c.post(f"/api/student/exams/{exam['id']}/start")


# ------------------------------------------------------------------ assignment
def test_assign_requires_published_exam(admin, mat, fake_ai, students):  # noqa: F811
    eid = admin.post("/api/admin/exams", json=body(mat)).json()["id"]
    jobs.drain()
    r = admin.post(f"/api/admin/exams/{eid}/assign", json={"emails": ["s0@x.com"]})
    assert r.status_code == 409


def test_assign_by_email_batch_all_and_idempotent(admin, exam, students, make_user, db):
    b = admin.post("/api/admin/batches", json={"name": "B"}).json()["id"]
    sid = students[1].id
    admin.patch(f"/api/admin/students/{sid}", json={"batch_id": b})
    r = assign(admin, exam, emails=["s0@x.com", "ghost@x.com"], batch_ids=[b])
    assert r.json() == {"assigned": 2, "already_assigned": 0, "inactive_skipped": 0, "unknown_emails": ["ghost@x.com"]}
    assert assign(admin, exam, all_students=True).json()["assigned"] == 1  # only s2 was missing
    again = assign(admin, exam, all_students=True).json()
    assert again["assigned"] == 0 and again["already_assigned"] == 3


def test_assign_skips_inactive_and_never_admins(admin, exam, students, db):
    admin.delete(f"/api/admin/students/{students[0].id}")
    r = assign(admin, exam, all_students=True).json()
    assert r["assigned"] == 2 and r["inactive_skipped"] == 1
    rows = admin.get(f"/api/admin/exams/{exam['id']}/assignments").json()
    assert "admin@test.com" not in [x["email"] for x in rows]


def test_assign_validation(admin, exam, students):
    p = f"/api/admin/exams/{exam['id']}/assign"
    assert admin.post(p, json={}).status_code == 422
    assert admin.post(p, json={"batch_ids": [999]}).status_code == 400
    bad = {"emails": ["s0@x.com"], "available_from": "2030-01-02T00:00:00Z", "available_until": "2030-01-01T00:00:00Z"}
    assert admin.post(p, json=bad).status_code == 422
    assert admin.post("/api/admin/exams/999/assign", json={"all_students": True}).status_code == 404


def test_window_can_be_changed_until_student_starts(admin, exam, students):
    assign(admin, exam)
    assign(admin, exam, available_until="2031-01-01T00:00:00Z")
    row = admin.get(f"/api/admin/exams/{exam['id']}/assignments").json()[0]
    assert row["available_until"].startswith("2031-01-01")
    start(login("s0@x.com"), exam)
    assign(admin, exam, available_until="2032-01-01T00:00:00Z")
    assert admin.get(f"/api/admin/exams/{exam['id']}/assignments").json()[0]["available_until"].startswith("2031-01-01")


def test_unassign_blocked_after_start(admin, exam, students):
    assign(admin, exam, all_students=True, emails=[])
    assert admin.delete(f"/api/admin/exams/{exam['id']}/assignments/{students[1].id}").status_code == 204
    start(login("s0@x.com"), exam)
    assert admin.delete(f"/api/admin/exams/{exam['id']}/assignments/{students[0].id}").status_code == 409
    assert admin.delete(f"/api/admin/exams/{exam['id']}/assignments/{students[1].id}").status_code == 404


def test_cannot_unpublish_or_delete_once_attempted(admin, exam, students):
    assign(admin, exam)
    start(login("s0@x.com"), exam)
    assert admin.post(f"/api/admin/exams/{exam['id']}/unpublish").status_code == 409
    assert admin.delete(f"/api/admin/exams/{exam['id']}").status_code == 409


def test_unpublish_without_attempts_hides_exam_from_students(admin, exam, students):
    assign(admin, exam)
    c = login("s0@x.com")
    assert len(c.get("/api/student/exams").json()) == 1
    admin.post(f"/api/admin/exams/{exam['id']}/unpublish")
    assert c.get("/api/student/exams").json() == []
    assert start(c, exam).status_code == 404


# ------------------------------------------------------------------ student: list + start
def test_student_endpoints_require_student(anon, admin):
    for c, code in ((anon, 401), (admin, 403)):
        assert c.get("/api/student/exams").status_code == code
        assert c.post("/api/student/exams/1/start").status_code == code
        assert c.get("/api/student/exams/1/attempt").status_code == code
        assert c.put("/api/student/exams/1/attempt/answers", json={"answers": []}).status_code == code
        assert c.post("/api/student/exams/1/attempt/submit").status_code == code


def test_student_sees_only_assigned_exams(admin, exam, students):
    assign(admin, exam)
    assert [e["id"] for e in login("s0@x.com").get("/api/student/exams").json()] == [exam["id"]]
    assert login("s1@x.com").get("/api/student/exams").json() == []
    assert start(login("s1@x.com"), exam).status_code == 404  # unassigned looks like "doesn't exist"


def test_list_states(admin, exam, students):
    c = login("s0@x.com")
    assign(admin, exam)
    item = lambda: c.get("/api/student/exams").json()[0]
    assert item()["state"] == "available" and item()["question_count"] == 11 and item()["duration_minutes"] == 30
    assign(admin, exam, available_from=(utcnow() + timedelta(days=1)).isoformat())
    assert item()["state"] == "upcoming"
    assign(admin, exam, available_from=(utcnow() - timedelta(days=2)).isoformat(), available_until=(utcnow() - timedelta(days=1)).isoformat())
    assert item()["state"] == "missed"
    assign(admin, exam)
    start(c, exam)
    it = item()
    assert it["state"] == "in_progress" and 1790 <= it["seconds_remaining"] <= 1800
    c.post(f"/api/student/exams/{exam['id']}/attempt/submit")
    assert item()["state"] == "submitted"
    assert not keys_in(c.get("/api/student/exams").json()) & FORBIDDEN


def test_start_creates_attempt_with_server_deadline(admin, exam, students, db):
    assign(admin, exam)
    r = start(login("s0@x.com"), exam)
    assert r.status_code == 200
    v = r.json()
    assert v["status"] == "in_progress" and 1790 <= v["seconds_remaining"] <= 1800
    assert v["total_questions"] == 11 and len(v["questions"]) == 11 and v["answers"] == []
    assert v["proctoring_mode"] == "basic" and v["negative_marking"] == 0.25
    assert [q["number"] for q in v["questions"]] == list(range(1, 12))
    assert db.query(Attempt).count() == 1


def test_start_is_idempotent_and_keeps_order_and_deadline(admin, exam, students, db):
    assign(admin, exam)
    c = login("s0@x.com")
    a, b = start(c, exam).json(), start(c, exam).json()
    assert [q["id"] for q in a["questions"]] == [q["id"] for q in b["questions"]]
    assert [[o["id"] for o in (q["options"] or [])] for q in a["questions"]] == [[o["id"] for o in (q["options"] or [])] for q in b["questions"]]
    assert a["deadline_at"] == b["deadline_at"] and db.query(Attempt).count() == 1


def test_shuffle_keeps_sections_and_differs_between_students(admin, exam, students):
    assign(admin, exam, all_students=True, emails=[])
    views = [start(login(f"s{i}@x.com"), exam).json() for i in range(3)]
    for v in views:
        assert [q["type"] for q in v["questions"]] == ["mcq"] * 6 + ["true_false"] * 2 + ["short"] * 2 + ["long"]
    orders = {tuple(q["id"] for q in v["questions"]) for v in views}
    option_orders = {tuple(tuple(o["id"] for o in q["options"]) for q in v["questions"] if q["type"] == "mcq") for v in views}
    assert len(orders) > 1 and len(option_orders) > 1
    tf = next(q for q in views[0]["questions"] if q["type"] == "true_false")
    assert [o["text"] for o in tf["options"]] == ["True", "False"]  # never shuffled
    for v in views:  # every MCQ still offers exactly its original options
        for q in v["questions"]:
            if q["type"] == "mcq":
                assert sorted(o["id"] for o in q["options"]) == [0, 1, 2, 3]


def test_students_never_receive_answers_or_scores(admin, exam, students):
    assign(admin, exam)
    c = login("s0@x.com")
    responses = [start(c, exam).json(), c.get(f"/api/student/exams/{exam['id']}/attempt").json(), c.get("/api/student/exams").json()]
    q = responses[0]["questions"][0]
    responses.append(c.put(f"/api/student/exams/{exam['id']}/attempt/answers", json={"answers": [{"question_id": q["id"], "selected_option": 0}]}).json())
    responses.append(c.post(f"/api/student/exams/{exam['id']}/attempt/submit").json())
    responses.append(c.get(f"/api/student/exams/{exam['id']}/attempt").json())
    for r in responses:
        assert not keys_in(r) & FORBIDDEN, keys_in(r) & FORBIDDEN
    assert responses[-1]["questions"] == [] and responses[-1]["answers"] == []  # nothing replayable after submit


def test_window_enforced_on_start(admin, exam, students):
    c = login("s0@x.com")
    assign(admin, exam, available_from=(utcnow() + timedelta(hours=1)).isoformat())
    assert start(c, exam).status_code == 403
    assign(admin, exam, available_from=(utcnow() - timedelta(days=2)).isoformat(), available_until=(utcnow() - timedelta(days=1)).isoformat())
    assert start(c, exam).status_code == 403


def test_deadline_capped_by_window_end(admin, exam, students):
    assign(admin, exam, available_until=(utcnow() + timedelta(minutes=5)).isoformat())
    v = start(login("s0@x.com"), exam).json()
    assert 280 <= v["seconds_remaining"] <= 300  # 5 minutes, not the exam's 30


# ------------------------------------------------------------------ answers
def answer(c, exam, items):
    return c.put(f"/api/student/exams/{exam['id']}/attempt/answers", json={"answers": items})


def test_autosave_resume_and_clear(admin, exam, students):
    assign(admin, exam)
    c = login("s0@x.com")
    v = start(c, exam).json()
    mcq = next(q for q in v["questions"] if q["type"] == "mcq")
    short = next(q for q in v["questions"] if q["type"] == "short")
    chosen = mcq["options"][2]["id"]
    r = answer(c, exam, [{"question_id": mcq["id"], "selected_option": chosen}, {"question_id": short["id"], "text_answer": "  my answer  "}])
    assert r.status_code == 200 and r.json()["saved"] == 2 and r.json()["status"] == "in_progress"
    resumed = c.get(f"/api/student/exams/{exam['id']}/attempt").json()
    saved = {a["question_id"]: a for a in resumed["answers"]}
    assert saved[mcq["id"]]["selected_option"] == chosen and saved[short["id"]]["text_answer"] == "my answer"
    answer(c, exam, [{"question_id": mcq["id"], "selected_option": None}, {"question_id": short["id"], "text_answer": ""}])
    assert c.get(f"/api/student/exams/{exam['id']}/attempt").json()["answers"] == []


def test_autosave_overwrites_not_duplicates(admin, exam, students, db):
    from app.models import Answer

    assign(admin, exam)
    c = login("s0@x.com")
    q = start(c, exam).json()["questions"][0]
    for opt in (0, 1, 2, 3, 1):
        answer(c, exam, [{"question_id": q["id"], "selected_option": opt}])
    rows = db.query(Answer).all()
    assert len(rows) == 1 and rows[0].selected_option == 1


def test_answer_validation(admin, exam, students):
    assign(admin, exam)
    c = login("s0@x.com")
    v = start(c, exam).json()
    mcq = next(q for q in v["questions"] if q["type"] == "mcq")
    assert answer(c, exam, [{"question_id": mcq["id"], "selected_option": 9}]).status_code == 422
    assert answer(c, exam, [{"question_id": mcq["id"], "selected_option": -1}]).status_code == 422
    assert answer(c, exam, [{"question_id": 99999, "selected_option": 0}]).status_code == 422
    short = next(q for q in v["questions"] if q["type"] == "short")
    assert answer(c, exam, [{"question_id": short["id"], "text_answer": "x" * 10001}]).status_code == 422
    assert answer(c, exam, [{"question_id": mcq["id"], "selected_option": 0}] * 301).status_code == 422
    assert c.get(f"/api/student/exams/{exam['id']}/attempt").json()["answers"] == []  # a bad batch saves nothing


def test_cannot_answer_before_starting(admin, exam, students):
    assign(admin, exam)
    c = login("s0@x.com")
    assert answer(c, exam, []).status_code == 404
    assert c.get(f"/api/student/exams/{exam['id']}/attempt").status_code == 404
    assert c.post(f"/api/student/exams/{exam['id']}/attempt/submit").status_code == 404


def test_students_cannot_touch_each_others_attempts(admin, exam, students):
    assign(admin, exam, all_students=True, emails=[])
    a, b = login("s0@x.com"), login("s1@x.com")
    qid = start(a, exam).json()["questions"][0]["id"]
    assert b.get(f"/api/student/exams/{exam['id']}/attempt").status_code == 404  # b has no attempt of their own
    assert answer(b, exam, [{"question_id": qid, "selected_option": 0}]).status_code == 404


# ------------------------------------------------------------------ timer + submit
def set_deadline(db, delta):
    a = db.query(Attempt).one()
    a.deadline_at = utcnow() + delta
    db.commit()


def test_save_accepted_in_grace_then_rejected_after(admin, exam, students, db):
    assign(admin, exam)
    c = login("s0@x.com")
    q = start(c, exam).json()["questions"][0]
    set_deadline(db, timedelta(seconds=-5))  # just past the deadline, inside the grace window
    r = answer(c, exam, [{"question_id": q["id"], "selected_option": 0}])
    assert r.status_code == 200 and r.json()["seconds_remaining"] == 0
    set_deadline(db, timedelta(seconds=-(svc.GRACE_SECONDS + 5)))
    r = answer(c, exam, [{"question_id": q["id"], "selected_option": 1}])
    assert r.status_code == 409 and "Time is up" in r.json()["detail"]
    db.expire_all()
    a = db.query(Attempt).one()
    assert a.status == "submitted" and a.submit_reason == "timeout"
    assert svc.aware(a.submitted_at) <= svc.aware(a.deadline_at)  # a timeout never records a time after the deadline
    from app.models import Answer
    assert db.query(Answer).filter_by(question_id=q["id"]).one().selected_option == 0  # the late answer was not stored (grading adds a row per question at submit)


def test_submit_flow_and_idempotency(admin, exam, students, db):
    assign(admin, exam)
    c = login("s0@x.com")
    q = start(c, exam).json()["questions"][0]
    answer(c, exam, [{"question_id": q["id"], "selected_option": 0}])
    assert c.post(f"/api/student/exams/{exam['id']}/attempt/submit").json() == {"status": "submitted"}
    assert c.post(f"/api/student/exams/{exam['id']}/attempt/submit").json() == {"status": "submitted"}
    assert answer(c, exam, [{"question_id": q["id"], "selected_option": 1}]).status_code == 409
    db.expire_all()
    a = db.query(Attempt).one()
    assert a.submit_reason == "student" and a.submitted_at is not None
    assert start(c, exam).json()["status"] == "submitted"  # no second attempt


def test_late_submit_is_marked_timeout(admin, exam, students, db):
    assign(admin, exam)
    c = login("s0@x.com")
    start(c, exam)
    set_deadline(db, timedelta(seconds=-3))
    c.post(f"/api/student/exams/{exam['id']}/attempt/submit")
    db.expire_all()
    assert db.query(Attempt).one().submit_reason == "timeout"


def test_view_after_expiry_is_submitted(admin, exam, students, db):
    assign(admin, exam)
    c = login("s0@x.com")
    start(c, exam)
    set_deadline(db, timedelta(minutes=-5))
    v = c.get(f"/api/student/exams/{exam['id']}/attempt").json()
    assert v["status"] == "submitted" and v["questions"] == []
    assert c.get("/api/student/exams").json()[0]["state"] == "submitted"


def test_sweep_submits_abandoned_attempts_and_admin_sees_it(admin, exam, students, db):
    assign(admin, exam, all_students=True, emails=[])
    for i in range(3):
        start(login(f"s{i}@x.com"), exam)
    set_deadline_all = db.query(Attempt).all()
    set_deadline_all[0].deadline_at = utcnow() - timedelta(minutes=5)
    set_deadline_all[1].deadline_at = utcnow() - timedelta(seconds=2)  # inside grace: still running
    db.commit()
    from app.worker import expire_attempts_task

    assert expire_attempts_task.apply().get() == 1
    rows = {r["email"]: r for r in admin.get(f"/api/admin/exams/{exam['id']}/assignments").json()}
    assert rows["s0@x.com"]["attempt_status"] == "submitted" and rows["s0@x.com"]["submit_reason"] == "timeout"
    assert rows["s1@x.com"]["attempt_status"] == "in_progress" and rows["s2@x.com"]["attempt_status"] == "in_progress"
    assert not keys_in(list(rows.values())) & FORBIDDEN


def test_admin_assignment_list_has_no_scores_and_shows_status(admin, exam, students):
    assign(admin, exam, all_students=True, emails=[])
    c = login("s0@x.com")
    start(c, exam)
    c.post(f"/api/student/exams/{exam['id']}/attempt/submit")
    rows = {r["email"]: r for r in admin.get(f"/api/admin/exams/{exam['id']}/assignments").json()}
    assert rows["s0@x.com"]["attempt_status"] == "submitted" and rows["s1@x.com"]["attempt_status"] == "not_started"
    assert admin.get("/api/admin/exams/999/assignments").status_code == 404


def test_assignment_endpoints_require_admin(anon, student_client):
    for c, code in ((anon, 401), (student_client, 403)):
        assert c.post("/api/admin/exams/1/assign", json={"all_students": True}).status_code == code
        assert c.get("/api/admin/exams/1/assignments").status_code == code
        assert c.delete("/api/admin/exams/1/assignments/1").status_code == code


def test_double_start_race_returns_same_attempt(admin, exam, students, db, monkeypatch):
    """If two requests race past the existence check, the unique constraint makes one win and both get that attempt."""
    assign(admin, exam)
    c = login("s0@x.com")
    start(c, exam)
    real = svc.get_attempt
    calls = {"n": 0}

    def hide_first(db_, exam_id, user_id, **kw):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(db_, exam_id, user_id, **kw)

    monkeypatch.setattr(svc, "get_attempt", hide_first)
    r = start(c, exam)
    assert r.status_code == 200 and db.query(Attempt).count() == 1
