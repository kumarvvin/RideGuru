# SPDX-License-Identifier: AGPL-3.0-only
"""Optional Chromium UI smoke against loopback synthetic pilot. Requires Playwright."""
import os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright, expect
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backend.community_store import SQLiteMarket
SECRET="synthetic-browser-review-123"

def main():
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/"ui.sqlite3";SQLiteMarket(db,mode="pilot").bootstrap_reviewer("review-test",SECRET)
        with socket.socket() as sock:sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        env={**os.environ,"AERO_PILOT_PORT":str(port),"AERO_PILOT_DB":str(db),"AERO_COMMUNITY_TICK_SECONDS":"0","AERO_PILOT_OSRM_PORT":"","AERO_PILOT_DEVICE_GPS":"0"}
        server=subprocess.Popen([sys.executable,"pilot_local.py"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL)
        base=f"http://127.0.0.1:{port}"
        def settle(page):
            # Loopback HTTP only; wait for completed UI refresh (no arbitrary long sleeps).
            page.wait_for_load_state("networkidle")
            if page.locator("#pilotIdentity").is_visible():
                expect(page.get_by_role("heading",name="Your private reports" if "reviewer" not in page.locator("#accountLabel").inner_text() else "Safety case desk",exact=True)).to_be_visible()
        def click(page,name):
            page.get_by_role("button",name=name,exact=True).click();settle(page)
        def sign_in(page,name,role=None):
            page.goto(base);page.locator("#testName").fill(name);page.locator("#testSecret").fill(SECRET)
            if role:
                page.locator("#signupRole").select_option(role);page.locator("#registerAccount").click()
                expect(page.locator("#status")).to_contain_text("Test account created")
                page.locator("#testSecret").fill(SECRET)
            click(page,"Sign in");page.locator("#pilotIdentity").wait_for(state="visible")
        def fits_mobile(page):
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),"Horizontal overflow"
        try:
            for _ in range(80):
                try:urlopen(base+"/health",timeout=1).close();break
                except OSError:time.sleep(.1)
            else:raise RuntimeError("Pilot unavailable")
            with sync_playwright() as pw:
                executable=os.getenv("RIDEGURU_CHROMIUM_EXECUTABLE")
                opts={"executable_path":executable} if executable else {}
                browser=pw.chromium.launch(headless=True,**opts)
                rider=browser.new_page(viewport={"width":390,"height":844},timezone_id="America/Chicago")
                driver=browser.new_page(viewport={"width":1280,"height":800},timezone_id="America/Chicago")
                reviewer=browser.new_page(viewport={"width":1280,"height":800},timezone_id="America/Chicago")
                errors=[]
                for p in (rider,driver,reviewer):
                    p.on("pageerror",lambda e:errors.append(str(e)))
                    p.on("dialog",lambda d:d.accept())
                sign_in(rider,"rider-test","passenger")
                fits_mobile(rider)
                assert not rider.locator("#optionalPreferences").evaluate("(e)=>e.open")
                assert "Houston pickup:" in rider.locator("#houstonPickup").inner_text()
                rider.locator("#seats").fill("4");rider.locator("#bags").fill("4")
                assert not rider.locator("#requestForm").evaluate("(e)=>e.checkValidity()")
                rider.locator("#seats").fill("2");rider.locator("#bags").fill("2")
                sign_in(driver,"driver-test","driver");click(driver,"Submit synthetic application")
                sign_in(reviewer,"review-test");click(reviewer,"APPROVE")
                click(driver,"Refresh");click(driver,"Set available until")
                click(driver,"Submit renewal for review")
                click(reviewer,"Refresh");click(reviewer,"Approve evidence renewal")
                click(driver,"Refresh")
                expect(driver.get_by_text("Latest evidence renewal: CLEANLINESS · APPROVED",exact=True)).to_be_visible()
                rider.locator("#pickup").fill(rider.evaluate("()=>localDate(new Date(Date.now()+20*60000))"))
                click(rider,"Request independent offers");click(driver,"Refresh")
                driver.locator("[id^=fare-]").first.fill("75")
                click(driver,"Submit private offer");click(rider,"Refresh");fits_mobile(rider)
                click(rider,"Authorize test payment and book");fits_mobile(rider)
                rider.get_by_label("Safety report category").select_option("IDENTITY_MISMATCH")
                click(rider,"Create private safety report");click(reviewer,"Refresh")
                reviewer.get_by_role("heading",name="Safety case desk",exact=True).wait_for()
                click(reviewer,"Acknowledge report");click(reviewer,"Place temporary safety restriction")
                click(driver,"Refresh")
                expect(driver.get_by_text("Availability consent is on, but eligibility review blocks new rides.",exact=True)).to_be_visible()
                click(driver,"Request independent review")
                click(reviewer,"Refresh");click(reviewer,"Lift reviewed restriction")
                click(reviewer,"Resolve simulated case")
                click(rider,"Refresh")
                assert rider.get_by_text("Safety review required. No new ride start until reviewed.",exact=True).count()==0
                assert not errors,errors
                browser.close()
            print("PASS: real Chromium mobile/desktop UI registration, booking, capacity, offer, checkout, renewal, safety restriction/appeal/resolution and horizontal overflow checks")
        finally:
            server.terminate();server.wait(timeout=5)
if __name__=="__main__":main()
