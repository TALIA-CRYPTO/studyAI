"""Run a disposable TLS-enabled production-profile server (not a live deployment)."""
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect


class ProductionBrowserTest(unittest.TestCase):
    def test_secure_cookie_origin_and_logout_over_tls(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);data=root/'data';data.mkdir(mode=0o700)
            cert=root/'cert.pem';key=root/'key.pem'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                '-subj','/CN=127.0.0.1','-addext','subjectAltName=IP:127.0.0.1','-keyout',str(key),'-out',str(cert)],
                check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            base=f'https://127.0.0.1:{port}'
            env={k:v for k,v in os.environ.items() if not k.lower().endswith('_proxy') and k not in ('GEMINI_API_KEY','OPENAI_API_KEY')}
            env.update(STUDYAI_DATA_DIR=str(data),STUDYAI_PRODUCTION_PREFLIGHT='1',STUDYAI_INSECURE_HTTP='0',
                       STUDYAI_ENABLE_CLOUD='0',STUDYAI_ORIGIN=base,WEB_CONCURRENCY='1')
            server=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(port),
                '--ssl-keyfile',str(key),'--ssl-certfile',str(cert),'--no-access-log','--no-proxy-headers'],
                env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                tls=ssl.create_default_context(cafile=str(cert))
                for _ in range(100):
                    if server.poll() is not None:self.fail('Production-profile server exited')
                    try:
                        with urllib.request.urlopen(base+'/healthz',context=tls,timeout=.3) as response:
                            if response.status==200:break
                    except Exception:time.sleep(.1)
                else:self.fail('TLS server not ready')
                with sync_playwright() as pw:
                    opts={'headless':True}
                    if os.getenv('STUDYAI_CHROMIUM'):opts['executable_path']=os.environ['STUDYAI_CHROMIUM']
                    browser=pw.chromium.launch(**opts)
                    try:
                        # Only this disposable self-signed certificate is exempted.
                        context=browser.new_context(ignore_https_errors=True)
                        page=context.new_page()
                        response=page.goto(base)
                        self.assertIn('max-age=',response.headers['strict-transport-security'])
                        page.locator('#toggleAccountMode').click()
                        page.locator('#accountUsername').fill('productiontest')
                        page.locator('#accountPassword').fill('synthetic-only-test-passphrase')
                        page.locator('#accountSubmit').click()
                        expect(page.locator('.app-container')).to_be_visible()
                        cookie=next(c for c in context.cookies() if c['name']=='studyai_session')
                        self.assertTrue(cookie['secure'] and cookie['httpOnly'])
                        self.assertEqual(cookie['sameSite'],'Strict')
                        self.assertEqual(page.request.get(base+'/docs').status,404)
                        self.assertEqual(page.request.post(base+'/api/auth/logout',headers={'X-StudyAI-Request':'1','Origin':'https://other.example'}).status,403)
                        page.locator('#logoutBtn').click()
                        expect(page.locator('#accountScreen')).to_be_visible()
                        self.assertFalse(any(c['name']=='studyai_session' for c in context.cookies()))
                    finally:browser.close()
            finally:
                server.terminate()
                try:server.wait(timeout=10)
                except subprocess.TimeoutExpired:server.kill();server.wait()
