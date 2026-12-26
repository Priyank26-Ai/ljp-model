"""
Browser end-to-end test of the AI viva.

    BASE_URL=http://localhost:3000 ADMIN_EMAIL=... ADMIN_PASSWORD=... python e2e/phase7_viva_flow.py

Needs the API with a working AI provider (AI_PROVIDER=fake is fine) and JOB_MODE=thread or celery.
"""
import os
import re
import sys
import time
import uuid

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("BASE_URL", "http://localhost:3000")
ADMIN_EMAIL = os.environ["ADMIN_EMAIL"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
RUN = uuid.uuid4().hex[:6]
TEXT = " ".join(f"Fact {i}: the process {i} turns input {i} into output {i} during stage {i}." for i in range(1, 80))
GOOD = "The process turns the input into the output during a particular stage of the pipeline, which is how the material describes it."


def step(msg):
    print(f"  ✓ {msg}", flush=True)


def ui_login(page, email, password):
    page.goto(f"{BASE}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()


def send(page, text):
    page.get_by_label("Your answer").fill(text)
    page.get_by_role("button", name="Send answer").click()


def main():
    with sync_playwright() as p:
        api = p.request.new_context(base_url=BASE)
        assert api.post("/api/auth/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).ok
        mat = api.post("/api/admin/materials/text", data={"title": f"Notes {RUN}", "text": TEXT}).json()
        for _ in range(40):
            if api.get(f"/api/admin/materials/{mat['id']}").json()["status"] == "ready":
                break
            time.sleep(0.5)

        # ---- admin creates the viva through the UI form
        browser = p.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        actx = browser.new_context()
        admin = actx.new_page()
        ui_login(admin, ADMIN_EMAIL, ADMIN_PASSWORD)
        admin.wait_for_url(re.compile(r"/admin$"))
        admin.goto(f"{BASE}/admin/exams/new")
        admin.get_by_label("Type").select_option("viva")
        expect(admin.get_by_role("heading", name="Create AI viva")).to_be_visible()
        admin.get_by_placeholder("Exam title").fill(f"Viva {RUN}")
        admin.get_by_label("Conceptual questions count").fill("2")
        admin.get_by_label("Practical / scenario questions count").fill("1")
        admin.get_by_text(f"Notes {RUN}").click()
        admin.get_by_role("button", name="Generate viva questions").click()
        admin.wait_for_url(re.compile(r"/admin/exams/\d+$"))
        exam_id = int(admin.url.rsplit("/", 1)[1])
        expect(admin.get_by_text("Conceptual").first).to_be_visible(timeout=30000)
        expect(admin.get_by_text("Practical").first).to_be_visible()
        expect(admin.get_by_text("Key points (used by AI").first).to_be_visible()
        step("admin created a viva from the form; questions are labelled conceptual/practical with key points")
        assert api.post(f"/api/admin/exams/{exam_id}/publish").ok

        c = api.post("/api/admin/students", data={"email": f"vera.{RUN}@example.com", "full_name": f"Vera {RUN}"}).json()
        email, temp = c["student"]["email"], c["temp_password"]
        s = p.request.new_context(base_url=BASE)
        assert s.post("/api/auth/login", data={"email": email, "password": temp}).ok
        assert s.post("/api/auth/change-password", data={"current_password": temp, "new_password": "StudentPass123"}).ok
        assert api.post(f"/api/admin/exams/{exam_id}/assign", data={"emails": [email]}).ok

        # ---- student takes the viva
        sctx = browser.new_context(permissions=["microphone"])
        page = sctx.new_page()
        ui_login(page, email, "StudentPass123")
        page.wait_for_url(re.compile(r"/student$"))
        page.get_by_role("link", name=re.compile("Start Viva")).click()
        expect(page.get_by_text("An AI examiner asks you one question at a time")).to_be_visible()
        page.get_by_role("button", name="Start Viva").click()
        expect(page.get_by_text("Question 1 of 3")).to_be_visible()
        expect(page.get_by_text("conceptual", exact=True)).to_be_visible()
        first_q = page.locator("main div.rounded-2xl").first.inner_text()
        assert "Examiner" in first_q
        step("student sees the Start Viva link, intro, and the AI's first question")

        body_text = page.inner_text("body")
        assert "Key points" not in body_text and "marks" not in body_text.lower()
        send(page, "Not sure")
        expect(page.get_by_text("Examiner · follow-up")).to_be_visible(timeout=15000)
        step("a vague answer gets one AI follow-up")

        page.reload()
        expect(page.get_by_text("Not sure")).to_be_visible()
        expect(page.get_by_text("Examiner · follow-up")).to_be_visible()
        step("conversation survives a page reload")

        # answer the follow-up BY VOICE: record, transcribe, check the text, send
        page.get_by_role("button", name=re.compile("Answer by voice")).click()
        expect(page.get_by_text("Recording…")).to_be_visible()
        page.wait_for_timeout(2500)
        page.get_by_role("button", name=re.compile("Stop")).click()
        expect(page.get_by_label("Your answer")).to_have_value(re.compile("spoken answer"), timeout=15000)
        expect(page.get_by_text("Transcribed from your voice")).to_be_visible()
        page.get_by_label("Your answer").fill(page.get_by_label("Your answer").input_value() + " Edited by me.")
        page.get_by_role("button", name="Send answer").click()
        step("student answered by voice: recorded, transcribed, edited the text, sent")
        expect(page.get_by_text("Question 2 of 3")).to_be_visible(timeout=15000)
        send(page, GOOD)
        expect(page.get_by_text("Question 3 of 3")).to_be_visible(timeout=15000)
        expect(page.get_by_text("practical", exact=True)).to_be_visible()
        send(page, GOOD)
        expect(page.get_by_text("Viva completed")).to_be_visible(timeout=15000)
        step("student answered all three questions and the viva completed")

        # student cannot reach results or answer further
        assert s.get(f"/api/admin/exams/{exam_id}/results").status == 403
        sc = sctx.request
        assert sc.post(f"{BASE}/api/student/viva/{exam_id}/answer", data={"text": "again"}).status == 409
        step("student cannot see results or answer after the viva")

        # ---- AI grading + admin review
        rows = []
        for _ in range(40):
            rows = api.get(f"/api/admin/exams/{exam_id}/results").json()["attempts"]
            if rows and rows[0]["grading_status"] == "graded":
                break
            time.sleep(0.5)
        assert rows and rows[0]["grading_status"] == "graded" and rows[0]["score"] > 0, rows
        aid = rows[0]["attempt_id"]
        step(f"AI graded the viva in the background (score {rows[0]['score']}/{rows[0]['max_score']})")

        admin.goto(f"{BASE}/admin/exams/{exam_id}/results/{aid}")
        expect(admin.get_by_text("Viva conversation:").first).to_be_visible()
        expect(admin.get_by_text("Not sure").first).to_be_visible()  # the stored student answer
        expect(admin.get_by_text("Student (voice):").first).to_be_visible()
        expect(admin.get_by_text("Edited by me.").first).to_be_visible()
        expect(admin.get_by_text("Examiner: ").first).to_be_visible()
        expect(admin.get_by_text("AI graded this viva against the key points")).to_be_visible()
        expect(admin.get_by_placeholder(re.compile("Feedback")).first).to_have_value(re.compile("Covered"))  # AI feedback
        step("admin sees the stored conversation, key points and AI feedback")

        # admin overrides a mark through the UI
        row = admin.locator("form").first
        row.get_by_role("spinbutton").fill("1")
        row.get_by_placeholder(re.compile("Feedback")).fill("Reviewed by admin")
        row.get_by_role("button", name="Save grade").click()
        expect(row.get_by_text("Saved")).to_be_visible()
        d = api.get(f"/api/admin/exams/{exam_id}/results/{aid}").json()
        assert any(q["score"] == 1 and q["feedback"] == "Reviewed by admin" for q in d["questions"])
        step("admin override saved")

        browser.close()
    print("PHASE 7 (VIVA) E2E PASSED")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("E2E FAILED:", e)
        sys.exit(1)
