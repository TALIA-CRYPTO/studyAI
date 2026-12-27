"""End-to-end learning UI checks against an isolated local server."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from contextlib import contextmanager
from playwright.sync_api import sync_playwright, expect

HEADERS={"X-StudyAI-Request":"1"}


@contextmanager
def workspace():
    with tempfile.TemporaryDirectory() as data:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        base=f"http://127.0.0.1:{port}"
        env={k:v for k,v in os.environ.items() if not k.lower().endswith("_proxy") and k not in ("GEMINI_API_KEY","OPENAI_API_KEY")}
        env.update(STUDYAI_DATA_DIR=data,STUDYAI_INSECURE_HTTP="1",STUDYAI_ENABLE_CLOUD="0",
                   STUDYAI_ORIGIN=base,STUDYAI_ANSWER_FEEDBACK="1",STUDYAI_SPACED_REPETITION="1")
        server=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port),"--no-access-log"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(80):
                try:
                    with urllib.request.urlopen(base,timeout=.25) as r:
                        if r.status==200:break
                except Exception:time.sleep(.1)
            else:raise RuntimeError("Disposable server failed to start")
            with sync_playwright() as playwright:
                options={"headless":True}
                if os.getenv("STUDYAI_CHROMIUM"):options["executable_path"]=os.environ["STUDYAI_CHROMIUM"]
                browser=playwright.chromium.launch(**options)
                try:
                    page=browser.new_page()
                    page.goto(base)
                    page.locator("#toggleAccountMode").click()
                    page.locator("#accountUsername").fill("learningbrowser")
                    page.locator("#accountPassword").fill("synthetic-browser-password")
                    page.locator("#accountSubmit").click()
                    expect(page.locator(".app-container")).to_be_visible()
                    yield page,base
                finally:browser.close()
        finally:
            server.terminate()
            try:server.wait(timeout=10)
            except subprocess.TimeoutExpired:server.kill();server.wait()


class LearningBrowserTests(unittest.TestCase):
    def test_feedback_save_restore_change_and_remove(self):
        with workspace() as (page,base):
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            r=page.request.post(base+"/api/documents/notes",headers=HEADERS,data={"title":"Synthetic","content":"Chlorophyll is a pigment that absorbs light."})
            self.assertEqual(r.status,201)
            page.locator('[data-tab="chat"]').click()
            page.locator("#chatInput").fill("What is chlorophyll?")
            page.locator("#sendQuestionBtn").click()
            panel=page.locator(".answer-feedback")
            expect(panel).to_have_count(1,timeout=5000)
            panel.locator("select").select_option("helpful")
            panel.get_by_role("button",name="Save feedback").click()
            expect(panel.locator(".feedback-status")).to_have_text("Feedback saved")
            page.reload()
            page.locator('[data-tab="chat"]').click()
            expect(panel.locator("select")).to_have_value("helpful")
            panel.locator("select").select_option("incorrect_citation")
            panel.get_by_role("button",name="Save feedback").click()
            expect(panel.locator(".feedback-status")).to_have_text("Feedback saved")
            panel.get_by_role("button",name="Remove feedback").click()
            expect(panel.locator("select")).to_have_value("")
            expect(panel.locator(".feedback-status")).to_have_text("Feedback removed")
            self.assertEqual(errors,[])

    def test_review_deck_reveal_grade_source_and_persistence(self):
        with workspace() as (page,base):
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            title='<img src=x onerror="window.xssExecuted=1">'
            content="Chlorophyll is a pigment that absorbs light. <svg onload=window.xssExecuted=1>"
            r=page.request.post(base+"/api/documents/notes",headers=HEADERS,data={"title":title,"content":content})
            self.assertEqual(r.status,201)
            doc=r.json()["id"]
            page.locator('[data-tab="flashcards"]').click()
            expect(page.locator("#reviewPanel")).to_be_visible(timeout=5000)
            page.locator("#flashcardDocSelect").select_option(str(doc))
            page.locator("#reviewGenerateBtn").click()
            expect(page.locator("#reviewOverview")).to_contain_text("1 due",timeout=5000)
            page.locator("#reviewGenerateBtn").click()
            expect(page.locator("#reviewOverview")).to_contain_text("1 saved")
            page.locator("#reviewDueBtn").click()
            session=page.locator("#reviewSession")
            expect(session).to_contain_text("Explain Chlorophyll.")
            expect(session.locator(".review-answer")).to_have_count(0)
            session.get_by_role("button",name="Reveal answer").click()
            expect(session.locator(".review-answer")).to_have_text("Chlorophyll is a pigment that absorbs light.")
            session.get_by_text("Show source context").click()
            expect(session.locator("mark")).to_have_text("Chlorophyll is a pigment that absorbs light.")
            expect(session).to_contain_text("<svg onload=")
            self.assertEqual(session.locator("img,svg").count(),0)
            self.assertIsNone(page.evaluate("window.xssExecuted"))
            session.get_by_role("button",name="Good",exact=True).click()
            expect(session).to_contain_text("Review session complete")
            expect(page.locator("#reviewOverview")).to_contain_text("0 due")
            page.reload()
            page.locator('[data-tab="flashcards"]').click()
            expect(page.locator("#reviewOverview")).to_contain_text("1 reviewed")
            page.locator("#reviewDueBtn").click()
            expect(page.locator("#reviewSession")).to_contain_text("No cards are due")
            self.assertEqual(errors,[])

    def test_note_edit_from_inspection(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{"STUDYAI_DOCUMENT_EDITING":"1"}), workspace() as (page,base):
            r=page.request.post(base+"/api/documents/notes",headers=HEADERS,data={"title":"Editable synthetic note","content":"Chlorophyll is a pigment."})
            self.assertEqual(r.status,201)
            doc=r.json()["id"]
            page.locator('[data-tab="library"]').click()
            page.locator(f'[data-action="inspect"][data-doc-id="{doc}"]').click()
            page.locator('#editDocumentBtn').click()
            expect(page.locator('#editNoteContent')).to_have_value("Chlorophyll is a pigment.")
            page.locator('#editDocTitle').fill('<img src=x onerror="window.xssExecuted=1">')
            page.locator('#editNoteContent').fill("Chlorophyll is a revised synthetic pigment.")
            page.locator('#saveDocumentEdit').click()
            expect(page.locator('#chunksListContainer')).to_contain_text("revised synthetic pigment")
            self.assertEqual(page.locator('#chunksModalTitle img').count(),0)
            self.assertIsNone(page.evaluate("window.xssExecuted"))

    def test_personalized_dashboard_shows_due_and_feedback(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{"STUDYAI_PERSONAL_DASHBOARD":"1"}), workspace() as (page,base):
            r=page.request.post(base+"/api/documents/notes",headers=HEADERS,data={"title":"Synthetic","content":"Chlorophyll is a pigment.","category":"<img src=x onerror=window.xssExecuted=1>"})
            self.assertEqual(r.status,201)
            doc=r.json()["id"]
            self.assertEqual(page.request.post(base+f"/api/reviews/documents/{doc}",headers=HEADERS).status,200)
            q=page.request.post(base+"/api/questions",headers=HEADERS,data={"question":"What is chlorophyll?"}).json()
            self.assertEqual(page.request.put(base+f"/api/questions/{q['id']}/feedback",headers=HEADERS,data={"rating":"incorrect"}).status,200)
            page.reload()
            panel=page.locator('#personalStudyDashboard')
            expect(panel).to_be_visible()
            expect(panel).to_contain_text("1 due")
            expect(panel).to_contain_text("Incorrect: 1")
            expect(panel).to_contain_text("<img src=x")
            self.assertEqual(panel.locator('img').count(),0)
            panel.get_by_role("button",name="Review due cards").click()
            expect(page.locator('#pane-flashcards')).to_be_visible()
