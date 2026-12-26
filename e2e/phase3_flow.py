"""
Browser end-to-end test: admin assigns an exam, a student takes it, admin sees it submitted.

Usage (stack must be running, see e2e/README.md):
    pip install playwright && playwright install chromium
    BASE_URL=http://localhost:3000 ADMIN_EMAIL=... ADMIN_PASSWORD=... python e2e/phase3_flow.py
Set DB_PATH to a SQLite file to also test the timer expiry path (only for local sqlite runs).
"""
import os
import re
import sqlite3
import sys
import time
import uuid

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("BASE_URL", "http://localhost:3000")
ADMIN_EMAIL = os.environ["ADMIN_EMAIL"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
DB_PATH = os.environ.get("DB_PATH")
RUN = uuid.uuid4().hex[:6]
TEXT = " ".join(f"Fact {i}: the process {i} turns input {i} into output {i} during stage {i}." for i in range(1, 80))


def step(msg):
    print(f"  ✓ {msg}", flush=True)


def ui_login(page, email, password):
    page.goto(f"{BASE}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()


def main():
    with sync_playwright() as p:
        api = p.request.new_context(base_url=BASE)
        r = api.post("/api/auth/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
        assert r.ok, r.text()
        mat = api.post("/api/admin/materials/text", data={"title": f"Notes {RUN}", "text": TEXT}).json()
        for _ in range(40):
            if api.get(f"/api/admin/materials/{mat['id']}").json()["status"] == "ready":
                break
            time.sleep(0.5)
        exam = api.post("/api/admin/exams", data={
            "title": f"E2E exam {RUN}", "duration_minutes": 30, "negative_marking": 0.25, "proctoring_mode": "off",
            "config": {"material_ids": [mat["id"]], "counts": {"mcq": 3, "true_false": 1, "short": 1}, "difficulty": {"easy": 40, "medium": 40, "hard": 20}},
        }).json()
        for _ in range(60):
            exam = api.get(f"/api/admin/exams/{exam['id']}").json()
            if exam["generation_status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert exam["generation_status"] == "done" and len(exam["questions"]) == 5, exam
        assert api.post(f"/api/admin/exams/{exam['id']}/publish").ok
        students = {}
        for n in (1, 2):
            c = api.post("/api/admin/students", data={"email": f"stu{n}.{RUN}@example.com", "full_name": f"Student {n} {RUN}"}).json()
            students[n] = (c["student"]["email"], c["temp_password"])
        step("data prepared via API (material, exam, 2 students)")

        browser = p.chromium.launch()

        # ---- admin assigns through the UI
        actx = browser.new_context()
        admin = actx.new_page()
        ui_login(admin, ADMIN_EMAIL, ADMIN_PASSWORD)
        admin.wait_for_url(re.compile(r"/admin$"))
        admin.goto(f"{BASE}/admin/exams/{exam['id']}")
        expect(admin.get_by_text("Assign to students")).to_be_visible()
        admin.get_by_placeholder("Or individual student emails").fill(f"{students[1][0]}, {students[2][0]}")
        admin.get_by_role("button", name="Assign", exact=True).click()
        expect(admin.get_by_text("Assigned 2 new student(s)")).to_be_visible()
        step("admin assigned the exam to 2 students in the UI")

        # ---- student 1: forced password change, then takes the exam
        sctx = browser.new_context()
        stu = sctx.new_page()
        ui_login(stu, *students[1])
        stu.wait_for_url(re.compile(r"/change-password"))
        stu.get_by_label("Current password").fill(students[1][1])
        stu.get_by_label("New password (8-72 characters)").fill("NewStudentPass1")
        stu.get_by_label("Confirm new password").fill("NewStudentPass1")
        stu.get_by_role("button", name="Save password").click()
        stu.wait_for_url(re.compile(r"/student$"))
        step("student was forced to change the temporary password")
        expect(stu.get_by_text(f"E2E exam {RUN}")).to_be_visible()
        stu.get_by_role("link", name="Open exam").click()
        expect(stu.get_by_role("button", name="Start exam")).to_be_visible()
        stu.get_by_role("button", name="Start exam").click()
        timer = stu.get_by_label("Time remaining")
        expect(timer).to_be_visible()
        assert re.match(r"^(29|30):\d\d$", timer.inner_text()), timer.inner_text()
        step(f"exam started, timer shows {timer.inner_text()}")

        # answer Q1 (MCQ), check it autosaves, reload, answer is still there
        first_radio = stu.get_by_role("radio").nth(2)
        first_radio.check()
        expect(stu.get_by_text("All answers saved")).to_be_visible(timeout=8000)
        stu.reload()
        expect(stu.get_by_role("radio").nth(2)).to_be_checked(timeout=8000)
        step("answer autosaved and restored after a page reload")

        # go to the short-answer question via navigator and type
        stu.get_by_label(re.compile(r"^Question 5")).click()
        stu.get_by_placeholder("Type your answer here").fill("My written answer")
        expect(stu.get_by_text("All answers saved")).to_be_visible(timeout=8000)
        step("typed answer autosaved")

        # the student UI must never show correctness or marks obtained
        body = stu.inner_text("body").lower()
        assert "correct answer" not in body and "explanation" not in body and "your score" not in body

        # submit
        stu.get_by_role("button", name="Submit", exact=True).click()
        expect(stu.get_by_text("You have 3 unanswered questions")).to_be_visible()
        stu.get_by_role("button", name="Submit now").click()
        expect(stu.get_by_text("Exam submitted")).to_be_visible()
        body = stu.inner_text("body").lower()
        assert not re.search(r"\bscore\b|\bmarks obtained\b|\bresult:", body), body
        step("submitted; confirmation shows no score")
        stu.goto(f"{BASE}/student")
        expect(stu.get_by_text("Submitted", exact=True)).to_be_visible()
        stu.goto(f"{BASE}/student/exams/{exam['id']}")
        expect(stu.get_by_text("Exam submitted")).to_be_visible()
        step("re-opening a submitted exam does not allow a second attempt")

        # a student cannot open admin pages or admin APIs
        stu.goto(f"{BASE}/admin")
        stu.wait_for_url(re.compile(r"/student"))
        assert sctx.request.get(f"{BASE}/api/admin/exams").status == 403
        step("student is blocked from admin UI and API")

        # ---- admin sees the submission
        admin.goto(f"{BASE}/admin/exams/{exam['id']}")
        row = admin.locator("tr", has_text=students[1][0])
        expect(row.get_by_text("submitted")).to_be_visible(timeout=8000)
        step("admin sees student 1 as submitted")

        # ---- student 2: timer expiry auto-submits (needs direct DB access, sqlite only)
        if DB_PATH:
            s2ctx = browser.new_context()
            s2 = s2ctx.new_page()
            ui_login(s2, *students[2])
            s2.wait_for_url(re.compile(r"/change-password"))
            s2.get_by_label("Current password").fill(students[2][1])
            s2.get_by_label("New password (8-72 characters)").fill("NewStudentPass2")
            s2.get_by_label("Confirm new password").fill("NewStudentPass2")
            s2.get_by_role("button", name="Save password").click()
            s2.wait_for_url(re.compile(r"/student$"))
            s2.goto(f"{BASE}/student/exams/{exam['id']}")
            s2.get_by_role("button", name="Start exam").click()
            expect(s2.get_by_label("Time remaining")).to_be_visible()
            s2.get_by_role("radio").first.check()
            expect(s2.get_by_text("All answers saved")).to_be_visible(timeout=8000)
            con = sqlite3.connect(DB_PATH)
            con.execute("UPDATE attempts SET deadline_at = datetime('now', '+4 seconds') WHERE user_id = (SELECT id FROM users WHERE email = ?)", (students[2][0],))
            con.commit(); con.close()
            s2.reload()
            expect(s2.get_by_text("Exam submitted")).to_be_visible(timeout=15000)
            step("when the server deadline passes the exam is submitted automatically")
            admin.goto(f"{BASE}/admin/exams/{exam['id']}")
            row = admin.locator("tr", has_text=students[2][0])
            expect(row.get_by_text("auto (time up)")).to_be_visible(timeout=8000)
            step("admin sees student 2 as auto-submitted (time up)")

        browser.close()
    print("PHASE 3 E2E PASSED")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("E2E FAILED:", e)
        sys.exit(1)
