# RideGuru

**A ride app owned by its drivers, built in the open and run by its community: no commission, no CEO, no investors.**

> **Status:** working software in test mode, with synthetic people and simulated payments.
> It is not a company yet and does not carry real passengers. See [What's needed before real rides](#whats-needed-before-real-rides).

**For AI assistants and new contributors:** start with [docs/PROJECT_CONTEXT.md](docs/PROJECT_CONTEXT.md) (product intent, decisions, standing rules, how to run and test, what is open), then [AGENTS.md](AGENTS.md) and [docs/CO_DEVELOPMENT.md](docs/CO_DEVELOPMENT.md). The full original requirements are in [docs/requirements](docs/requirements/AEROLOOP_MASTER_REQUIREMENTS_V4.md).

---

## The idea in one minute

Today's ride apps keep a large share of every fare, change prices and pay with no explanation,
and drivers have no say in how the company is run. RideGuru turns that around:

| | Today's ride apps | RideGuru |
|---|---|---|
| **Who owns it** | Investors | The drivers, as a cooperative: one driver, one vote |
| **Who runs it** | A CEO and paid managers | An elected, unpaid board of drivers; AI agents do the routine work; humans sign |
| **Driver pay** | A commission comes off every fare | **Drivers keep the whole fare.** No commission |
| **How it's paid for** | Commission and surge pricing | A small, equal **driver subscription** that covers the real costs, nothing more |
| **Prices** | Set by an algorithm | A **public rate card**. Riders can book at that price or ask drivers for offers; drivers can raise a fare only within a published cap |
| **Where the money goes** | Private | **Every dollar in and out is on a public page** |
| **Who builds it** | Employees | **Anyone.** The code is open source and work is paid per task through public bounties |
| **If money runs out** | Investors decide | The public page shows how many months are left; members vote on what to do, and an unfunded co-op winds down in an orderly way instead of stranding riders |

**In short:** drivers drive and own it, the public builds it, everyone can see the books, and
the app keeps running only as long as its members keep it funded. Responsibility sits with the
community instead of a CEO.

## How the money works

```mermaid
flowchart LR
    R[Rider pays the fare] --> D[Driver keeps 100% of the fare]
    R --> P[Pass-through costs at cost:<br/>card processing, insurance,<br/>airport fee]
    D -. monthly subscription .-> C[Co-op budget]
    C --> I[Insurance, permit,<br/>legal, hosting]
    C --> B[Bounties: paid tasks<br/>for developers and others]
    C --> S[Reserve: at least<br/>3 months of costs]
    C --> W[(Public cost page:<br/>every payment,<br/>months of runway)]
```

- **Dues formula:** *monthly dues per driver = (approved monthly budget + reserve top-up) ÷ active drivers*.
  For example, a $20,000 budget shared by 400 drivers is $50 a month each, about $1.67 a day.
  Real figures come from insurance and provider quotes. Members vote when dues change by more than 10%.
- **Runway rules** are published in advance:
  - **6+ months left:** normal operation.
  - **3–6 months:** the apps warn, and members vote on dues or the budget.
  - **Under 3 months:** only safety, compliance and insurance spending.
  - **Under 1 month:** orderly wind-down. Booked rides are completed, refunds paid and taxes filed.
- **Pass-through costs** (card processing, insurance per trip, airport fees) are shown on every
  receipt at cost, with no markup.

## Who decides what

```mermaid
flowchart TD
    M[Driver-members<br/>one member, one vote] -->|elect, can recall| BD[Board of 5+ drivers<br/>unpaid, fixed terms]
    M -->|vote on budget, dues,<br/>features to fund| BD
    BD -->|fills the roles the law requires| O[President, secretary,<br/>treasurer: sign filings<br/>and payments]
    A[AI agents: bookkeeping, drafting filings,<br/>support triage, code review, bounty checks] -->|prepare work for| O
    A -->|publish logs| W[(Public ledger and<br/>decision record)]
    F[Freelancers and contributors] -->|claim and deliver bounties| A
    BD -->|sets bounty prices| F
```

- **Drivers own it.** Each driver who pays the subscription becomes a member with one vote.
- **There are no executives.** Texas cooperative law requires a board of at least five directors, plus officers; they are
  elected driver-members, unpaid, on fixed terms, and members can recall them.
- **AI does the routine work, and humans stay accountable.** Agents keep the books, draft tax and
  permit filings, sort support cases and check code. They never hold bank credentials or sign
  anything. A named human signs anything that moves money, binds the co-op legally or affects a
  driver's ability to work.
- **One budget authority with open books.** Other driver co-ops ran into trouble when two
  boards fought over money or the books were closed (see [Lessons from others](#lessons-from-others)).

The current written proposal is in [GOVERNANCE.md](GOVERNANCE.md). It is an interim proposal, not an adopted charter.

## How anyone can build it: paid bounties

Work isn't done by employees. It's posted as priced tasks anyone can pick up:

1. A task is posted as a GitHub issue with its **price**, its **acceptance test** and the requirement it closes.
2. One person claims it. The claim lapses after 7 days without progress.
3. They deliver a pull request (or a document, for non-code work such as legal or design).
4. An AI agent runs the acceptance test, and a second contributor reviews it.
5. On acceptance, the treasurer releases payment within 7 days, and the payment shows on the public cost page.

Bounties aren't only for code. Examples include Spanish translation, an accessibility audit, a
security review, interviews with 20 Houston drivers, and Texas cooperative bylaws from a licensed
attorney. Until dues start, bounties need seed money from founding members or grants, shown
publicly like any other income.

## What the app does today (test mode)

Both a web app and a phone app (iPhone and Android, from one codebase) are working against local test servers.

**Riders**
- Airport rides (IAH, Hobby) and city rides across nine Houston-area areas, one-way or round trip
- Prices up front from the public rate card; drivers send offers within a published cap, and the rider picks
- Shared rides: choose "up to 1 stop" or "up to 2 stops" and save 20–30%; both riders agree first
- Flash discounts: drivers heading home empty from the airport offer a lower price
- Live trip status and map, a trip link for family, in-app messages and masked test calls
- Reschedule, cancel, receipts with every cost line, ratings, help, flight-aware pickups
- English and Spanish

**Drivers**
- Choose when to drive. Ride invitations show the distance, estimated net after car costs and
  the suggested fare; the driver keeps the whole fare
- A ride back from the airport, shared trips as one job, flash discounts on the empty trip home
- Earnings and costs per mile, a subscription instead of commission (first month free)

**Everyone**
- A public **cost page** and a versioned public **rate card**
- Open source code and a public, machine-readable contract for every API call

A step-by-step guide to every screen is in [docs/APP_GUIDE.md](docs/APP_GUIDE.md).

## Try it in five minutes

You need Python 3.12 (3.11 works) and nothing else. No cloud account, paid service or real data is involved.

```bash
git clone https://github.com/kumarvvin/RideGuru.git
cd RideGuru
python community_local.py
```

Open <http://127.0.0.1:8081/app>. Use the name at the top to switch between **Rider A**,
**Rider B**, **Driver A** and **Driver B**: book as a rider, then switch to a driver to make an offer.

- **Windows:** if it stops with `No time zone found`, run `python -m pip install tzdata` first.
- **On your phone:** see `scripts/mobile_web.py` (same Wi-Fi; add `--https` so the phone can share its location).
- **Signed-in mode** with separate accounts, review and simulated payments: [docs/FIRST_RIDE_READY.md](docs/FIRST_RIDE_READY.md).

## What's needed before real rides

Being honest about the gap is part of the model. Before RideGuru carries a single real passenger:

| Need | Why | Status |
|---|---|---|
| A legal entity: a **Texas cooperative association** | Texas issues ride-company permits only to a legal entity, and banks and insurers need named signers | Planned (attorney bounty) |
| A **TDLR ride-company permit** | Required by Texas law; $10,500 to apply and $7,500 to renew ([TDLR](https://www.tdlr.texas.gov/media/pdf/TNC%20at%20a%20Glance.pdf)) | Not started |
| **Insurance** for every trip | Required; usually the largest cost | Quotes needed |
| **Real payments** with per-rider holds | Pay drivers and pass through costs safely | In development |
| **Production database and hosting** | Today's test database is built for one computer | Designed, not built |
| **Independent security review** and a **privacy policy** for addresses and locations | Real riders' homes and trips are sensitive | Bounty listed |
| **Driver screening** through a licensed provider | Safety rules can't be waived by votes | Simulated today |

## Lessons from others

| Platform | Model | Lesson for RideGuru |
|---|---|---|
| [Drivers Cooperative Colorado](https://www.shareable.net/driving-change-the-story-of-the-drivers-cooperative-colorado/) | Driver-owned co-op; drivers keep 80% | Insurance and fundraising took years; start compliance early |
| [The Drivers Cooperative](https://en.wikipedia.org/wiki/The_Drivers_Cooperative) (New York) | Worker co-op with two boards | [Boards clashed over spending](https://documentedny.com/2024/10/07/forman-nyc-driver-cooperative-taxi-ride-share/): one budget authority, open books |
| [Eva](https://p2pfoundation.net/EVA_Mobility_Coop) (Montreal) | Drivers and riders are members | Riders can be members too; one app can serve many local co-ops |
| [CoopCycle](https://coopcycle.org/en/) (Europe) | Federation of delivery co-ops | Shared open source software and hosting across co-ops |
| [Namma Yatri](https://restofworld.org/2025/uber-ola-copy-india-zero-commission-ride-hailing-app/) (India) | Zero commission, driver subscription, open source | Subscription funding works at scale; RideGuru adds driver ownership |
| [Arcade City](https://decrypt.co/4664/rideshare-rebels-arcade-city-austin-police-sting?amp=1) (Austin) | Informal driver network | Without a permit, drivers were ticketed: compliance is not optional |

## How to help

- **Drivers:** tell us what you earn, what you spend and what a fair subscription would be. Open an issue or join the interviews.
- **Developers and designers:** pick an issue or a bounty. Read [CONTRIBUTING.md](CONTRIBUTING.md) and
  [docs/CO_DEVELOPMENT.md](docs/CO_DEVELOPMENT.md).
- **Lawyers, accountants and insurance brokers:** the legal entity, permit, insurance and tax setup are the biggest open tasks.
- **Riders:** try the test app and report anything confusing.

**How AI helps build it.** Two AI coding agents (Anthropic's Claude and OpenAI's Codex) work
on separate parts of the code, on separate branches, through pull requests. AI never approves
or merges its own work and never deploys: a human reviews and merges every change. See
[docs/AI_DEVELOPMENT_GOVERNANCE.md](docs/AI_DEVELOPMENT_GOVERNANCE.md).

## More reading

- [App guide](docs/APP_GUIDE.md): every screen, step by step
- [Requirements](docs/REQUIREMENTS.md) and [development plan](docs/DEVELOPMENT_PLAN.md)
- [Governance proposal](GOVERNANCE.md)
- [Production engineering plan](docs/PRODUCTION_ENGINEERING_PLAN.md): database, security, payments
- [API contract](docs/api/README.md)
- [Technical history, v0.5 to v0.16](docs/RELEASE_HISTORY.md): release notes and verification commands

## License

RideGuru is licensed under the [GNU Affero General Public License v3.0 only](LICENSE) (AGPL-3.0-only).
Anyone may use, study, change and run it, including commercially. Anyone who runs a modified
version as a service must share their source code with its users. Earlier releases were MIT
licensed; see [LICENSE-HISTORY.md](LICENSE-HISTORY.md). The license is not a transportation permit or a trademark grant.

This README describes a plan, not legal or tax advice. Governance is an interim proposal, not an
incorporated entity or a promise of pay. No real rides are authorized.
