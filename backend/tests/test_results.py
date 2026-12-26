"""Grading and admin-only results (Phase 5)."""
import pytest

from app import jobs
from app.models import Attempt
from tests.test_attempts import assign, answer, login, start, keys_in, FORBIDDEN  # noqa: F401
from tests.test_attempts import exam, students  # noqa: F401  (fixtures)
from tests.test_exams_api import mat  # noqa: F401


def questions_of(exam, kind):
    return [q for q in exam["questions"] if q["type"] == kind]


def wrong_option(q):
    return next(i for i in range(4) if i != q["correct_option"])


def take(admin, exam, email, picker):
    """Start, answer with picker(question)->payload dict (or None to skip), submit."""
    c = login(email)
    v = start(c, exam).json()
    items = []
    for q in v["questions"]:
        full = next(x for x in exam["questions"] if x["id"] == q["id"])
        p = picker(full)
        if p is not None:
            items.append({"question_id": q["id"], **p})
    if items:
        assert answer(c, exam, items).status_code == 200
    assert c.post(f"/api/student/exams/{exam['id']}/attempt/submit").status_code == 200
    return c


def results(admin, exam):
    r = admin.get(f"/api/admin/exams/{exam['id']}/results")
    assert r.status_code == 200, r.text
    return r.json()


def row(res, email):
    return next(a for a in res["attempts"] if a["email"] == email)


def test_all_correct_objective_scores_full_marks(admin, exam, students):
    assign(admin, exam)
    take(admin, exam, "s0@x.com",
         lambda q: {"selected_option": q["correct_option"]} if q["type"] in ("mcq", "true_false") else None)
    r = row(results(admin, exam), "s0@x.com")
    obj_total = sum(q["marks"] for q in exam["questions"] if q["type"] in ("mcq", "true_false"))
    assert r["score"] == pytest.approx(obj_total)
    assert r["max_score"] == pytest.approx(sum(q["marks"] for q in exam["questions"]))


def test_wrong_answers_get_negative_marking_and_unanswered_zero(admin, exam, students):
    assign(admin, exam)
    mcqs = questions_of(exam, "mcq")
    assert len(mcqs) >= 2
    first = mcqs[0]["id"]

    def pick(q):
        if q["type"] == "mcq" and q["id"] == first:
            return {"selected_option": wrong_option(q)}
        return None  # everything else unanswered

    take(admin, exam, "s0@x.com", pick)
    res = results(admin, exam)
    assert res["negative_marking"] == 0.25
    assert row(res, "s0@x.com")["score"] == pytest.approx(-mcqs[0]["marks"] * 0.25)


def test_subjective_needs_manual_grading_then_becomes_graded(admin, exam, students):
    assign(admin, exam)
    take(admin, exam, "s0@x.com",
         lambda q: {"text_answer": "my answer"} if q["type"] in ("short", "long") else None)
    res = results(admin, exam)
    r = row(res, "s0@x.com")
    assert r["grading_status"] == "partial"
    assert res["graded_count"] == 0

    detail = admin.get(f"/api/admin/exams/{exam['id']}/results/{r['attempt_id']}").json()
    subj = [q for q in detail["questions"] if q["type"] in ("short", "long")]
    assert subj and all(q["score"] is None for q in subj)
    last = None
    for q in subj:
        last = admin.patch(f"/api/admin/exams/{exam['id']}/results/{r['attempt_id']}/answers/{q['question_id']}",
                           json={"score": q["marks"], "feedback": " good "})
        assert last.status_code == 200, last.text
    d = last.json()
    assert d["grading_status"] == "graded"
    assert d["score"] == pytest.approx(sum(q["marks"] for q in subj))
    assert next(q for q in d["questions"] if q["question_id"] == subj[0]["question_id"])["feedback"] == "good"
    assert row(results(admin, exam), "s0@x.com")["grading_status"] == "graded"


def test_blank_subjective_is_zero_and_does_not_block_graded(admin, exam, students):
    assign(admin, exam)
    take(admin, exam, "s0@x.com", lambda q: None)
    assert row(results(admin, exam), "s0@x.com")["grading_status"] == "graded"


def test_grade_validation(admin, exam, students):
    assign(admin, exam)
    take(admin, exam, "s0@x.com", lambda q: {"text_answer": "x"} if q["type"] in ("short", "long") else None)
    r = row(results(admin, exam), "s0@x.com")
    q = questions_of(exam, "short")[0]
    url = f"/api/admin/exams/{exam['id']}/results/{r['attempt_id']}/answers/{q['id']}"
    assert admin.patch(url, json={"score": q["marks"] + 1}).status_code == 422
    assert admin.patch(url, json={"score": -1}).status_code == 422
    assert admin.patch(url, data='{"score": NaN}', headers={"content-type": "application/json"}).status_code == 422
    assert admin.patch(url, json={"score": 0}).status_code == 200
    assert admin.patch(f"/api/admin/exams/{exam['id']}/results/{r['attempt_id']}/answers/999999", json={"score": 0}).status_code == 404
    assert admin.patch(f"/api/admin/exams/{exam['id']}/results/999999/answers/{q['id']}", json={"score": 0}).status_code == 404


def test_cannot_grade_in_progress_attempt(admin, exam, students):
    assign(admin, exam)
    start(login("s0@x.com"), exam)
    res = results(admin, exam)
    r = row(res, "s0@x.com")
    assert r["attempt_status"] == "in_progress" and r["score"] is None
    q = exam["questions"][0]
    assert admin.patch(f"/api/admin/exams/{exam['id']}/results/{r['attempt_id']}/answers/{q['id']}", json={"score": 0}).status_code == 409


def test_summary_stats_and_not_started(admin, exam, students):
    assign(admin, exam, emails=["s0@x.com", "s1@x.com", "s2@x.com"])
    correct = lambda q: {"selected_option": q["correct_option"]} if q["type"] in ("mcq", "true_false") else None  # noqa: E731
    take(admin, exam, "s0@x.com", correct)
    take(admin, exam, "s1@x.com", lambda q: None)
    res = results(admin, exam)
    assert res["assigned_count"] == 3 and res["submitted_count"] == 2
    assert row(res, "s2@x.com")["attempt_status"] == "not_started"
    assert row(res, "s2@x.com")["score"] is None
    assert res["highest_score"] >= res["average_score"] >= res["lowest_score"]
    assert res["lowest_score"] == pytest.approx(0)


def test_results_are_admin_only_and_students_never_see_scores(admin, exam, students, anon):
    assign(admin, exam)
    c = take(admin, exam, "s0@x.com", lambda q: {"selected_option": q["correct_option"]} if q["type"] == "mcq" else None)
    r = row(results(admin, exam), "s0@x.com")
    urls = [f"/api/admin/exams/{exam['id']}/results", f"/api/admin/exams/{exam['id']}/results/{r['attempt_id']}"]
    for u in urls:
        assert anon.get(u).status_code == 401
        assert c.get(u).status_code == 403
    assert c.patch(f"{urls[1]}/answers/{exam['questions'][0]['id']}", json={"score": 1}).status_code == 403
    for resp in (c.get("/api/student/exams").json(), c.get(f"/api/student/exams/{exam['id']}/attempt").json()):
        assert not keys_in(resp) & FORBIDDEN


def test_results_for_wrong_exam_404(admin, exam, students):
    assign(admin, exam)
    take(admin, exam, "s0@x.com", lambda q: None)
    r = row(results(admin, exam), "s0@x.com")
    assert admin.get(f"/api/admin/exams/999/results/{r['attempt_id']}").status_code == 404
    assert admin.get(f"/api/admin/exams/{exam['id']}/results/999999").status_code == 404


def test_expired_attempt_is_graded_on_view(admin, exam, students, db):
    from datetime import timedelta
    from app.models import utcnow
    assign(admin, exam)
    c = login("s0@x.com")
    v = start(c, exam).json()
    q = next(x for x in v["questions"] if x["type"] == "mcq")
    full = next(x for x in exam["questions"] if x["id"] == q["id"])
    answer(c, exam, [{"question_id": q["id"], "selected_option": full["correct_option"]}])
    a = db.query(Attempt).one()
    a.deadline_at = utcnow() - timedelta(minutes=5)
    db.commit()
    r = row(results(admin, exam), "s0@x.com")
    assert r["attempt_status"] == "submitted" and r["score"] == pytest.approx(full["marks"])


def test_regrade_override_on_mcq(admin, exam, students):
    assign(admin, exam)
    take(admin, exam, "s0@x.com", lambda q: {"selected_option": wrong_option(q)} if q["type"] == "mcq" else None)
    r = row(results(admin, exam), "s0@x.com")
    q = questions_of(exam, "mcq")[0]
    d = admin.patch(f"/api/admin/exams/{exam['id']}/results/{r['attempt_id']}/answers/{q['id']}", json={"score": q["marks"]}).json()
    got = next(x for x in d["questions"] if x["question_id"] == q["id"])
    assert got["score"] == q["marks"]
