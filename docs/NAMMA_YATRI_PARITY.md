<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# Namma Yatri feature parity register

Every rider and driver feature in Namma Yatri's public code, and whether RideGuru has it.
This replaces checking options one by one: if a feature isn't marked **Have** here,
assume it isn't in RideGuru yet.

- **Upstream:** [nammayatri/nammayatri](https://github.com/nammayatri/nammayatri) at commit
  `87bcfd540733e0587b41e664a1447815f0e8d6c3` (2026-12-21). Paths below are relative to
  `Backend/app/`. Read from the rider-app and driver-app API specs (`*/Main/spec/API/*.yaml`),
  UI actions (`*/Main/src/Domain/Action/UI/*.hs`) and the fare calculator.
- **RideGuru:** `main` at `1d957fd`. Evidence names RideGuru's API operations
  (`docs/api/app-openapi.json`) or files. The open maps PR (#87) adds `/geo/*` place search
  and "Navigate with"; those rows say so.
- **No code copied.** Namma Yatri is AGPL-3.0, like RideGuru, but each feature is
  reimplemented for RideGuru's design. **Owner rule:** RideGuru's own requirements stay;
  parity only adds. Where Namma Yatri does something RideGuru deliberately does
  differently, the row says "keep RideGuru's" and nothing is replaced. Examples: drivers
  set their own fares, no commission, flight-aware airport rides, rides back from the airport.
- Namma Yatri's frontend lives in other repositories, so screens weren't reviewed. A
  backend feature with no screen was still counted.

Status: **Have** = working in RideGuru's community or pilot path with tests.
**Partial** = some of it; the gap is listed. **Missing** = not there (legacy prototype code
doesn't count). **N/A** = doesn't fit a Houston ride co-op; the reason is given.

Priority: **P0** before riders and drivers test the phone app, **P1** before a real
pilot, **P2** later. Lane: Claude, Codex (identity, payments, dispatch: issue #54) or
both (coordinate first).

## 1. Rider: booking

| Namma Yatri feature (source) | RideGuru | Evidence / gap | Pri | Lane |
|---|---|---|---|---|
| Search, estimates, quotes (`Search.hs`, `Estimate.hs`, `Quote.hs`) | Have | `POST /quotes`, `POST /itineraries` | — | — |
| Choose among driver offers or auto-assign (`Select.hs`, `DriverOffer.hs`) | Have | `GET /requests/{id}/offers`, accept; Book now | — | — |
| Search again or a better driver (`BetterDriverSearch.hs`) | Have | `POST /requests/{id}/search-again` | — | — |
| Cancel the search before a driver (`CancelSearch.hs`) | Have | `POST /requests/{id}/cancel` | — | — |
| Scheduled and advance rides (`Confirm.hs`) | Have | `pickup_at`, round trips in `/itineraries` | — | — |
| Add a tip at booking to attract drivers (`Select.hs` `customerExtraFee`) | Partial | Riders can't add to Book now prices. Keep RideGuru's offers model (drivers set fares); add an optional "add to find a driver faster" amount that goes 100% to the driver | P1 | Codex |
| Change car type after requesting (`ChangeServiceTier.hs`) | Missing | Rider must cancel and rebook | P1 | Claude |
| Edit drop-off before or during the ride, re-priced, driver approves (`EditLocation.hs`; driver `EditBooking.hs`) | Missing | RideGuru changes pickup **time** (`/pickup`), not places | P0 | Both |
| Add luggage after booking (`AddBaggage.hs`) | Missing | Bags fixed at booking | P1 | Claude |
| Multiple stops (`Confirm.hs` stops, `stopCharges`) | Have | `experience.stops`; per-stop price is in the rate card | — | — |
| Shared rides (`SharedCabInternal.hs`) | Have | `/share-ride`, `/shared-trips` | — | — |
| Hourly rentals (`RentalDetails.hs`, `RentalsIntercityCache.hs`) | Missing | Only point-to-point; legacy concierge is not active | P2 | Claude |
| Intercity and out-of-town rides (`InterCityDetails.hs`) | Missing | Service area is Greater Houston. Galveston, Austin and other cities need a rate card | P2 | Claude |
| Recurring commute schedules (`RecurringTrip.hs`, `NyRegularSubscription.hs`) | Partial | Repeat a past itinerary exists; no weekly schedule ("every weekday 7:30") | P1 | Claude |
| Favourite drivers (`FavouriteDriver.hs`, `Favourites.yaml`) | Have | `/my-drivers`, preferred driver with fallback | — | — |
| Block a driver, never matched again (`BlackListDriver.hs`) | Missing | Needs a rider block list that dispatch respects | P0 | Codex |
| Saved places: home, work (`SavedReqLocation.hs`) | Partial | Recent places from past rides; no named saved places | P0 | Claude |
| Note and photo for the driver at pickup (`PickupInstructions.hs`) | Missing | e.g. "gate code, blue door"; shown only to the assigned driver | P0 | Claude |
| Suggested pickup points and airport zones (`HotSpot.hs`, `SpecialZoneQuote.hs`, `PickupInstructions` closest) | Missing | REF-08: terminal curb zones not modelled | P1 | Claude |
| Accessibility needs saved on the profile (`Disability.hs`) | Partial | Wheelchair, child seats and stops per booking; not saved on the profile | P1 | Claude |
| Ride preferences and notification choices (`RiderPreferences.hs`) | Missing | Which messages a rider gets (SMS/push/email) | P1 | Claude |
| Address search and maps (`Maps.hs`, `Places.hs`, `NearestRoad.hs`) | Have (PR #87) | `/geo/api/`, `/geo/reverse` through our server | — | — |
| Service-area check (`Serviceability.hs`) | Have | `places_geo.area_of` refuses points outside the area | — | — |
| Pets (`petCharges`) | Missing | No pet option or fee; service animals need a policy (ADA) | P1 | Both |

## 2. Rider: during and after the ride

| Namma Yatri feature (source) | RideGuru | Evidence / gap | Pri | Lane |
|---|---|---|---|---|
| Live tracking and ETA (`Ride.hs`, `TrackRoute.hs`) | Have | `/location`, consent, snapshot | — | — |
| Start PIN (ride OTP) | Have | `/issue-pin`, `/start` | — | — |
| Masked calls (`Call.hs`, `CallEvent.hs`) | Partial | Sandbox masked number; no telephony provider | P1 | Codex |
| Chat with the driver | Have | `/requests/{id}/messages` | — | — |
| Translate chat messages (`GoogleTranslate.hs`) | Missing | English–Spanish chat translation would help Houston riders and drivers | P2 | Claude |
| Share the trip with family (`followRide.yaml` `/share/ride`) | Have | `/requests/{id}/share` trip link | — | — |
| Emergency contacts; they're told automatically on SOS (`PersonDefaultEmergencyNumber.hs`, `followRide`) | Missing | No saved emergency contacts | P0 | Claude |
| SOS: alert, live tracking for contacts, "mark ride safe", call police (`Sos.hs`, `sos.yaml`) | Partial | Call 911 button and a safety report exist; no SOS record, contact alerts or "I'm safe" | P0 | Claude |
| Night safety checks, alerts on unexpected stops or route changes (driver `DriverSafetySettings`, rider safety settings) | Missing | Needs live location (opt-in) plus a check-in prompt | P1 | Claude |
| Safety drill, a practice SOS (`createMockSos`) | Missing | Lets people try SOS without alerting anyone | P2 | Claude |
| Ride evidence upload: photo or audio after an incident (`RideEvidence.hs`) | Missing | The safety report is text only | P1 | Claude |
| Rate the driver, with feedback tags (`Rating.hs`, `RideFeedback.hs`, `FeedbackForm.hs`) | Have | `POST /requests/{id}/feedback` | — | — |
| Support case and lost items (`Support.hs`, `Issue.hs`) | Have | `/requests/{id}/support`, lost and found items | — | — |
| Tip during or after the ride (`RidePayment.hs`, `SharedLogic/RiderPayment/Purpose/Tip.hs`) | Have (in review) | Change or remove it during the ride; one tip within 24 hours after. All to the driver, no co-op fee; in-app tips add the card cost on top; direct-pay rides tip directly. Pilot: own balanced journal entry, receipt, wallet, payout. Built in #88's PR | — | Codex review |
| Fare breakdown and receipt (`FareBreakup.hs`, `PriceBreakup.hs`, `Invoice.hs`) | Have | Receipt and breakdown in the ride | — | — |
| Request a refund for a ride (`Payment.yaml` `refundRequest`) | Partial | The signed-in pilot backend has `POST /requests/{id}/refund-request` (finance desk refunds or rejects; payout waits meanwhile), but neither app has a button for it yet and it isn't in the app contract. Riders use a support case | P1 | Codex |
| Outstanding dues paid on the next ride (`getDueAmount`, `clearDues`, `customerCancellationDues`) | Missing | Unpaid cancellation fees aren't carried forward | P1 | Codex |
| Rider profile: name, email, language (`Profile.hs`) | Partial | Username and language only | P1 | Codex |
| **Delete my account (`DeletedPerson.hs`)** | **Missing** | Apple and Google require in-app account deletion for apps with sign-up | **P0** | Codex |
| Sign in with Google or Apple (`SocialLogin.hs`) | Missing | Phone code and password exist. If Google sign-in is added, Apple requires an equivalent privacy-focused login option too | P1 | Codex |
| Referral codes (`CustomerReferral.hs`) | Missing | Rider and driver invite codes; RideGuru has a driver *business* invite code only | P1 | Both |
| Offers and promo codes (`Offers.hs`, `Rewards.hs`) | Partial | Flash discounts on empty legs; no promo codes or rider rewards | P1 | Codex |
| Booking deposit for advance rides (`BookingDeposit.hs`) | Missing | REF-04 lists deposits; no deposit or forfeit rule | P1 | Codex |

## 3. Driver

| Namma Yatri feature (source) | RideGuru | Evidence / gap | Pri | Lane |
|---|---|---|---|---|
| Onboarding, documents, vehicle details (`DriverOnboardingV2.hs`, `DriverDocument`, `VehicleDetails`, `Permit`) | Have | `/onboarding`, `/verification`, scans, renewal | — | — |
| Go online or offline (`AvailableForRides`) | Have | `/availability` | — | — |
| Time online and acceptance stats (`OnlineTime.hs`, `Performance.hs`) | Missing | Drivers can't see hours online or their acceptance rate | P1 | Claude |
| Ride requests, offer a price, accept (`SearchRequestForDriver.hs`, `DriverAcceptOffer.hs`) | Have | `/invitations`, `/bid`, Book now accept | — | — |
| Choose which car types to accept, e.g. an XL also taking Sedan rides (`VehicleServiceTier.hs`) | Missing | Matching uses the vehicle class only | P1 | Codex |
| Go home and ride back (`DriverGoHomeRequest.hs`, `DriverHomeLocation.hs`) | Partial | **Keep RideGuru's** airport ride back, return watch and flash discounts. Add a general "heading home" destination filter at any time | P1 | Codex |
| Preferred work areas (`DriverAreaPreference.hs`) | Missing | Drivers can't limit invitations to chosen areas | P1 | Codex |
| Demand hotspots map (`DemandHotspots.hs`) | Missing | Busy areas for drivers; aggregate only, no rider locations | P2 | Claude |
| Airport queue: wait in the lot, take the next ride in order (`SpecialZoneQueue.hs`, `QueueRank`) | Missing | REF-08. Needs airport rules for Houston (IAH and HOU permit ground transport) | P1 | Both |
| Release a ride with a reason (`CancellationDetails.hs`, `CancellationReasonLookup.hs`) | Have | `/requests/{id}/release` with reasons | — | — |
| Cancellation penalty check: "will this cost me?" (`Penalty.hs`) | Missing | **Keep RideGuru's** no-penalty release, but show the rule before releasing | P1 | Codex |
| Rate the rider (`Rating.hs`) | Have | "Rate rider" on completed trips | — | — |
| Driver profile: photo, about me, languages, car photo (`DriverProfile.hs`, `DriverProfileQuestions.hs`) | Missing | Riders see a sample label, not a profile | P1 | Claude |
| Driver emergency contacts, SOS and night-safety settings (`PersonDefaultEmergencyContact.hs`, `Sos.hs`, `DriverSafetySettings.hs`) | Missing | Help and 911 only; same work as the rider rows in section 2 | P0 | Claude |
| Messages from the co-op to drivers (`DriverCommunication.hs`) | Missing | Announcements with read and unread state | P1 | Claude |
| Training modules and quizzes (`LmsModule.hs`) | Missing | Orientation (REF-18, DCC manual): airport rules, safety, accessibility | P1 | Claude |
| Earnings, wallet, payouts (`DriverWallet.hs`, `Payout.hs`) | Have | `/wallet`, `/collections`, ledger | — | — |
| Yearly earnings statement for taxes (`DriverFyEarnings.hs`, `FinanceInvoice.hs`) | Missing | US drivers need a yearly summary (1099-K/NEC handled by the payment provider) | P1 | Codex |
| Subscription plan instead of commission (`Plan.hs`, `SubscriptionTransaction.hs`) | Have | `/subscription`; per-trip fee capped daily | — | — |
| Referral payouts (`ReferralPayout.hs`, `DriverReferral.hs`) | Missing | See rider referrals | P1 | Both |
| Coins, incentives, leaderboard (`DriverCoin.hs`, `IncentiveJourney.hs`, `LeaderBoard.hs`) | Missing | Optional; a co-op may prefer transparent bonuses. Owner decision | P2 | Both |
| Fleet owners and operators managing several drivers (`FleetOwnerList.hs`, `Operator.hs`, `OperationHub.hs`) | Partial | **Keep RideGuru's** driver businesses with their own customers (`/business`); no fleet owner with several drivers | P2 | Codex |
| Meter rides, street hail (`MeterRide.hs`) | Missing | Houston hail rules for TNCs need checking; probably not allowed | P2 | Both |
| Pickup instructions shown to the driver | Missing | Comes with the rider "note for the driver" row | P0 | Claude |
| Approve a rider's drop-off change (`EditBooking.hs`) | Missing | Comes with "edit drop-off" | P0 | Both |
| FAQ (`Faq.hs`) | Missing | In-app help articles | P1 | Claude |
| Navigation hand-off | Have (PR #87) | "Navigate with" Google, Apple, Waze, Organic Maps, OsmAnd | — | — |

## 4. Fare components (`provider-platform/.../SharedLogic/FareCalculator.hs`)

**Keep RideGuru's** model: the driver chooses the fare, the co-op fee is shown separately,
and there's no surge. These add itemised extras only.

| Component | RideGuru | Gap | Pri | Lane |
|---|---|---|---|---|
| Base and distance fare, night charge | Have | Rate card with an overnight rate | — | — |
| Airport fee | Have | `external_fee_cents` in quotes | — | — |
| Stop charge | Have | Per-stop pricing | — | — |
| **Waiting charge** (after a free wait at pickup) | **Missing** | No wait clock or fee; airport wait is handled by flight tracking | **P0** | Codex |
| **Tolls** (with rider approval, `TollChargeApproval.hs`) | **Missing** | Only in the legacy `pricing.py`; Houston toll roads (Westpark Tollway, Hardy, Beltway 8) matter for Katy to IAH | **P0** | Codex |
| Parking charge | Missing | Airport parking paid by the driver | P1 | Codex |
| Pet charge | Missing | See pets | P1 | Codex |
| Luggage charge | Partial | Bags limit the vehicle choice; no fee. Keep it as is unless the owner wants a fee | P2 | Codex |
| Card charges on the fare | Have | In-app payment fee shown (5%) | — | — |
| Cancellation dues on the next fare | Missing | See "outstanding dues" | P1 | Codex |
| Congestion charge | N/A | Houston has no congestion charge | — | — |
| Indian GST lines (CGST, SGST, IGST) | N/A | Indian tax. US and Texas tax treatment of rides is a question for an accountant | — | — |

## 5. Not applicable to RideGuru (and why)

| Namma Yatri modules | Why not |
|---|---|
| `FRFS*`, `FrfsTicket`, `MultiModal*`, `NearbyBuses`, `FavouriteBus`, `TrackRoute` (bus), `WMB`, `PublicTransport`, `TransitOperator`, `CRIS`, `Pass*` | Metro, bus and railway tickets in Indian cities. Transit stays REF-22 (P2, read-only) |
| `BBPS` | Indian utility bill payments |
| `AadhaarVerification` | Indian national ID. RideGuru uses US driver checks (`/verification`) |
| `Aarokya`, `Insurance*` | Indian health and per-ride insurance partners. US rideshare insurance is REF-18 |
| `ParkingBooking`, `AttractionRecommend`, `TicketService`, `TicketDashboard` | Parking and tourist-attraction ticket sales |
| `IGM`, ONDC/Beckn (`CallBPPInternal`) | Indian open network protocol. RideGuru is one service; interop stays REF-22 |
| `verifyVpa`, `payoutVpa`, UPI flows | Indian UPI payments. US cards and bank payouts are the Codex payment lane |
| `TicketKapture`, `Zendesk*`, `Xyne*`, `MetaWhatsappWebhook`, `Whatsapp` | Vendor-specific support and chat tools. RideGuru has its own support cases |
| `Reels`, `KioskLocation`, `StclMembership`, `Cac`, `AssetManifest` | Driver video feed, kiosks, a partner membership, and app-config plumbing |

## 6. What to build, in order

P0, before riders and drivers test the phone app:

1. Tips during and after the ride (Codex lane: payments): #88, built, in review.
2. Delete my account (Codex lane: identity). App Store and Play Store requirement: #89.
3. Emergency contacts and SOS: alerts to contacts, "I'm safe", for riders and drivers: #90.
4. Note for the driver at pickup (text, optional photo): #91.
5. Saved places: home, work, others: #92.
6. Edit drop-off with a new price, approved by the driver: #93.
7. Block a driver (Codex lane: dispatch): #94.
8. Waiting charge and tolls as itemised extras (Codex lane: pricing): #95.

Then the P1 rows, then P2. Each item is its own issue, branch and PR, with tests. Lane
rules from #54 apply: Codex-lane items are coordinated in #54 before anyone starts them.

Keep this file current. When a PR adds a feature, change its row to **Have**, with the
evidence, in the same PR.
