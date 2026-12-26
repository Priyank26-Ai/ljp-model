"""
Viva voice with the browser's own speech recognition (used when the AI provider cannot transcribe, e.g. NVIDIA).
Headless Chromium has no speech service, so a fake SpeechRecognition is injected and the API reply is
rewritten to voice_engine=browser. This checks the UI wiring only; real recognition needs a real Chrome/Edge.
"""
import json
import os
import re
import sys
import time
import uuid

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("BASE_URL", "http://localhost:3000")
ADMIN_EMAIL, ADMIN_PASSWORD = os.environ["ADMIN_EMAIL"], os.environ["ADMIN_PASSWORD"]
RUN = uuid.uuid4().hex[:6]
TEXT = " ".join(f"Fact {i}: the process {i} turns input {i} into output {i} during stage {i}." for i in range(1, 80))
FAKE_SR = """
class FakeSR {
  start(){ this.done=false; }
  stop(){ // like a real recogniser: final result first, then end
    setTimeout(()=>{ this.onresult && this.onresult({resultIndex:0, results:[Object.assign([{transcript:'my browser heard this answer'}],{isFinal:true})]}); this.onend && this.onend(); }, 50); } }
window.SpeechRecognition = FakeSR;
"""


def main():
    with sync_playwright() as p:
        api = p.request.new_context(base_url=BASE)
        assert api.post("/api/auth/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).ok
        mat = api.post("/api/admin/materials/text", data={"title": f"N {RUN}", "text": TEXT}).json()
        for _ in range(40):
            if api.get(f"/api/admin/materials/{mat['id']}").json()["status"] == "ready":
                break
            time.sleep(0.5)
        exam = api.post("/api/admin/exams", data={"kind": "viva", "title": f"BV {RUN}", "duration_minutes": 30, "proctoring_mode": "off", "max_violations": 5,
                "config": {"material_ids": [mat["id"]], "counts": {"mcq": 0, "true_false": 0, "short": 1, "long": 0}, "viva": {"max_followups": 0}}}).json()
        for _ in range(60):
            exam = api.get(f"/api/admin/exams/{exam['id']}").json()
            if exam["generation_status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert exam["generation_status"] == "done", exam
        api.post(f"/api/admin/exams/{exam['id']}/publish")
        c = api.post("/api/admin/students", data={"email": f"bv.{RUN}@example.com", "full_name": f"BV {RUN}"}).json()
        email, temp = c["student"]["email"], c["temp_password"]
        s = p.request.new_context(base_url=BASE)
        s.post("/api/auth/login", data={"email": email, "password": temp})
        s.post("/api/auth/change-password", data={"current_password": temp, "new_password": "StudentPass123"})
        api.post(f"/api/admin/exams/{exam['id']}/assign", data={"emails": [email]})

        b = p.chromium.launch()
        ctx = b.new_context()
        ctx.add_init_script(FAKE_SR)

        def rewrite(route):
            r = route.fetch()
            try:
                d = r.json()
                if isinstance(d, dict) and "voice_engine" in d:
                    d["voice_engine"] = "browser"
                route.fulfill(response=r, body=json.dumps(d))
            except Exception:  # noqa: BLE001
                route.fulfill(response=r)

        ctx.route(re.compile(r".*/api/student/viva/\d+(/start)?$"), rewrite)
        page = ctx.new_page()
        page.goto(f"{BASE}/login")
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill("StudentPass123")
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url(re.compile(r"/student$"))
        page.goto(f"{BASE}/student/viva/{exam['id']}")
        page.get_by_role("button", name="Start Viva").click()
        page.get_by_role("button", name=re.compile("Answer by voice")).click()
        expect(page.get_by_text("Recording…")).to_be_visible()
        page.get_by_role("button", name=re.compile("Stop")).click()
        expect(page.get_by_label("Your answer")).to_have_value("my browser heard this answer")
        expect(page.get_by_text("Converted from your voice by your browser")).to_be_visible()
        page.get_by_role("button", name="Send answer").click()
        expect(page.get_by_text("Viva completed")).to_be_visible(timeout=15000)
        rows = []
        for _ in range(30):
            rows = api.get(f"/api/admin/exams/{exam['id']}/results").json()["attempts"]
            if rows and rows[0]["grading_status"] == "graded":
                break
            time.sleep(0.5)
        d = api.get(f"/api/admin/exams/{exam['id']}/results/{rows[0]['attempt_id']}").json()
        assert "Student (voice): my browser heard this answer" in d["questions"][0]["text_answer"]
        b.close()
    print("BROWSER VOICE E2E PASSED")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("E2E FAILED:", e)
        sys.exit(1)
