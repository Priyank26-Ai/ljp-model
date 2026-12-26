def mk(admin, email="new@x.com", **kw):
    return admin.post("/api/admin/students", json={"email": email, "full_name": "New Student", **kw})


def test_endpoints_require_admin(anon, student_client):
    for method, url in [("get", "/api/admin/students"), ("post", "/api/admin/students"),
                        ("get", "/api/admin/batches"), ("post", "/api/admin/students/import")]:
        assert getattr(anon, method)(url).status_code == 401
        assert getattr(student_client, method)(url).status_code == 403


def test_create_generates_temp_password_that_works(admin, anon):
    r = mk(admin, "Fresh@X.com")
    assert r.status_code == 201
    data = r.json()
    assert data["student"]["email"] == "fresh@x.com"
    assert data["student"]["role"] == "student"
    assert data["student"]["must_change_password"] is True
    assert data["temp_password"]
    assert "password_hash" not in str(data)
    ok = anon.post("/api/auth/login", json={"email": "fresh@x.com", "password": data["temp_password"]})
    assert ok.status_code == 200


def test_create_with_explicit_password_not_echoed(admin):
    r = mk(admin, password="ChosenPass1")
    assert r.status_code == 201 and r.json()["temp_password"] is None


def test_create_duplicate_email_conflict(admin):
    assert mk(admin).status_code == 201
    assert mk(admin, "NEW@x.com").status_code == 409


def test_create_validation(admin):
    assert admin.post("/api/admin/students", json={"email": "not-an-email", "full_name": "A"}).status_code == 422
    assert admin.post("/api/admin/students", json={"email": "a@x.com", "full_name": "   "}).status_code == 422
    assert mk(admin, password="short").status_code == 422
    assert mk(admin, batch_id=9999).status_code == 400


def test_list_search_filter_pagination(admin):
    b = admin.post("/api/admin/batches", json={"name": "Batch A"}).json()
    for i in range(25):
        admin.post("/api/admin/students", json={"email": f"s{i}@x.com", "full_name": f"Student {i}", "batch_id": b["id"] if i < 5 else None})
    page1 = admin.get("/api/admin/students?page_size=10").json()
    assert page1["total"] == 25 and len(page1["items"]) == 10
    page3 = admin.get("/api/admin/students?page_size=10&page=3").json()
    assert len(page3["items"]) == 5
    assert admin.get("/api/admin/students?search=STUDENT 7").json()["total"] == 1
    assert admin.get("/api/admin/students?search=s2@").json()["total"] == 1
    by_batch = admin.get(f"/api/admin/students?batch_id={b['id']}").json()
    assert by_batch["total"] == 5 and by_batch["items"][0]["batch_name"] == "Batch A"
    assert admin.get("/api/admin/students?page_size=1000").status_code == 422


def test_list_excludes_admins(admin):
    assert admin.get("/api/admin/students").json()["total"] == 0


def test_update_student(admin):
    b = admin.post("/api/admin/batches", json={"name": "B1"}).json()
    sid = mk(admin).json()["student"]["id"]
    r = admin.patch(f"/api/admin/students/{sid}", json={"full_name": "Renamed", "batch_id": b["id"]})
    assert r.status_code == 200 and r.json()["full_name"] == "Renamed" and r.json()["batch_name"] == "B1"
    r = admin.patch(f"/api/admin/students/{sid}", json={"clear_batch": True})
    assert r.json()["batch_id"] is None
    assert admin.patch(f"/api/admin/students/{sid}", json={"batch_id": 999}).status_code == 400
    assert admin.patch(f"/api/admin/students/{sid}", json={"full_name": "  "}).status_code in (400, 422)


def test_deactivate_blocks_login_and_reactivate(admin, anon):
    created = mk(admin).json()
    sid, pw = created["student"]["id"], created["temp_password"]
    assert admin.delete(f"/api/admin/students/{sid}").status_code == 204
    assert anon.post("/api/auth/login", json={"email": "new@x.com", "password": pw}).status_code == 401
    assert admin.patch(f"/api/admin/students/{sid}", json={"is_active": True}).json()["is_active"] is True
    assert anon.post("/api/auth/login", json={"email": "new@x.com", "password": pw}).status_code == 200


def test_reset_password(admin, anon):
    created = mk(admin).json()
    sid, old = created["student"]["id"], created["temp_password"]
    new = admin.post(f"/api/admin/students/{sid}/reset-password").json()["temp_password"]
    assert new != old
    assert anon.post("/api/auth/login", json={"email": "new@x.com", "password": old}).status_code == 401
    assert anon.post("/api/auth/login", json={"email": "new@x.com", "password": new}).status_code == 200


def test_not_found_and_cannot_touch_admin_via_student_routes(admin, db):
    from app.models import User
    admin_id = db.query(User).filter_by(email="admin@test.com").one().id
    for url in (f"/api/admin/students/{admin_id}", "/api/admin/students/9999"):
        assert admin.get(url).status_code == 404
    assert admin.delete(f"/api/admin/students/{admin_id}").status_code == 404
    assert admin.post(f"/api/admin/students/{admin_id}/reset-password").status_code == 404
