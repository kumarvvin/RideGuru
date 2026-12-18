# Public product requirements

RideGuru is a general-purpose community mobility platform. The first implementation serves Houston airport transfers (IAH and HOU); other ride types require their own eligibility, dispatch, pricing and operating gates.
The return-trip optimizer optimizes complementary trips, reducing empty vehicle miles while preserving confirmed ride reliability.

| Area | Target capabilities |
|---|---|
| Passenger | Advance/on-demand booking, independently priced offers from eligible drivers, private or opt-in shared trips, preferred driver requests, vehicle/bag/seat needs, accessibility, transparent quote, receipt, ride history, disputes and cancellation |
| Driver | Verified identity, driving record, insurance, vehicle inspection/cleanliness, independent fare, choice to decline, availability, auditable earnings, safe fatigue constraints, release before pickup |
| Reliability | Flight status/terminal updates, consented immigration/bag/walking readiness, buffer-aware pairing, delayed-flight conflict detection, reserve coverage, automatic re-offer and escalation; no forced or mid-trip driver exchanges |
| Efficiency | Two-way pairing, partial corridor opportunities, flexible opt-in discounts, wait-versus-return suggestions with uncertainty, protected confirmed customer commitments |
| Safety | Fail-closed eligibility, verified vehicle and driver, constrained invitation visibility, no lowest-price-only auto-assignment, reasoned anomaly review, pickup PIN, live status, SOS/support, incident reporting, independent appeals, privacy and access controls |
| Economics | Driver sets lawful fares; zero percentage commission by default, transparent actual operating cost recovery; no secret corporate rebates; receipts, ledger, reconciliation, refunds, disputes, taxes and compliant rewards |
| Convenience | Grocery/food/gift pickup, planned stops, travel essentials, partner integrations under lawful agreements; do not jeopardize confirmed flight-related pickup |
| Community | Open code, contributor proposals and review, transparent funded tasks, governance/finance/safety separation, conflict controls and accountable operational roles |
| Architecture | Local tests first; later AWS managed/cloud-native components, scoped identity, encrypted durable state, idempotency, audit trails, event delivery, monitoring, backups and budget controls |
| Intelligence | Deterministic safety gates plus itinerary and route optimization, uncertainty-aware recommendations, consented aggregate demand data, no sale or exposure of personal trip information |

All requirements are targets unless marked implemented in the [release status](COMMUNITY_RELEASE_V0.6.md).
No real operations before licensing, insurance, legal, staffing, security, incident response, configuration,
and community approval gates; the source license is separate from those operational responsibilities.

## External reference and parity

Apply the [mobility reference review and parity plan](MOBILITY_REFERENCE_REVIEW.md), including its capability IDs and negative scenarios. Namma Yatri is the primary source-level implementation reference; Colorado DCC is an operational reference and Vision 2030 informs long-term mobility impact. No parity is claimed until the implementation and tests are recorded. Launch scope remains airport-first.
