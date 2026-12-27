"""Run against a disposable HTTPS-equivalent loopback dev server using Chromium."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect


class BrowserSecurityTest(unittest.TestCase):
    def test_private_account_and_untrusted_note_rendering(self):
        with tempfile.TemporaryDirectory() as data:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            base=f"http://127.0.0.1:{port}"
            env={k:v for k,v in os.environ.items() if not k.lower().endswith("_proxy") and k not in ("GEMINI_API_KEY","OPENAI_API_KEY")}
            env.update(STUDYAI_DATA_DIR=data,STUDYAI_INSECURE_HTTP="1",STUDYAI_ENABLE_CLOUD="0",STUDYAI_ORIGIN=base)
            server=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port),"--no-access-log"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                for _ in range(80):
                    try:
                        with urllib.request.urlopen(base,timeout=.25) as response:
                            if response.status==200:break
                    except Exception:time.sleep(.1)
                else:self.fail("Disposable dev server failed to start")
                with sync_playwright() as playwright:
                    options={"headless":True}
                    if os.getenv("STUDYAI_CHROMIUM"):
                        options["executable_path"]=os.environ["STUDYAI_CHROMIUM"]
                    browser=playwright.chromium.launch(**options)
                    page=browser.new_page()
                    errors=[]
                    page.on("pageerror",lambda error:errors.append(str(error)))
                    page.goto(base)
                    expect(page.locator("#accountScreen")).to_be_visible()
                    page.locator("#toggleAccountMode").click()
                    page.locator("#accountUsername").fill("browseralice")
                    page.locator("#accountPassword").fill("synthetic-browser-password")
                    page.locator("#accountSubmit").click()
                    expect(page.locator(".app-container")).to_be_visible()
                    page.locator("#openAddNoteBtn").click()
                    title='<img src=x onerror="window.xssExecuted=1">'
                    page.locator("#noteTitle").fill(title)
                    page.locator("#noteContent").fill("Synthetic safe content. <svg onload=window.xssExecuted=1>")
                    page.locator("#addNoteForm button[type=submit]").click()
                    expect(page.locator("#addNoteModal")).not_to_have_class("modal-overlay active")
                    page.locator('[data-tab="library"]').click()
                    expect(page.locator(".doc-card-title")).to_have_text(title)
                    self.assertEqual(page.locator(".doc-card-title img").count(),0)
                    page.locator('#pane-library [data-action="inspect"]').first.click()
                    expect(page.locator(".chunk-item-content")).to_contain_text("<svg onload=")
                    self.assertEqual(page.locator(".chunk-item-content svg").count(),0)
                    self.assertIsNone(page.evaluate("window.xssExecuted"))
                    page.locator("#closeChunksModalBtn").click()
                    page.locator('[data-tab="chat"]').click()
                    page.locator("#chatInput").fill("What is synthetic content?")
                    page.locator("#sendQuestionBtn").click()
                    expect(page.locator(".message-assistant").filter(has_text="Synthetic safe content.")).to_be_visible(timeout=5000)
                    page.reload()
                    page.locator('[data-tab="chat"]').click()
                    expect(page.locator(".message-user").filter(has_text="What is synthetic content?")).to_have_count(1,timeout=3000)
                    expect(page.locator(".message-assistant").filter(has_text="Synthetic safe content.")).to_have_count(1)
                    page.locator('[data-tab="library"]').click()
                    page.locator('[data-tab="chat"]').click()
                    expect(page.locator(".message-user").filter(has_text="What is synthetic content?")).to_have_count(1)
                    page.locator("#logoutBtn").click()
                    expect(page.locator("#accountScreen")).to_be_visible()
                    page.locator("#toggleAccountMode").click()
                    page.locator("#accountUsername").fill("browserbob")
                    page.locator("#accountPassword").fill("synthetic-browser-password")
                    page.locator("#accountSubmit").click()
                    expect(page.locator(".app-container")).to_be_visible()
                    page.locator('[data-tab="library"]').click()
                    expect(page.locator(".empty-state").filter(has_text="No documents found")).to_be_visible()
                    self.assertEqual(page.locator(".doc-card").count(),0)
                    self.assertEqual(errors,[])
                    browser.close()
            finally:
                server.terminate()
                try:server.wait(timeout=10)
                except subprocess.TimeoutExpired:server.kill(); server.wait()


if __name__=="__main__":
    unittest.main()
