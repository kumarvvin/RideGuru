# RideGuru — AeroRide v0.6

**Local-only synthetic demonstration; not safe for public operation or real rides.**
AeroRide is the rider-facing community project; AeroLoop is the route-optimization engine.
This release builds from AeroLoop AWS v0.5 and uses the community charter and requirements v5.0.
The existing commission-based app and AWS template are retained for historical regression only.
The legacy template is not suitable for launching the community service. Production security,
infrastructure and operating approvals remain unverified.

## Start with zero cloud cost

Python 3.12, standard library only for the new slice. Windows PowerShell or macOS/Linux:

```powershell
python community_local.py
```

Open http://127.0.0.1:8081/ in your browser. This server binds only to loopback. The demo header
selects **fabricated test identities**, not authenticated customers. Never expose it via tunneling
or a proxy. State resets when the server process stops. No real passenger information, charges, insurance,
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
python -m unittest discover -s tests -p test_community_market.py -v
python scripts/community_smoke.py
python -m compileall -q backend community_local.py
```

For historical v0.5 regression tests only, install optional dev requirements (boto3/cfn-lint)
and run `python -m unittest discover -s tests -v`. CI can install these in its environment.
Do not treat the old app's synthetic rates/behavior as the new product policy.

## Roadmap

See [release status](docs/COMMUNITY_RELEASE_V0.6.md), [development backlog](docs/DEVELOPMENT_PLAN.md),
[governance proposal](GOVERNANCE.md) and [public requirements](docs/REQUIREMENTS.md).
No AWS setup or paid API is necessary for local tests.

## Open source and participation

The public project repository is RideGuru; AeroRide is the airport-first application.
The current source is licensed under the [GNU Affero General Public License,
version 3 only](LICENSE) (SPDX: AGPL-3.0-only). Everyone may use, study, modify,
redistribute and operate the software, including commercially, subject to its
terms. Section 13 requires an operator of a modified network-interactive version
to offer its corresponding source to users interacting with that version.
Deployments must implement a prominent source-code offer pointing to the exact
deployed version where required. Third-party dependencies retain their own
licenses. The software license is not a transportation permit or a grant of
trademark rights. See [license history](LICENSE-HISTORY.md) for earlier MIT
releases; earlier grants are not revoked.

See [CONTRIBUTING.md](CONTRIBUTING.md) for proposals and changes and
[SECURITY.md](SECURITY.md) for responsible disclosure. Governance is an interim proposal,
not an incorporated entity or a funded commitment. No real rides are authorized by this demo.

## AI-enabled development governance

See the [review governance design](docs/AI_DEVELOPMENT_GOVERNANCE.md). The repository has a no-cost, deterministic risk/evidence planner and an advisory PR workflow. AI model integration is future work; no AI agent can approve a merge or deploy.

The [governed contribution workflow](docs/CONTRIBUTION_WORKFLOW.md) describes automatic proposal intake, exact-revision scope review, PR linkage and the optional local AI review adapter.

## Reference platforms

The proposed [mobility reference review and parity plan](docs/MOBILITY_REFERENCE_REVIEW.md) documents Namma Yatri source inspection, Colorado Drivers Cooperative operations, Vision 2030 and the corresponding RideGuru capability/testing backlog. It does not claim feature parity or production readiness.
