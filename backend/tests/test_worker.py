from app import jobs
from app.worker import celery_app, generate_exam_task, process_material_task
from tests.test_exams_api import body, mat  # noqa: F401  (fixture)
from tests import samples


def test_celery_task_names_match_dispatcher_registry():
    assert set(jobs._registry()) <= set(celery_app.tasks)
    assert process_material_task.name == "process_material"
    assert generate_exam_task.name == "generate_exam"


def test_tasks_run_the_real_services(admin, fake_ai):
    m = admin.post("/api/admin/materials/text", json={"title": "T", "text": samples.LOREM * 3}).json()
    jobs.PENDING.clear()
    process_material_task.apply(args=[m["id"]]).get()
    assert admin.get(f"/api/admin/materials/{m['id']}").json()["status"] == "ready"
    e = admin.post("/api/admin/exams", json=body(m["id"])).json()
    jobs.PENDING.clear()
    generate_exam_task.apply(args=[e["id"], "all"]).get()
    assert admin.get(f"/api/admin/exams/{e['id']}").json()["generation_status"] == "done"
