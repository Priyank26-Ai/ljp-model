import pytest

from app import jobs
from app.ai.base import AIError
from app.config import get_settings
from app.models import Exam, Question
from tests.test_materials_api import up
from tests import samples

CONFIG = {
    "material_ids": [],
    "counts": {"mcq": 6, "true_false": 2, "short": 2, "long": 1},
    "difficulty": {"easy": 40, "medium": 40, "hard": 20},
}


@pytest.fixture
def mat(admin):
    text = " ".join(f"Fact number {i} says that the process {i} converts input {i} to output {i} in stage {i}." for i in range(1, 60))
    m = admin.post("/api/admin/materials/text", json={"title": "Notes", "text": text}).json()
    jobs.drain()
    return m["id"]


def body(mat, **over):
    cfg = {**CONFIG, "material_ids": [mat]}
    b = {"title": "Midterm", "duration_minutes": 45, "negative_marking": 0.25, "proctoring_mode": "basic", "config": cfg}
    b.update(over)
    return b


def make_exam(admin, mat, **over):
    r = admin.post("/api/admin/exams", json=body(mat, **over))
    assert r.status_code == 201, r.text
    jobs.drain()
    return admin.get(f"/api/admin/exams/{r.json()['id']}").json()


def test_requires_admin(anon, student_client):
    for c, code in ((anon, 401), (student_client, 403)):
        assert c.get("/api/admin/exams").status_code == code
        assert c.post("/api/admin/exams", json={}).status_code == code
        assert c.get("/api/admin/exams/1").status_code == code
        assert c.post("/api/admin/exams/1/publish").status_code == code


def test_create_queues_then_generates(admin, mat, fake_ai):
    r = admin.post("/api/admin/exams", json=body(mat))
    assert r.status_code == 201
    assert r.json()["generation_status"] == "queued" and r.json()["questions"] == []
    jobs.drain()
    e = admin.get(f"/api/admin/exams/{r.json()['id']}").json()
    assert e["generation_status"] == "done" and e["generation_warning"] is None
    by_type = {}
    for q in e["questions"]:
        by_type[q["type"]] = by_type.get(q["type"], 0) + 1
    assert by_type == {"mcq": 6, "true_false": 2, "short": 2, "long": 1}
    assert [q["position"] for q in e["questions"]] == list(range(1, 12))
    assert [q["type"] for q in e["questions"]] == ["mcq"] * 6 + ["true_false"] * 2 + ["short"] * 2 + ["long"]
    assert e["total_marks"] == 6 * 1 + 2 * 1 + 2 * 3 + 1 * 5
    assert e["proctoring_mode"] == "basic" and e["negative_marking"] == 0.25


def test_generated_questions_are_valid_and_grounded(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    for q in e["questions"]:
        assert q["text"] and q["explanation"] and q["grounded"] is True
        if q["type"] == "mcq":
            assert len(q["options"]) == 4 and 0 <= q["correct_option"] < 4 and q["model_answer"] is None
        if q["type"] == "true_false":
            assert q["options"] == ["True", "False"] and q["correct_option"] in (0, 1)
        if q["type"] in ("short", "long"):
            assert q["model_answer"] and q["options"] is None and q["correct_option"] is None
    assert {q["difficulty"] for q in e["questions"]} <= {"easy", "medium", "hard"}


def test_difficulty_mix_requested(admin, mat, fake_ai):
    make_exam(admin, mat, config={**CONFIG, "material_ids": [mat], "counts": {"mcq": 10}, "difficulty": {"easy": 50, "medium": 30, "hard": 20}})
    asked = {}
    for call in fake_ai.calls:
        for d, n in call.difficulty_plan.items():
            asked[d] = asked.get(d, 0) + n
    assert asked == {"easy": 5, "medium": 3, "hard": 2}


def test_batches_split_large_requests(admin, mat, fake_ai, monkeypatch):
    monkeypatch.setattr(get_settings(), "gen_batch_size", 4)
    e = make_exam(admin, mat, config={**CONFIG, "material_ids": [mat], "counts": {"mcq": 10}})
    assert len(e["questions"]) == 10
    assert [c.count for c in fake_ai.calls] == [4, 4, 2]
    assert fake_ai.calls[1].avoid  # later batches are told what to avoid


def test_shortfall_is_reported_not_hidden(admin, mat, fake_ai):
    fake_ai.return_fewer_by = 100  # model returns nothing usable
    e = make_exam(admin, mat)
    assert e["generation_status"] == "done" and e["questions"] == []
    assert "Could not generate all questions" in e["generation_warning"]


def test_invalid_model_output_is_dropped(admin, mat, fake_ai):
    fake_ai.corrupt = True
    e = make_exam(admin, mat)
    assert e["questions"] == [] and e["generation_warning"]


def test_ungrounded_questions_flagged(admin, mat, fake_ai):
    fake_ai.ungrounded = True
    e = make_exam(admin, mat)
    assert len(e["questions"]) == 11 and not any(q["grounded"] for q in e["questions"])
    assert "could not be matched to the source text" in e["generation_warning"]


def test_ai_failure_marks_failed_with_safe_message(admin, mat, fake_ai):
    fake_ai.fail_with = AIError("Gemini rate limit or quota reached. Try again later.")
    e = make_exam(admin, mat)
    assert e["generation_status"] == "failed" and "rate limit" in e["generation_error"]


def test_unexpected_error_does_not_leak_details(admin, mat, fake_ai):
    fake_ai.fail_with = RuntimeError("secret internals: key=abc123")
    e = make_exam(admin, mat)
    assert e["generation_status"] == "failed" and "abc123" not in e["generation_error"]


def test_failed_then_generate_missing_keeps_progress(admin, mat, fake_ai, monkeypatch):
    monkeypatch.setattr(get_settings(), "gen_batch_size", 3)
    calls = {"n": 0}
    real = fake_ai.generate_questions

    def flaky(req):
        calls["n"] += 1
        if calls["n"] == 3:
            raise AIError("Gemini request failed (ServerError).")
        return real(req)

    fake_ai.generate_questions = flaky
    e = make_exam(admin, mat, config={**CONFIG, "material_ids": [mat], "counts": {"mcq": 9}})
    assert e["generation_status"] == "failed" and len(e["questions"]) == 6
    assert "6 question(s) were saved" in e["generation_error"]
    fake_ai.generate_questions = real
    assert admin.post(f"/api/admin/exams/{e['id']}/regenerate", json={"mode": "missing"}).status_code == 202
    jobs.drain()
    e = admin.get(f"/api/admin/exams/{e['id']}").json()
    assert e["generation_status"] == "done" and len(e["questions"]) == 9


def test_regenerate_all_replaces_questions(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    old_texts = {q["text"] for q in e["questions"]}
    assert admin.post(f"/api/admin/exams/{e['id']}/regenerate", json={"mode": "all"}).status_code == 202
    jobs.drain()
    new = admin.get(f"/api/admin/exams/{e['id']}").json()
    assert len(new["questions"]) == 11 and not old_texts & {q["text"] for q in new["questions"]}


def test_cannot_edit_while_generating(admin, mat, fake_ai):
    eid = admin.post("/api/admin/exams", json=body(mat)).json()["id"]  # queued, not drained
    assert admin.post(f"/api/admin/exams/{eid}/regenerate", json={}).status_code == 409
    assert admin.post(f"/api/admin/exams/{eid}/publish").status_code == 409
    q = {"type": "short", "text": "Why?", "model_answer": "Because."}
    assert admin.post(f"/api/admin/exams/{eid}/questions", json=q).status_code == 409


def test_stuck_generation_can_be_retried(admin, mat, fake_ai, db):
    from datetime import timedelta
    from app.models import utcnow

    eid = admin.post("/api/admin/exams", json=body(mat)).json()["id"]
    jobs.PENDING.clear()  # the job was lost (e.g. worker crashed)
    exam = db.get(Exam, eid)
    exam.generation_status = "running"
    exam.updated_at = utcnow() - timedelta(hours=1)
    db.commit()
    assert admin.post(f"/api/admin/exams/{eid}/regenerate", json={}).status_code == 202


def test_create_validation(admin, mat):
    def post(**o):
        return admin.post("/api/admin/exams", json=body(mat, **o))

    assert post(title="  ").status_code == 422
    assert post(duration_minutes=0).status_code == 422
    assert post(negative_marking=2).status_code == 422
    assert post(proctoring_mode="spy").status_code == 422
    assert post(config={**CONFIG, "material_ids": [mat], "counts": {}}).status_code == 422
    assert post(config={**CONFIG, "material_ids": [mat], "counts": {"mcq": 101}}).status_code == 422
    assert post(config={**CONFIG, "material_ids": [mat], "counts": {"mcq": 60, "short": 50}}).status_code == 422
    assert post(config={**CONFIG, "material_ids": [mat], "difficulty": {"easy": 50, "medium": 50, "hard": 50}}).status_code == 422
    assert post(config={**CONFIG, "material_ids": []}).status_code == 422
    assert post(config={**CONFIG, "material_ids": [9999]}).status_code == 400


def test_materials_must_be_ready(admin):
    m = up(admin, "a.txt", (samples.LOREM * 2).encode()).json()  # pending, not drained
    r = admin.post("/api/admin/exams", json=body(m["id"]))
    assert r.status_code == 400 and "not ready" in r.json()["detail"]


def test_large_material_uses_topic_retrieval(admin, fake_ai, monkeypatch):
    monkeypatch.setattr(get_settings(), "context_char_budget", 1500)
    monkeypatch.setattr(get_settings(), "chunk_size", 400)
    sections = []
    for topic, word in (("volcano", "magma"), ("ocean", "tides"), ("forest", "canopy")):
        sections.append(" ".join(f"The {topic} section explains that {word} matters for {topic} number {i}." for i in range(25)))
    text = "\n\n".join(sections)
    mid = admin.post("/api/admin/materials/text", json={"title": "Geo", "text": text}).json()["id"]
    jobs.drain()
    cfg = {**CONFIG, "material_ids": [mid], "counts": {"mcq": 2}, "topics": "ocean tides"}
    e = make_exam(admin, mid, config=cfg)
    ctx = fake_ai.calls[0].context
    assert len(ctx) < 2500 and "tides" in ctx and "magma" not in ctx
    assert fake_ai.embed_calls >= 2  # chunk embeddings + query embedding
    assert len(e["questions"]) == 2


def test_large_material_without_topics_samples_evenly(admin, fake_ai, monkeypatch):
    monkeypatch.setattr(get_settings(), "context_char_budget", 1500)
    monkeypatch.setattr(get_settings(), "chunk_size", 400)
    text = "\n\n".join(f"Section {n} " + ("filler words here " * 30) for n in range(30))
    mid = admin.post("/api/admin/materials/text", json={"title": "Long", "text": text}).json()["id"]
    jobs.drain()
    make_exam(admin, mid, config={**CONFIG, "material_ids": [mid], "counts": {"mcq": 1}})
    ctx = fake_ai.calls[0].context
    assert len(ctx) <= 1500 + 200 and "Section 0" in ctx and fake_ai.embed_calls == 0


def test_deleted_material_gives_clear_failure(admin, mat, fake_ai):
    eid = admin.post("/api/admin/exams", json=body(mat)).json()["id"]
    admin.delete(f"/api/admin/materials/{mat}")
    jobs.drain()
    e = admin.get(f"/api/admin/exams/{eid}").json()
    assert e["generation_status"] == "failed" and "available any more" in e["generation_error"]


# ---------------------------------------------------------------- review & publish
def test_edit_question(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    q = e["questions"][0]
    r = admin.patch(f"/api/admin/exams/{e['id']}/questions/{q['id']}", json={"text": "New wording?", "options": ["a", "b", "c"], "correct_option": 2, "marks": 2})
    assert r.status_code == 200
    got = next(x for x in r.json()["questions"] if x["id"] == q["id"])
    assert got["text"] == "New wording?" and got["options"] == ["a", "b", "c"] and got["correct_option"] == 2 and got["marks"] == 2
    bad = admin.patch(f"/api/admin/exams/{e['id']}/questions/{q['id']}", json={"correct_option": 7})
    assert bad.status_code == 422
    assert admin.patch(f"/api/admin/exams/{e['id']}/questions/9999", json={"text": "x"}).status_code == 404


def test_editing_clears_ungrounded_flag(admin, mat, fake_ai):
    fake_ai.ungrounded = True
    e = make_exam(admin, mat)
    q = e["questions"][0]
    assert q["grounded"] is False
    r = admin.patch(f"/api/admin/exams/{e['id']}/questions/{q['id']}", json={"explanation": "Checked by admin"})
    assert next(x for x in r.json()["questions"] if x["id"] == q["id"])["grounded"] is True


def test_cannot_change_question_type_or_break_true_false(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    tf = next(q for q in e["questions"] if q["type"] == "true_false")
    r = admin.patch(f"/api/admin/exams/{e['id']}/questions/{tf['id']}", json={"options": ["Yes", "No"], "correct_option": 1})
    assert next(x for x in r.json()["questions"] if x["id"] == tf["id"])["options"] == ["True", "False"]


def test_add_and_delete_questions_keep_positions_contiguous(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    r = admin.post(f"/api/admin/exams/{e['id']}/questions", json={"type": "mcq", "text": "Pick one", "options": ["A1", "B1"], "correct_option": 0})
    assert r.status_code == 201 and len(r.json()["questions"]) == 12
    assert admin.post(f"/api/admin/exams/{e['id']}/questions", json={"type": "mcq", "text": "Bad", "options": ["only"], "correct_option": 0}).status_code == 422
    assert admin.post(f"/api/admin/exams/{e['id']}/questions", json={"type": "essay", "text": "x"}).status_code == 422
    first = e["questions"][0]["id"]
    r = admin.delete(f"/api/admin/exams/{e['id']}/questions/{first}")
    assert [q["position"] for q in r.json()["questions"]] == list(range(1, 12))


def test_regenerate_single_question(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    q = e["questions"][0]
    r = admin.post(f"/api/admin/exams/{e['id']}/questions/{q['id']}/regenerate")
    assert r.status_code == 200
    new = next(x for x in r.json()["questions"] if x["id"] == q["id"])
    assert new["text"] != q["text"] and new["type"] == "mcq" and new["marks"] == q["marks"]
    fake_ai.fail_with = AIError("Gemini rate limit or quota reached. Try again later.")
    assert admin.post(f"/api/admin/exams/{e['id']}/questions/{q['id']}/regenerate").status_code == 502


def test_update_exam_settings(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    r = admin.patch(f"/api/admin/exams/{e['id']}", json={"title": "Final", "duration_minutes": 90, "proctoring_mode": "strict"})
    assert r.status_code == 200 and r.json()["title"] == "Final" and r.json()["duration_minutes"] == 90 and r.json()["proctoring_mode"] == "strict"
    assert admin.patch(f"/api/admin/exams/{e['id']}", json={"proctoring_mode": "x"}).status_code == 422


def test_publish_flow_and_immutability(admin, mat, fake_ai):
    e = make_exam(admin, mat)
    r = admin.post(f"/api/admin/exams/{e['id']}/publish")
    assert r.status_code == 200 and r.json()["status"] == "published" and r.json()["published_at"]
    assert admin.post(f"/api/admin/exams/{e['id']}/publish").status_code == 409
    qid = e["questions"][0]["id"]
    assert admin.patch(f"/api/admin/exams/{e['id']}/questions/{qid}", json={"text": "x"}).status_code == 409
    assert admin.delete(f"/api/admin/exams/{e['id']}/questions/{qid}").status_code == 409
    assert admin.patch(f"/api/admin/exams/{e['id']}", json={"title": "x"}).status_code == 409
    assert admin.post(f"/api/admin/exams/{e['id']}/regenerate", json={}).status_code == 409
    assert admin.delete(f"/api/admin/exams/{e['id']}").status_code == 409
    assert admin.post(f"/api/admin/exams/{e['id']}/unpublish").json()["status"] == "draft"
    assert admin.delete(f"/api/admin/exams/{e['id']}").status_code == 204


def test_publish_requires_questions_and_valid_content(admin, mat, fake_ai, db):
    fake_ai.return_fewer_by = 100
    e = make_exam(admin, mat)
    assert admin.post(f"/api/admin/exams/{e['id']}/publish").status_code == 400
    fake_ai.return_fewer_by = 0
    e = make_exam(admin, mat)
    db.query(Question).filter_by(id=e["questions"][0]["id"]).update({"correct_option": 99})
    db.commit()
    r = admin.post(f"/api/admin/exams/{e['id']}/publish")
    assert r.status_code == 400 and "Question 1" in r.json()["detail"]


def test_list_exams_and_delete_cascades(admin, mat, fake_ai, db):
    e = make_exam(admin, mat)
    row = admin.get("/api/admin/exams").json()[0]
    assert row["question_count"] == 11 and row["total_marks"] == 19 and row["title"] == "Midterm"
    assert admin.delete(f"/api/admin/exams/{e['id']}").status_code == 204
    assert db.query(Question).count() == 0
    assert admin.get(f"/api/admin/exams/{e['id']}").status_code == 404
