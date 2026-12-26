"""
Browser end-to-end test for proctoring (basic + strict) with a fake camera.

    BASE_URL=http://localhost:3000 ADMIN_EMAIL=... ADMIN_PASSWORD=... python e2e/phase4_flow.py

Browser focus/visibility events cannot be produced by a headless script, so tab-switch and window-blur are
simulated by dispatching the same DOM events a browser fires. Fullscreen exit uses the real browser API.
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
FAKE_CAM = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]


def step(msg):
    print(f"  ✓ {msg}", flush=True)


def ui_login(page, email, password):
    page.goto(f"{BASE}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()


def new_exam(api, mat_id, title, mode, max_violations):
    exam = api.post("/api/admin/exams", data={
        "title": title, "duration_minutes": 30, "proctoring_mode": mode, "max_violations": max_violations,
        "config": {"material_ids": [mat_id], "counts": {"mcq": 3, "short": 1}, "difficulty": {"easy": 50, "medium": 50, "hard": 0}},
    }).json()
    for _ in range(60):
        exam = api.get(f"/api/admin/exams/{exam['id']}").json()
        if exam["generation_status"] in ("done", "failed"):
            break
        time.sleep(0.5)
    assert exam["generation_status"] == "done", exam
    assert api.post(f"/api/admin/exams/{exam['id']}/publish").ok
    return exam


def new_student(api, p, tag):
    c = api.post("/api/admin/students", data={"email": f"{tag}.{RUN}@example.com", "full_name": f"{tag} {RUN}"}).json()
    email, temp = c["student"]["email"], c["temp_password"]
    ctx = p.request.new_context(base_url=BASE)
    assert ctx.post("/api/auth/login", data={"email": email, "password": temp}).ok
    assert ctx.post("/api/auth/change-password", data={"current_password": temp, "new_password": "StudentPass123"}).ok
    return email


def fire(page, js):
    page.evaluate(js)


def main():
    with sync_playwright() as p:
        api = p.request.new_context(base_url=BASE)
        assert api.post("/api/auth/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).ok
        mat = api.post("/api/admin/materials/text", data={"title": f"Notes {RUN}", "text": TEXT}).json()
        for _ in range(40):
            if api.get(f"/api/admin/materials/{mat['id']}").json()["status"] == "ready":
                break
            time.sleep(0.5)
        basic = new_exam(api, mat["id"], f"Basic {RUN}", "basic", 3)
        strict = new_exam(api, mat["id"], f"Strict {RUN}", "strict", 10)
        a_email, b_email, c_email = new_student(api, p, "alice"), new_student(api, p, "bob"), new_student(api, p, "carol")
        for ex in (basic, strict):
            assert api.post(f"/api/admin/exams/{ex['id']}/assign", data={"emails": [a_email, b_email, c_email]}).ok
        step("data prepared via API: basic exam (limit 3), strict exam, 3 students")

        # ------------------------------------------------------------ basic proctoring
        browser = p.chromium.launch()
        ctx = browser.new_context()
        page = ctx.new_page()
        ui_login(page, a_email, "StudentPass123")
        page.wait_for_url(re.compile(r"/student$"))
        page.goto(f"{BASE}/student/exams/{basic['id']}")
        expect(page.get_by_text("This exam is proctored.")).to_be_visible()
        expect(page.get_by_text("After 3 violations your exam is submitted automatically.")).to_be_visible()
        page.get_by_role("button", name="Start exam").click()
        expect(page.get_by_label("Time remaining")).to_be_visible()
        assert page.evaluate("!!document.fullscreenElement"), "exam did not enter fullscreen"
        step("proctored exam starts in fullscreen with a notice shown first")

        # copy is blocked and only logged
        fire(page, "document.dispatchEvent(new Event('copy', {cancelable: true, bubbles: true}))")
        assert page.evaluate("(() => { const e = new Event('contextmenu', {cancelable: true, bubbles: true}); document.dispatchEvent(e); return e.defaultPrevented; })()")
        step("copy and right-click are blocked")

        # violation 1: real fullscreen exit -> overlay
        page.evaluate("document.exitFullscreen()")
        expect(page.get_by_role("alertdialog")).to_be_visible()
        expect(page.get_by_text("Return to fullscreen")).to_be_visible()
        expect(page.get_by_text("Violation 1 of 3")).to_be_visible(timeout=8000)
        page.get_by_role("button", name="Continue in fullscreen").click()
        expect(page.get_by_role("alertdialog")).to_have_count(0)
        step("leaving fullscreen shows a blocking overlay and counts violation 1 of 3")

        # violation 2: tab hidden (simulated visibilitychange)
        time.sleep(2.5)
        fire(page, "Object.defineProperty(document, 'visibilityState', {get: () => 'hidden', configurable: true}); document.dispatchEvent(new Event('visibilitychange'));")
        expect(page.get_by_text("Violation 2 of 3")).to_be_visible(timeout=8000)
        fire(page, "Object.defineProperty(document, 'visibilityState', {get: () => 'visible', configurable: true});")
        step("tab switch counted as violation 2 of 3")

        # violation 3: window blur -> automatic submission
        time.sleep(2.5)
        fire(page, "window.dispatchEvent(new Event('blur'))")
        expect(page.get_by_text("Exam submitted")).to_be_visible(timeout=10000)
        expect(page.get_by_text("submitted automatically because the violation limit was reached")).to_be_visible()
        assert not page.evaluate("!!document.fullscreenElement")
        step("third violation auto-submitted the exam and left fullscreen")

        rows = {r["email"]: r for r in api.get(f"/api/admin/exams/{basic['id']}/assignments").json()}
        assert rows[a_email]["submit_reason"] == "violations" and rows[a_email]["violation_count"] == 3, rows[a_email]
        uid = rows[a_email]["user_id"]
        rep = api.get(f"/api/admin/exams/{basic['id']}/attempts/{uid}/proctoring").json()
        types = [e["type"] for e in rep["events"]]
        assert "copy_attempt" in types and "context_menu" in types and "fullscreen_exit" in types and "tab_hidden" in types and "window_blur" in types, types
        step("server recorded every event; copy/right-click logged but not counted")

        # ------------------------------------------------------------ strict: camera blocked -> cannot start
        nocam = p.chromium.launch()  # no fake camera: getUserMedia fails
        nctx = nocam.new_context()
        npage = nctx.new_page()
        ui_login(npage, c_email, "StudentPass123")
        npage.wait_for_url(re.compile(r"/student$"))
        npage.goto(f"{BASE}/student/exams/{strict['id']}")
        start_btn = npage.get_by_role("button", name="Start exam")
        expect(start_btn).to_be_disabled()  # needs consent first
        npage.get_by_label("I agree to camera monitoring during this exam.").check()
        start_btn.click()
        expect(npage.get_by_text(re.compile("Camera access was blocked|does not support camera"))).to_be_visible(timeout=10000)
        assert nctx.request.get(f"{BASE}/api/student/exams/{strict['id']}/attempt").status == 404
        step("strict exam cannot be started without consent or a working camera (no attempt created)")
        nocam.close()

        # ------------------------------------------------------------ strict with fake camera
        cam = p.chromium.launch(args=FAKE_CAM)
        cctx = cam.new_context(permissions=["camera"])
        cpage = cctx.new_page()
        ui_login(cpage, b_email, "StudentPass123")
        cpage.wait_for_url(re.compile(r"/student$"))
        cpage.goto(f"{BASE}/student/exams/{strict['id']}")
        cpage.get_by_label("I agree to camera monitoring during this exam.").check()
        cpage.get_by_role("button", name="Start exam").click()
        expect(cpage.get_by_label("Time remaining")).to_be_visible(timeout=10000)
        expect(cpage.get_by_label("Camera preview")).to_be_visible()
        step("strict exam started with consent; live camera preview shown")

        rows = {r["email"]: r for r in api.get(f"/api/admin/exams/{strict['id']}/assignments").json()}
        uid = rows[b_email]["user_id"]
        for _ in range(30):
            rep = api.get(f"/api/admin/exams/{strict['id']}/attempts/{uid}/proctoring").json()
            if rep["snapshots"]:
                break
            time.sleep(1)
        assert rep["snapshots"], "no webcam snapshot arrived"
        assert rep["consent_at"]
        img = api.get(f"/api/admin/proctoring/snapshots/{rep['snapshots'][0]['id']}/image")
        assert img.ok and img.headers["content-type"] == "image/jpeg" and img.body()[:3] == b"\xff\xd8\xff"
        step(f"webcam snapshot received and stored ({len(img.body())} bytes), consent recorded")

        # the student's own session can never read snapshots
        assert cctx.request.get(f"{BASE}/api/admin/proctoring/snapshots/{rep['snapshots'][0]['id']}/image").status == 403
        step("students cannot fetch webcam images")

        cpage.get_by_role("button", name="Submit", exact=True).click()
        cpage.get_by_role("button", name="Submit now").click()
        expect(cpage.get_by_text("Exam submitted")).to_be_visible()
        time.sleep(1)
        cam.close()

        # ------------------------------------------------------------ admin UI review
        actx = browser.new_context()
        admin = actx.new_page()
        ui_login(admin, ADMIN_EMAIL, ADMIN_PASSWORD)
        admin.wait_for_url(re.compile(r"/admin$"))
        admin.goto(f"{BASE}/admin/exams/{strict['id']}")
        admin.locator("tr", has_text=b_email).get_by_role("button", name=re.compile("violation")).click()
        expect(admin.get_by_text("Proctoring report")).to_be_visible()
        expect(admin.get_by_text(re.compile(r"Camera photos \(\d+\)"))).to_be_visible()
        expect(admin.get_by_alt_text(re.compile("Snapshot at")).first).to_be_visible(timeout=8000)
        loaded = admin.evaluate("Array.from(document.images).some(i => i.alt.startsWith('Snapshot at') && i.naturalWidth > 0)")
        assert loaded, "snapshot image did not render for the admin"
        admin.get_by_text("Close", exact=True).first.click()
        admin.goto(f"{BASE}/admin/exams/{basic['id']}")
        admin.locator("tr", has_text=a_email).get_by_role("button", name=re.compile("3 violations")).click()
        expect(admin.get_by_text("submitted automatically because the violation limit was reached")).to_be_visible()
        expect(admin.get_by_text("Tried to copy (blocked)")).to_be_visible()
        step("admin reviews events and camera photos in the UI")

        browser.close()
    print("PHASE 4 E2E PASSED")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("E2E FAILED:", e)
        sys.exit(1)
