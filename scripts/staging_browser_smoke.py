# SPDX-License-Identifier: AGPL-3.0-only
"""Desktop and mobile-viewport smoke against a local protected server; no external resources."""
import re
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from staging import ACCOUNTS

def main():
    passwords={name:secrets.token_urlsafe(32) for name in ACCOUNTS}
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as s:
        s.bind(("127.0.0.1",0));port=s.getsockname()[1];s.close()
        url=f"http://127.0.0.1:{port}"
        env={**os.environ,"PORT":str(port),"STAGING_MODE":"local","STAGING_HOST":f"127.0.0.1:{port}",
             "STAGING_DATA_DIR":tmp,"STAGING_TEST_PASSWORDS":json.dumps(passwords)}
        proc=subprocess.Popen([sys.executable,"staging.py"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    with urlopen(url+"/health",timeout=1) as res:
                        assert res.status==200
                    break
                except OSError:time.sleep(.1)
            else:raise RuntimeError("Staging did not start")
            with sync_playwright() as pw:
                browser=pw.chromium.launch(executable_path=os.getenv("STAGING_CHROMIUM") or None,
                                           args=["--no-sandbox","--use-gl=angle","--use-angle=swiftshader","--enable-unsafe-swiftshader"])
                outside=[]
                def context(**opts):
                    ctx=browser.new_context(**opts)
                    def route(r):
                        if not r.request.url.startswith(url+"/"):
                            outside.append(r.request.url.split(":")[0]);r.abort()
                        else:r.continue_()
                    ctx.route("**/*",route)
                    return ctx
                desktop=context(viewport={"width":1280,"height":900})
                page=desktop.new_page()
                stray=re.compile(r"(?<![A-Za-z])(?:null|undefined|NaN)+(?![A-Za-z])")
                def clean(p,where):
                    # #200: a null passed to replaceChildren() shows up as the text "null" ("nullnull" on sign-in).
                    found=stray.findall(p.locator("body").inner_text())
                    assert not found,where+" shows stray text: "+", ".join(found)
                page.goto(url+"/app")
                page.locator("#username").wait_for(timeout=12000)
                clean(page,"desktop sign-in")
                page.locator("#username").fill("test-rider")
                page.locator("#password").fill(passwords["test-rider"])
                page.locator("form button[type=submit]").click()
                page.get_by_text("Where to?",exact=False).first.wait_for(timeout=12000)
                clean(page,"desktop rider home")
                # Select only catalog places. Stage does not use real addresses.
                page.locator("[data-where-open]").click()
                page.locator("#where-pickup").fill("IAH")
                page.get_by_role("option").filter(has_text="Terminal A").first.click()
                page.locator("#where-dropoff").fill("Katy")
                page.get_by_role("option").filter(has_text="Demo Plaza").first.click()
                page.get_by_role("button",name="Get offers",exact=True).first.wait_for(timeout=12000)
                clean(page,"desktop quote")
                print("PASS: desktop authenticated rider, fixture place search and quote",flush=True)
                # A distinct browser context represents the reviewer; no actor switching.
                admin=context(viewport={"width":1280,"height":900}).new_page()
                admin.goto(url+"/app");admin.locator("#username").fill("test-admin");admin.locator("#password").fill(passwords["test-admin"])
                admin.locator("form button[type=submit]").click()
                admin.get_by_role("link",name="Open the admin console").click()
                admin.get_by_text("Overview",exact=True).first.wait_for(timeout=12000)
                clean(admin,"admin console")
                # #140: service rules are readable on the protected site, with no draft or approve controls.
                admin.locator('[data-section="rules"]').click()
                admin.locator("[data-rules-readonly]").wait_for(timeout=12000)
                assert admin.locator("[data-rules-new], [data-rules-approve], [data-rules-submit]").count()==0
                clean(admin,"service rules")
                admin.locator('[data-section="overview"]').click()
                print("PASS: separate desktop reviewer admin console",flush=True)
                phone=context(viewport={"width":390,"height":844},is_mobile=True,has_touch=True).new_page()
                phone.goto(url+"/mobile")
                phone.get_by_text("Test username",exact=True).wait_for(timeout=15000)
                clean(phone,"phone sign-in")
                phone.get_by_role("textbox").first.fill("test-driver")
                phone.locator('input[type="password"]').fill(passwords["test-driver"])
                phone.get_by_role("button",name="Sign in",exact=True).click()
                phone.get_by_text("Submit test documents",exact=True).wait_for(timeout=15000)
                clean(phone,"phone driver onboarding")
                assert not outside, outside
                print("PASS: Expo mobile viewport signed-in driver onboarding; no external requests",flush=True)
                browser.close()
        finally:
            proc.terminate();proc.wait(timeout=15)

if __name__=="__main__":main()
