import io


def upload(admin, text, name="s.csv"):
    return admin.post("/api/admin/students/import", files={"file": (name, io.BytesIO(text.encode("utf-8")), "text/csv")})


def test_import_happy_path(admin, anon):
    csv_text = "email,full_name,batch,password\n" \
               "a@x.com,Alice,Class 10,\n" \
               "B@x.com,Bob,class 10,MyOwnPass1\n" \
               "c@x.com,Carol,,\n"
    r = upload(admin, csv_text)
    assert r.status_code == 200
    data = r.json()
    assert len(data["created"]) == 3 and data["skipped"] == []
    by_email = {c["email"]: c for c in data["created"]}
    assert by_email["a@x.com"]["temp_password"] and by_email["b@x.com"]["temp_password"] is None
    assert anon.post("/api/auth/login", json={"email": "a@x.com", "password": by_email["a@x.com"]["temp_password"]}).status_code == 200
    assert anon.post("/api/auth/login", json={"email": "b@x.com", "password": "MyOwnPass1"}).status_code == 200
    batches = admin.get("/api/admin/batches").json()
    assert len(batches) == 1 and batches[0]["student_count"] == 2  # batch matched case-insensitively


def test_import_skips_bad_rows_and_duplicates(admin):
    admin.post("/api/admin/students", json={"email": "exists@x.com", "full_name": "E"})
    csv_text = "email,full_name,password\n" \
               "exists@x.com,Dup,\n" \
               "bad-email,Bad,\n" \
               "ok@x.com,,\n" \
               "dup@x.com,One,\n" \
               "DUP@x.com,Two,\n" \
               "short@x.com,Short,abc\n" \
               "fine@x.com,Fine,\n"
    data = upload(admin, csv_text).json()
    assert [c["email"] for c in data["created"]] == ["dup@x.com", "fine@x.com"]
    reasons = {s["email"]: s["reason"] for s in data["skipped"]}
    assert "already exists" in reasons["exists@x.com"]
    assert "Invalid email" in reasons["bad-email"]
    assert "full_name" in reasons["ok@x.com"]
    assert "already exists" in reasons["dup@x.com".upper().lower()] or any(s["row"] == 6 for s in data["skipped"])
    assert "Password" in reasons["short@x.com"]


def test_import_handles_utf8_bom_and_header_case(admin):
    csv_text = "﻿Email, Full_Name\nbom@x.com,Bom User\n"
    assert len(upload(admin, csv_text).json()["created"]) == 1


def test_import_rejects_missing_columns_bad_encoding_and_size(admin):
    assert upload(admin, "name,mail\nx,y\n").status_code == 400
    r = admin.post("/api/admin/students/import", files={"file": ("s.csv", io.BytesIO(b"\xff\xfe\x00bad"), "text/csv")})
    assert r.status_code == 400
    big = "email,full_name\n" + "".join(f"u{i}@x.com,U{i}\n" for i in range(501))
    assert upload(admin, big).status_code == 400
    huge = "email,full_name\n" + ("a" * 1_100_000)
    assert upload(admin, huge).status_code == 413


def test_import_all_rows_atomic_count(admin):
    csv_text = "email,full_name\n" + "".join(f"u{i}@x.com,U{i}\n" for i in range(50))
    assert len(upload(admin, csv_text).json()["created"]) == 50
    assert admin.get("/api/admin/students").json()["total"] == 50


def test_batch_crud(admin):
    r = admin.post("/api/admin/batches", json={"name": "  Morning  "})
    assert r.status_code == 201 and r.json()["name"] == "Morning"
    bid = r.json()["id"]
    assert admin.post("/api/admin/batches", json={"name": "MORNING"}).status_code == 409
    other = admin.post("/api/admin/batches", json={"name": "Evening"}).json()["id"]
    assert admin.patch(f"/api/admin/batches/{other}", json={"name": "morning"}).status_code == 409
    assert admin.patch(f"/api/admin/batches/{bid}", json={"name": "Morning 2"}).json()["name"] == "Morning 2"
    assert admin.patch("/api/admin/batches/999", json={"name": "x"}).status_code == 404
    assert admin.post("/api/admin/batches", json={"name": "  "}).status_code == 422
    assert admin.delete(f"/api/admin/batches/{other}").status_code == 204
    assert admin.delete(f"/api/admin/batches/{other}").status_code == 404


def test_cannot_delete_batch_with_students(admin):
    bid = admin.post("/api/admin/batches", json={"name": "B"}).json()["id"]
    admin.post("/api/admin/students", json={"email": "a@x.com", "full_name": "A", "batch_id": bid})
    assert admin.delete(f"/api/admin/batches/{bid}").status_code == 409
    assert admin.get("/api/admin/batches").json()[0]["student_count"] == 1
