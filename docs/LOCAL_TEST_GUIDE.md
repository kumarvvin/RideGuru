# Run RideGuru / AeroRide v0.9 (local test only)

This draft includes the preceding v0.6, v0.7 recovery and v0.7.1 return-advisory
work. It is not the default branch and is not a public ride service.
**No AWS, paid maps, payment keys, external data or real riders/drivers.**

## Windows PowerShell

Install Git and Python 3.12 first if needed. Start in a folder that does not contain
a previous RideGuru clone; no Python packages are needed for this local slice.

```powershell
git clone --branch feature/09-pickup-safety --single-branch https://github.com/kumarvvin/RideGuru.git RideGuru-v09
cd RideGuru-v09
python --version
python community_local.py
```

If `python` isn't recognized but the Windows Python launcher is installed, use
`py -3.12` instead of `python`. Open **http://127.0.0.1:8081/** in your browser.
Keep the terminal running. If port 8081 is busy:
`$env:AERO_COMMUNITY_PORT="8082"` then start again and visit port 8082.
macOS/Linux: same commands, substituting `python3` where required and
`export AERO_COMMUNITY_PORT=8082` to change ports. Never tunnel or expose this server.

## Test a two-way journey and recovery

The test identity selector impersonates a fabricated local passenger, driver or
reviewer. It is **not** actual authentication. Use the same browser, switch roles,
and click Refresh after changes.

1. Passenger A: request a Katy to IAH trip **two hours from now** (2 seats, 2 bags).
2. Driver A: submit your own $75 fare on that invitation within ten minutes.
3. Passenger A: accept Driver A's offer. The driver fare is locked; demo fees itemized.
4. Passenger B: request IAH to Katy about five hours from now. Driver A: inspect
   the return planner anchored to the first assignment; choose arrival deadline
   with sufficient slack and hypothetical own fare. Any recommendation is advisory.
   Submit an independent offer on the second trip, then Passenger B accepts it.
5. Reviewer: submit a mock inbound readiness update on the second trip, e.g.
   45 minutes later. Driver A: refresh, inspect schedule feasibility and confirm
   a revised pickup if appropriate. Release the unstarted second trip with a reason.
6. Driver B: accept the replacement at the unchanged fare, if eligible and timely.
   Passenger B still has a booking. To test unavailable backup, go offline as
   Driver B before release. Recovery instead shows support required. No real
   support team is contacted in the sandbox.
7. Driver A: Go offline; existing confirmed trips remain, and new invitations close.
   Set availability until a future time covering expected ride completion to opt back in.
8. Reviewer: inspect dispatch operations and press Run dispatch cycle. It expires
   obsolete invitations, retries eligible open rides after a ten-minute cooldown
   at most three rounds per search generation, and delivers mock events locally.
   If all rounds fail, a passenger sees support required. No actual SMS or push.
9. Passenger: cancel an unstarted booking. Within one hour of pickup the demo
   flags policy review (no charge); an unconfirmed request has no fee.
10. Stop the server using Ctrl+C; restart `python community_local.py`. Confirm
    the bookings, accepted fare, availability and review history remain.

To test a $1 fare, create a fresh ride, submit it as a driver, and observe that
the rider sees no offer until the reviewer records an explicit decision. Low
price alone does not establish dangerous intent. To test rejected eligibility,
select the unverified driver, which has no invitations. No real verification occurs.

## Test pickup verification and safety

Start with a fresh test booking with pickup a few minutes in the future. Assign
a driver. As Passenger, share your manual readiness status. As the assigned Driver,
choose En route then Arrived (within 30 minutes of pickup). As Passenger, Refresh,
check the fabricated driver and plate, then Generate pickup PIN. Record the
one-time code; switch to the Driver and refresh. Try a wrong PIN first, then
enter the correct code **after the scheduled pickup time**; the ride starts only
after verification. Complete the ride and inspect the driver's completed history.
The unassigned driver cannot see it.

Test a separate booking: create a private identity-mismatch safety report before
pickup. The booking is held for review; the other actor cannot see report details.
As Safety reviewer, acknowledge then resolve the synthetic case; generate a
new PIN after the cooldown. No reviewer can bypass PIN verification.
A real emergency requires calling emergency services directly: this demo is
not monitored and does not contact any responders.

## Automated tests

Open another terminal in the checkout, or stop the local server. The tests and
smoke test use isolated temporary data, not your demo DB.

```powershell
python -m unittest discover -s tests -p "test_community*.py" -v
python scripts/community_smoke.py
python scripts/community_journey_smoke.py
```

Expected at this revision: 66 community tests pass; both HTTP smoke scripts print PASS
including server restart, privacy, assignment recovery, return advisory and outbox.
For the full historical suite, optional dev dependencies include boto3; install
only if wanted (`python -m pip install -r requirements-dev.txt`).
No AWS credentials are needed for these mocked tests.

## Local data and reset

Default database: `.rideguru/community.sqlite3` inside the checkout. To reset
the sandbox, **stop the server first** and remove only that synthetic directory
(or use a new database path). Example:
`Remove-Item -Recurse -Force .rideguru`. This permanently removes test history.
The demo DB is not a real-data store. No credentials or personal data should be
entered. Do not commit or publish the database. `AERO_COMMUNITY_DB=:memory:`
selects the old ephemeral mode; `AERO_COMMUNITY_TICK_SECONDS=0` disables the
30-second local maintenance worker for deterministic manual testing.

**Known boundaries:** two approved synthetic sedan drivers; modeled corridors,
no real traffic/flight/GPS integration, no real end-user authentication, no
payments, no mobile stores, no live permits/coverage, no real incident response.
The app is not production-ready. See [v0.9 release](COMMUNITY_RELEASE_V0.9.md).
