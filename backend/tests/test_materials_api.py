import io
import os

from app import jobs
from app.config import get_settings
from app.models import Material, MaterialChunk
from tests import samples


def up(admin, name, data, title=None):
    form = {"title": title} if title else {}
    return admin.post("/api/admin/materials", files={"file": (name, io.BytesIO(data), "application/octet-stream")}, data=form)


def test_requires_admin(anon, student_client):
    for c, code in ((anon, 401), (student_client, 403)):
        assert c.get("/api/admin/materials").status_code == code
        assert c.post("/api/admin/materials/text", json={"title": "t", "text": "x" * 60}).status_code == code
        assert up(c, "a.txt", b"x" * 100).status_code == code


def test_upload_is_async_then_ready(admin):
    r = up(admin, "bio.docx", samples.make_docx(), title="Biology")
    assert r.status_code == 201
    m = r.json()
    assert m["status"] == "pending" and m["title"] == "Biology" and m["kind"] == "docx"
    assert jobs.drain() == 1
    got = admin.get(f"/api/admin/materials/{m['id']}").json()
    assert got["status"] == "ready" and got["chunk_count"] >= 1 and got["char_count"] > 100
    assert "Chlorophyll" in got["preview"]


def test_title_defaults_to_filename(admin):
    assert up(admin, "Chapter 1.txt", b"x" * 100).json()["title"] == "Chapter 1"


def test_all_formats_process(admin):
    files = {"a.pdf": samples.make_pdf(), "b.pptx": samples.make_pptx(), "c.txt": (samples.LOREM * 2).encode(), "d.md": (samples.LOREM * 2).encode()}
    for name, data in files.items():
        assert up(admin, name, data).status_code == 201
    jobs.drain()
    assert {m["status"] for m in admin.get("/api/admin/materials").json()} == {"ready"}


def test_image_material_uses_ai_transcription(admin, fake_ai):
    assert up(admin, "scan.png", samples.make_png()).status_code == 201
    jobs.drain()
    assert admin.get("/api/admin/materials").json()[0]["status"] == "ready"


def test_rejects_bad_uploads_synchronously(admin):
    assert up(admin, "x.exe", b"MZ").status_code == 400
    assert up(admin, "x.pdf", b"fake").status_code == 400
    assert up(admin, "x.txt", b"").status_code == 400
    assert admin.get("/api/admin/materials").json() == []  # nothing was stored


def test_too_large(admin, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 1000)
    assert up(admin, "a.txt", b"a" * 1001).status_code == 413
    assert up(admin, "a.txt", b"a" * 1000).status_code == 201


def test_unreadable_file_ends_failed_with_reason(admin):
    m = up(admin, "tiny.txt", b"too short").json()
    jobs.drain()
    got = admin.get(f"/api/admin/materials/{m['id']}").json()
    assert got["status"] == "failed" and "No readable text" in got["error"]


def test_failed_material_can_be_reprocessed(admin):
    m = up(admin, "a.txt", b"too short").json()
    jobs.drain()
    assert admin.post(f"/api/admin/materials/{m['id']}/reprocess").status_code == 202
    jobs.drain()  # still fails, but the flow works
    assert admin.get(f"/api/admin/materials/{m['id']}").json()["status"] == "failed"


def test_pasted_text(admin):
    r = admin.post("/api/admin/materials/text", json={"title": "Syllabus", "text": samples.LOREM * 2})
    assert r.status_code == 201
    jobs.drain()
    assert admin.get(f"/api/admin/materials/{r.json()['id']}").json()["status"] == "ready"
    assert admin.post("/api/admin/materials/text", json={"title": "x", "text": "short"}).status_code == 422


def test_files_stored_under_random_names_and_deleted_with_material(admin, db):
    m = up(admin, "../../etc/passwd.txt", b"x" * 100).json()
    row = db.get(Material, m["id"])
    assert ".." not in row.storage_path and "passwd" not in row.storage_path
    path = os.path.join(get_settings().upload_dir, row.storage_path)
    assert os.path.exists(path)
    jobs.drain()
    assert admin.delete(f"/api/admin/materials/{m['id']}").status_code == 204
    assert not os.path.exists(path)
    assert db.query(MaterialChunk).count() == 0
    assert admin.get(f"/api/admin/materials/{m['id']}").status_code == 404


def test_queue_outage_returns_503_and_marks_failed(admin, monkeypatch):
    def boom(*a, **k):
        raise jobs.JobQueueError("Could not queue the background job. Is Redis running?")

    monkeypatch.setattr(jobs, "enqueue", boom)
    assert up(admin, "a.txt", b"x" * 100).status_code == 503
    assert admin.get("/api/admin/materials").json()[0]["status"] == "failed"
