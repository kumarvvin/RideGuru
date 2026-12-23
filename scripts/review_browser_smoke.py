# SPDX-License-Identifier: AGPL-3.0-only
"""Optional Chromium UI smoke against loopback synthetic pilot. Requires Playwright."""
import math,os,socket,subprocess,sys,tempfile,time,re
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
            # The rider console opens on the Book tab; the private reports live on Trips.
            if page.locator("#pilotIdentity").is_visible() and page.locator("#tripPanel").is_visible():
                expect(page.get_by_role("heading",name="Your private reports" if "reviewer" not in page.locator("#accountLabel").inner_text() else "Safety case desk",exact=True)).to_be_visible()
        def click(page,name):
            # Every authenticated action refreshes the safety desk last; wait
            # for that GET from this action rather than a prior idle state.
            with page.expect_response(lambda r:r.url==base+"/safety-cases" and r.request.method=="GET") as waited:
                page.get_by_role("button",name=name,exact=True).click()
            assert waited.value.status==200
            settle(page)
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
                errors=[];pins=[]
                def dialog(d):
                    match=re.match(r"Synthetic pickup PIN: ([0-9]{6})",d.message)
                    if match:pins.append(match.group(1))
                    d.accept()
                for p in (rider,driver,reviewer):
                    p.on("pageerror",lambda e:errors.append(str(e)))
                    p.on("dialog",dialog)
                def help_panel(p):
                    p.get_by_text("Feedback and trip help",exact=True).click()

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
                # The actual pickup gate is enforced. Choose a minute boundary
                # 90–150 seconds away, allowing UI actions to complete first.
                pickup=math.ceil((time.time()+90)/60)*60
                rider.locator("#pickup").fill(rider.evaluate("(ms)=>localDate(new Date(ms))",pickup*1000))
                click(rider,"Request independent offers →");click(driver,"Refresh")
                driver.locator("[id^=fare-]").first.fill("75")
                click(driver,"Submit private offer");click(rider,"Refresh");fits_mobile(rider)
                click(rider,"Authorize test payment and book");fits_mobile(rider)
                click(driver,"Refresh")
                click(driver,"Watch this route at my chosen fare")
                expect(driver.get_by_role("heading",name="Your return watch",exact=True)).to_be_visible()
                expect(driver.get_by_text("WATCHING · modeled routes · no automatic bidding",exact=True)).to_be_visible()
                click(driver,"Stop return watch")
                expect(driver.get_by_text("STOPPED · modeled routes · no automatic bidding",exact=True)).to_be_visible()
                click(reviewer,"Refresh")
                expect(reviewer.get_by_role("heading",name="Return-ride pilot impact",exact=True)).to_be_visible()
                rider.get_by_text("Optional test flight tracking",exact=True).click()
                click(rider,"Link test flight")
                click(reviewer,"Refresh")
                reviewer.get_by_text("Submit synthetic flight observation",exact=True).click()
                reviewer.get_by_label("Test flight status").select_option("CANCELLED")
                click(reviewer,"Record test flight observation")
                click(rider,"Refresh");click(driver,"Refresh")
                expect(driver.get_by_text("Passenger confirmation required before verification or no-show. Booking and fare remain intact.",exact=True)).to_be_visible()
                expect(driver.get_by_role("button",name="Report no-show after contact attempt",exact=True)).to_have_count(0)
                alert=rider.get_by_text("Flight disruption: passenger review required",exact=True)
                with rider.expect_response(lambda r:r.url==base+"/safety-cases" and r.request.method=="GET"):
                    alert.locator("..").get_by_role("button",name="Mark read").click()
                settle(rider)
                expect(rider.get_by_text("Flight disruption: passenger review required · read",exact=True)).to_be_visible()
                click(rider,"Keep my pickup time")
                expect(rider.get_by_text("Flight disruption: passenger review required · read",exact=True)).to_have_count(0)
                fits_mobile(rider)
                help_panel(rider);rider.get_by_label("Trip help category").select_option("PAYMENT")
                click(rider,"Open support case");click(driver,"Refresh")
                expect(driver.get_by_text("No support cases.",exact=True)).to_be_visible()
                click(reviewer,"Refresh");click(reviewer,"Acknowledge support case")
                reviewer.get_by_label("Support resolution reason").select_option("INFORMATION_PROVIDED")
                click(reviewer,"Resolve support case");click(rider,"Refresh");click(rider,"Reopen support case")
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
                click(driver,"Refresh");click(driver,"Report en route");click(driver,"Report arrival")
                click(rider,"Refresh");click(rider,"Generate pickup PIN")
                assert len(pins)==1
                # Wait only for the actual scheduled pickup, not an arbitrary UI sleep.
                time.sleep(max(0,pickup-time.time()+.2))
                click(driver,"Refresh");driver.get_by_label("Passenger pickup PIN").fill(pins.pop())
                click(driver,"Verify PIN and start ride");click(driver,"Complete synthetic ride")
                click(rider,"Refresh");fits_mobile(rider);help_panel(rider)
                expect(rider.get_by_label("Your ride rating (5 is best)")).to_have_value("")
                rider.get_by_label("Your ride rating (5 is best)").select_option("5")
                click(rider,"Submit private rating")
                help_panel(rider);expect(rider.get_by_text("Your private rating: 5/5. Submitted.",exact=True)).to_be_visible()
                rider.get_by_label("Trip help category").select_option("LOST_ITEM")
                rider.get_by_label("Lost or found item type").select_option("BAG")
                rider.get_by_label("Share item category with the other participant").check()
                click(rider,"Open support case");click(driver,"Refresh");fits_mobile(rider)
                expect(driver.get_by_text("Item category: Bag",exact=True)).to_be_visible()
                expect(driver.get_by_label("Item response")).to_have_value("")
                driver.get_by_label("Item response").select_option("POSSIBLE_MATCH")
                click(driver,"Send item response");click(rider,"Refresh")
                expect(rider.get_by_text("Other participant response: Possible match",exact=True)).to_be_visible()
                click(rider,"Stop sharing item");click(driver,"Refresh")
                expect(driver.get_by_text("No support cases.",exact=True)).to_be_visible()
                help_panel(driver);expect(driver.get_by_role("button",name="Submit private rating",exact=True)).to_be_visible()
                driver.get_by_label("Your ride rating (5 is best)").select_option("4")
                click(driver,"Submit private rating")
                click(rider,"Refresh");fits_mobile(rider)
                assert not errors,errors
                browser.close()
            print("PASS: real Chromium mobile/desktop UI registration, booking, capacity, offer, checkout, renewal, safety review, verified start/completion, ratings, private support, lost-item opt-in/revocation and horizontal overflow checks")
        finally:
            server.terminate();server.wait(timeout=5)
if __name__=="__main__":
    main()
    # #86: real vendored MapLibre through the phone web relay, not an optional skip in browser CI.
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_mobile_local_map.py", "-v"],
                   cwd=ROOT, env={**os.environ,"RIDEGURU_REQUIRE_MAP_BROWSER":"1"}, check=True)
