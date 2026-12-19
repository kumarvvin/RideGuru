# RideGuru technical history (v0.5 to v0.16)

This was the README until December 2026. It is kept here unchanged for the release notes,
verification commands and test-mode details it links to. For what RideGuru is and how it
will be run, start with the [README](../README.md).

> Original title: RideGuru v0.16 (development; production readiness plan)

**Local-only synthetic demonstration; not safe for public operation or real rides.**
RideGuru is a general-purpose community mobility platform. Both local servers support airport transfers and city rides between nine Houston-area zones.
This release builds from the legacy AWS v0.5 prototype and uses the community charter and requirements v5.0.
The existing commission-based app and AWS template are retained for historical regression only.
The legacy template is not suitable for launching the community service. Production security,
infrastructure and operating approvals remain unverified.

## Try a city ride

Run `python community_local.py` and open http://127.0.0.1:8081/. Choose **City ride** and two distinct areas. Select **Round trip** for two separately priced requests. Use **Drive** to submit a private fare and **Trips** to compare and accept offers. The map and search use synthetic pickup and drop-off points. Both legs are now created in one transaction. Check Trips after an uncertain response before changing details.

Read [Location selection, transaction rules and database upgrades](ITINERARIES.md) before opening an older local database.

City requests use `direction="CITY"`, `airport=null`, `zone` for pickup and `destination_zone` for drop-off. Each city estimate uses synthetic center coordinates, a 1.25 distance multiplier, 35 mph and five minutes of access time. These figures do not use traffic or live addresses. Stops add the same modeled allowances as airport rides. City trips exclude airport fees, airport permits, flight plans and airport return matching. Driver and vehicle checks still apply.

Run `python scripts/pilot_first_ride_smoke.py --city` to exercise the authenticated city flow with temporary synthetic accounts and simulated payments. Omit the flag for the airport flow.

## Production engineering priority

[P1a PostgreSQL reservation foundation](POSTGRES_RESERVATION_FOUNDATION.md): isolated database implementation and integration tests; the existing pilot is unchanged.

[Production engineering plan](PRODUCTION_ENGINEERING_PLAN.md): database, security, payments, operational readiness and measured restricted-pilot gates before nonessential expansion. No paid infrastructure or actual payments are authorized.

## Readiness review

See [v0.12 readiness review and v0.12.1 hardening](REVIEW_V0.12_READINESS.md). Local-only pilot; launch and scalable storage remain gated.

## Driver-controlled return matching and productization

See [v0.16 release notes](COMMUNITY_RELEASE_V0.16.md) and the [production decision gates](PRODUCTIZATION_GATE.md). Scoped opt-in watch, actual synthetic request matches, independently chosen return fares, consented checkout, measured completed-pair attribution with modeled economics. No live demand, paid data, forced discount or automatic assignment.

## Flight-aware continuity and private reminders

See [v0.15 release notes](COMMUNITY_RELEASE_V0.15.md): opt-in synthetic flight observations, later inbound pickup recommendations, outbound check-in warnings, passenger decisions, flight-disruption no-show protection, and durable in-app booking/recovery reminders. No real airline feed or external push delivery.

## Private feedback and trip support

See [v0.14 release notes](COMMUNITY_RELEASE_V0.14.md): private two-sided completed-trip feedback; booking, payment and service cases; versioned reviewer decisions and reopen; consent-limited item coordination with no personal contact exchange.

## Safety continuity and reviewed renewals

See [v0.13 safety continuity](COMMUNITY_RELEASE_V0.13.md): independently reviewed synthetic eligibility renewal, case-specific restrictions and appeal, bounded pickup correction, and safe pre-start replacement preserving the booking and authorization.

## Authenticated first-ride pilot (zero cloud cost)

See [First ride test guide](FIRST_RIDE_READY.md). Run `python pilot_local.py --init-reviewer test-reviewer` once, then `python pilot_local.py` and open http://127.0.0.1:8082/. Separate synthetic accounts, driver review, consented location test, simulated checkout, receipt and payout. No real identities or funds.

## Rider and driver experience

See [v0.12 release notes](COMMUNITY_RELEASE_V0.12.md): saved/preferred drivers with opt-in and explicit fallback, fresh repeat trips, five reviewed synthetic vehicle classes, equipment requirements and bounded stops with schedule allowances.

## Route-aware return advisory

See [v0.11 route and optimization notes](COMMUNITY_RELEASE_V0.11.md).
Use the driver's existing return planner; optional local OSRM table improves
partial-route evidence, with explicit modeled fallback, and no automatic
assignment. Optional H3 and OR-Tools support are isolated from the default
standard-library run.

## Existing demo (zero cloud cost)

Python 3.12, standard library only. Use the [local launch and test guide](LOCAL_TEST_GUIDE.md) for clone instructions, recovery, return matching, availability, restart and reset. From the checkout:

```powershell
python community_local.py
```

Open http://127.0.0.1:8081/ in your browser. This server binds only to loopback. The demo header
selects **fabricated test identities**, not authenticated customers. Never expose it via tunneling
or a proxy. Synthetic state persists by default in .rideguru/community.sqlite3; use only test identities. No real passenger information, charges, insurance,
identity verification, flight data, permits or commercial bookings are involved.

1. Passenger A: request a Katy → IAH ride with a pickup tomorrow.
2. Driver A: view an anonymized corridor invitation and enter an independently chosen fare, e.g. $75.
3. Driver B can see their own invitation and offer their own price. Neither driver sees competitor bids.
4. Passenger A: compare qualified offers plus itemized fee estimates and select one. The assignment locks driver pay; the other offer closes.
5. In a new request, try a $1 bid. It stays out of the passenger's list until the synthetic reviewer gives a reasoned decision. A low price alone is not proof of wrongdoing. The sandbox threshold is illustrative, not an approved fare floor.
6. Unverified Driver sees no invitations.

The fixed $3.50 operating contribution, airport fees and 2.9% + 30¢ processing gross-up are
illustrations. Actual fees/taxes, lawful pricing and processing provider terms require verification.
No commission is withheld, and no funds move.

## Repeatable verification

```powershell
python -m unittest discover -s tests -p "test_community*.py" -v
python scripts/community_smoke.py
python scripts/community_journey_smoke.py
python scripts/pilot_first_ride_smoke.py
python scripts/pilot_return_route_smoke.py
python scripts/return_assignment_benchmark.py
python -m compileall -q backend community_local.py pilot_local.py
```

For historical v0.5 regression tests only, install optional dev requirements (boto3/cfn-lint)
and run `python -m unittest discover -s tests -v`. CI can install these in its environment.
Do not treat the old app's synthetic rates/behavior as the new product policy.

## Roadmap

See [v0.11 release status](COMMUNITY_RELEASE_V0.11.md), [v0.10 release status](COMMUNITY_RELEASE_V0.10.md), [v0.9 release status](COMMUNITY_RELEASE_V0.9.md), [functional completeness and backlog](FUNCTIONAL_COMPLETENESS.md), [development backlog](DEVELOPMENT_PLAN.md),
[governance proposal](../GOVERNANCE.md) and [public requirements](REQUIREMENTS.md).
No AWS setup or paid API is necessary for local tests.

## Open source and participation

The public project and application are named RideGuru.
The current source is licensed under the [GNU Affero General Public License,
version 3 only](../LICENSE) (SPDX: AGPL-3.0-only). Everyone may use, study, modify,
redistribute and operate the software, including commercially, subject to its
terms. Section 13 requires an operator of a modified network-interactive version
to offer its corresponding source to users interacting with that version.
Deployments must implement a prominent source-code offer pointing to the exact
deployed version where required. Third-party dependencies retain their own
licenses. The software license is not a transportation permit or a grant of
trademark rights. See [license history](../LICENSE-HISTORY.md) for earlier MIT
releases; earlier grants are not revoked.

See [CONTRIBUTING.md](../CONTRIBUTING.md) for proposals and changes and
[SECURITY.md](../SECURITY.md) for responsible disclosure. Governance is an interim proposal,
not an incorporated entity or a funded commitment. No real rides are authorized by this demo.

## AI-enabled development governance

See the [review governance design](AI_DEVELOPMENT_GOVERNANCE.md). The repository has a no-cost, deterministic risk/evidence planner and an advisory PR workflow. AI model integration is future work; no AI agent can approve a merge or deploy.

The [governed contribution workflow](CONTRIBUTION_WORKFLOW.md) describes automatic proposal intake, exact-revision scope review, PR linkage and the optional local AI review adapter.

## Reference platforms

The proposed [mobility reference review and parity plan](MOBILITY_REFERENCE_REVIEW.md) documents Namma Yatri source inspection, Colorado Drivers Cooperative operations, Vision 2030 and the corresponding RideGuru capability/testing backlog. It does not claim feature parity or production readiness.
