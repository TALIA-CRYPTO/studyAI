"""Browser regression against a disposable local app; no production data or cloud."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from playwright.sync_api import sync_playwright, expect


class SourceBrowserTests(unittest.TestCase):
    def test_used_citation_highlight_and_stale_source(self):
        with tempfile.TemporaryDirectory() as data:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            base=f"http://127.0.0.1:{port}"
            env={k:v for k,v in os.environ.items() if not k.lower().endswith("_proxy") and k not in ("GEMINI_API_KEY","OPENAI_API_KEY")}
            env.update(STUDYAI_DATA_DIR=data,STUDYAI_INSECURE_HTTP="1",STUDYAI_ENABLE_CLOUD="0",STUDYAI_ORIGIN=base,STUDYAI_SOURCE_VERIFICATION="1")
            server=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port),"--no-access-log"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                for _ in range(80):
                    try:
                        with urllib.request.urlopen(base,timeout=.25) as response:
                            if response.status==200:break
                    except Exception:time.sleep(.1)
                else:self.fail("Disposable server failed to start")
                with sync_playwright() as playwright:
                    options={"headless":True}
                    if os.getenv("STUDYAI_CHROMIUM"):
                        options["executable_path"]=os.environ["STUDYAI_CHROMIUM"]
                    browser=playwright.chromium.launch(**options)
                    page=browser.new_page()
                    errors=[]
                    page.on("pageerror",lambda e:errors.append(str(e)))
                    page.goto(base)
                    page.locator("#toggleAccountMode").click()
                    page.locator("#accountUsername").fill("sourcebrowser")
                    page.locator("#accountPassword").fill("synthetic-browser-password")
                    page.locator("#accountSubmit").click()
                    expect(page.locator(".app-container")).to_be_visible()
                    headers={"X-StudyAI-Request":"1"}
                    title='<img src=x onerror="window.xssExecuted=1">'
                    content='Background sentence. Chlorophyll absorbs light in chloroplasts. <svg onload=window.xssExecuted=1>'
                    note=page.request.post(base+"/api/documents/notes",data={"title":title,"content":content},headers=headers)
                    self.assertEqual(note.status,201)
                    page.locator('[data-tab="chat"]').click()
                    page.locator("#chatInput").fill("What is chlorophyll?")
                    page.locator("#sendQuestionBtn").click()
                    link=page.locator(".message-bubble .inline-source-button")
                    expect(link).to_have_count(1,timeout=5000)
                    link.click()
                    dialog=page.locator("#sourceDialog")
                    expect(dialog).to_be_visible()
                    expect(dialog.locator("mark")).to_have_text("Chlorophyll absorbs light in chloroplasts.")
                    expect(dialog.locator("#sourceDialogTitle")).to_have_text(title)
                    expect(dialog).to_contain_text("Background sentence.")
                    expect(dialog).to_contain_text("<svg onload=")
                    self.assertEqual(dialog.locator("img,svg").count(),0)
                    self.assertIsNone(page.evaluate("window.xssExecuted"))
                    page.keyboard.press("Escape")
                    expect(dialog).not_to_be_visible()
                    page.reload()
                    page.locator('[data-tab="chat"]').click()
                    expect(link).to_have_count(1)
                    self.assertEqual(page.request.delete(base+f"/api/documents/{note.json()['id']}",headers=headers).status,200)
                    link.click()
                    expect(dialog).to_contain_text("Cited source unavailable")
                    expect(dialog.locator("mark")).to_have_count(0)
                    page.keyboard.press("Escape")
                    page.reload()
                    page.locator('[data-tab="chat"]').click()
                    expect(page.locator(".source-unavailable")).to_be_visible()
                    expect(link).to_have_count(0)
                    self.assertEqual(errors,[])
                    browser.close()
            finally:
                server.terminate()
                try:server.wait(timeout=10)
                except subprocess.TimeoutExpired:server.kill();server.wait()
