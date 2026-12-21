# Driver cars: registration, classes and upkeep

Status: quick demo and signed-in test mode. Every car, VIN, plate and photo here is synthetic.
Code: `backend/vehicles.py` (rules and the garage), `web/app.html` (driver **Car** tab, rider
**Report the car**), `web/admin.html` (team **Cars** page), `mobile/src/screens/Cars.tsx` (phone).
Tests: `tests/test_vehicles.py`.

## 1. What a driver does

1. **Add a car** (up to 5), starting with the **VIN**. The app looks the VIN up and fills in the
   make, model, year, trim, body, doors, passenger seats and fuel. Those come from the VIN, are
   shown as read-only, and are enforced by the server: a driver can't type over them. Everything
   else is chosen from a list: seats when the VIN doesn't say (for example, 5 or 7 for a Model Y),
   county, colors outside and inside, seat material and title. Only the plate is typed. A live
   preview shows which classes and service tiers the car fits, what keeps it out, and what other
   classes would need.
2. **Documents.** The driver adds the registration date, the insurance date, the emissions test
   date (only in counties that test) and six photos: front, back, both sides, front seats and back
   seats, plus the registration and insurance cards. Test mode uses photo fixtures.
3. **Review.** A person on the co-op's Membership team checks the photos and documents and
   **measures the trunk** with 1 to all passenger seats taken. They then approve one or more of
   the classes the car fits, ask for changes, or mark it not eligible.
4. **Drive.** A driver's first approved car becomes the car they drive. With more than one, they
   choose **Drive this car**. Only one car is active. Switching is refused while a ride is booked.
   Ride invitations follow the active car's classes and measured luggage.
5. **Keep it current.** The driver sends renewed documents, the yearly review and clean-car photos
   from the same screen. They are reminded 30, 14, 7 and 1 days before anything ends.

## 2. VIN lookup

| Situation | What the driver sees | What the reviewer sees |
|---|---|---|
| The VIN is found | Make, model, year, trim, body, doors, seats and fuel filled in and locked | "VIN checked" |
| The VIN is not found | "This VIN wasn't found…"; the car can't be added | — |
| The lookup is down or slow (5 s) | Every detail chosen from lists; adding still works | "The VIN lookup didn't answer: check against the registration card" |
| SAMPLE VIN (`1RGTEST…`, test mode) | Every detail chosen, to try any kind of car | "Sample VIN" |

- **Live lookup:** NHTSA vPIC `DecodeVinValues`, free and keyless. Local servers turn it on with
  `RIDEGURU_VIN_LOOKUP=nhtsa`, the default when started from `community_local.py` or
  `pilot_local.py`.
- **Offline:** unit tests and offline runs use a small table shaped like NHTSA's answer
  (`backend/vin_decode.py`). It covers the Toyota Sienna (`5TDYRKEC…`) and Tesla Model Y
  (`7SAYGDED…`) patterns.
- **Caching:** answers are kept in memory, up to 500 VINs.
- **Seats:** NHTSA's `Seats` count includes the driver, so passenger seats are one less.
- **Body and fuel mapping:** body comes from `BodyClass`. Fuel comes from `FuelTypePrimary` and
  `ElectrificationLevel` (HEV → hybrid, PHEV → plug-in hybrid, BEV → electric).
- **Test VINs:** the repository keeps only made-up VINs that share a maker's first 8 characters
  with an invented serial. Real VINs from owners are used for live checks only, never committed.

## 3. Car details kept

| Field | Checked |
|---|---|
| VIN | 17 characters, no I, O or Q, a correct check digit (position 9), and a year code (position 10) that matches the model year. One VIN can be in RideGuru only once. Looked up as in section 2. |
| Plate | 2 to 8 letters and digits. Plate state must be TX. |
| County | Decides whether an emissions test is required. |
| Make, model, model year | Model year from 1980 to next year. Age limits are in section 3. |
| Body | Sedan, hatchback, wagon, SUV, minivan, pickup, van. Coupes and convertibles are refused. |
| Doors, passenger seats | At least 4 doors. 4 to 7 passenger seats. |
| Colors and interior | Used for Premium and shown to riders so they can match the car. |
| Fuel | Gas, hybrid, plug-in hybrid, EV. EV range checks before dispatch are still to be built. |
| Title | Only a clean title is accepted. Salvage, rebuilt and flood titles are refused. |
| Commercial signs, wheelchair ramp | Commercial signs or wraps are refused. A ramp is recorded for accessible matching. |
| Measured luggage | Bags that fit with 1, 2, … all seats taken, never more as seats fill. Set only by a reviewer. |

## 4. How a car is classified

The server classifies every car and never lets a reviewer approve a class the car doesn't fit.
The reviewer's trunk measurement replaces the estimate, so a roomy sedan can earn Comfort and a
small one can lose it.

| Class | Model year (2026) | Passenger seats | Bags (measured) | Other |
|---|---|---|---|---|
| Standard (SEDAN) | 2014 or newer (12 years) | 4+ | 3+ | — |
| Comfort | 2018 or newer (8 years) | 4+ | 4+ | Not a pickup. Roomy back seat, checked in review. |
| XL | 2014 or newer | 6+ | 4+ | — |
| SUV | 2016 or newer (10 years) | 6+ | 6+ | An SUV, minivan or van. |
| Premium | 2020 or newer (6 years) | 4+ | 3+ | A luxury make, black outside, black leather or vegan leather inside, sedan or SUV body. |

Service tiers, from `backend/service_packages.py`:

| Tier | Classes | Extra fee | Extra time reserved |
|---|---|---|---|
| Standard | All classes | $0 | 0 min |
| **Business** | Comfort, SUV, Premium | $20 | 15 min |
| **Executive** | Premium only | $50 | 30 min |

So "standard or luxury, 3 classifications for business rides" maps to: Standard (any approved
car), Business (Comfort, SUV or Premium) and Executive (Premium, the luxury class).

**Not eligible for rides**: older than 12 years, fewer than 4 doors, fewer than 4 or more than 7
passenger seats, a title that isn't clean, commercial markings, a coupe or convertible, or no
class it fits. The car is recorded as *Not eligible* with the reasons, never reaches review, and
can't be driven.

Luxury makes accepted for Premium (a reviewer still checks model and trim): Acura, Audi, BMW,
Cadillac, Genesis, Infiniti, Jaguar, Land Rover, Lexus, Lincoln, Mercedes-Benz, Porsche, Tesla,
Volvo.

## 5. Keeping a car on the road

| What | How often | What happens when it ends |
|---|---|---|
| Texas registration | Every year | The car is paused until new documents are checked. |
| Emissions test | Every year, in Harris, Fort Bend, Montgomery, Brazoria and Galveston counties | Paused. The registration date counts as the earlier of the two. |
| Insurance | Each policy period | Paused. |
| RideGuru yearly car review | Every 12 months, with photos | Paused. It replaces the Texas safety inspection, which ended for non-commercial cars on 1 January 2025. |
| Cleanliness self-check | Each day the driver drives (24 hours) | No invitations until it's done (existing rule). |
| Rider car reports | Up to 48 hours after a ride | Damage or a different car: paused at once for review. Two clean-car reports (not clean, odor, smoke) in 30 days: paused until clean-car photos are checked. |
| Team hold | Any time | A reviewer can pause a car for cleanliness, damage, the wrong car, documents or another reason. |

A paused car keeps its history. When the driver sends the fix and a reviewer accepts it, the car
is back on the road. Eligibility (`backend/eligibility.py`) is unchanged and still fails closed.
The active car is copied into the driver's profile (`vehicle`), so an expired date, a hold, or no
active car blocks invitations.

## 6. Research behind the rules

- **Uber, Houston** ([vehicle requirements](https://www.uber.com/us/en/drive/houston/vehicle-requirements/)):
  - UberX takes cars up to 15 years old. RideGuru keeps its stricter 12-year Standard limit from
    [Pricing and eligibility](PRICING_AND_ELIGIBILITY.md); the owner can relax it.
  - Uber Black: 6 years old or newer, black outside, black leather or vegan leather inside, and
    a 4.85 rating.
  - Black SUV: 6 or more passengers.
  - Comfort: a newer, roomier car, a 4.85 rating and 100 trips.
  - Driver rating and trip counts are not car rules and stay with dispatch.
- **Texas safety inspection ended for non-commercial vehicles on 1 January 2025** (HB 3297).
  - Owners pay a $7.50 inspection program replacement fee at registration.
  - The annual emissions test continues in 17 counties, including Harris, Brazoria, Fort Bend,
    Galveston and Montgomery.
  - Commercial vehicles still need a safety inspection.
  - Sources: [Texas DPS: program changes now in effect](https://www.dps.texas.gov/news/vehicle-safety-inspection-program-changes-now-effect),
    [Texas DPS: inspection program overview](https://www.dps.texas.gov/section/vehicle-inspection/vehicle-inspection-program-overview),
    [Texas Tribune, 1 June 2023](https://www.texastribune.org/2023/06/01/texas-car-safety-inspection-changes/).
- **VIN decoding and recalls**: NHTSA's [vPIC API](https://vpic.nhtsa.dot.gov/api/) decodes a VIN
  for free with no key, and is used for the lookup in section 2. Recalls are looked up by make,
  model and year; that check is not built yet.

## 7. Still to build before real cars

- Check open NHTSA recalls, and refuse a car with an open safety recall until it is fixed.
- Verify registration with TxDMV and insurance with an insurer or verification vendor; both need
  vendor contracts and keys, which assistants do not create.
- Real in-app photo capture with time and place stamps, kept outside the booking database.
- EV range and charging checks before dispatch; child seats and oversized items.
- Decide: the age limit for Standard (12 or Uber's 15), the luxury make list, and whether Premium
  must be black.

## 8. Ownership

This touches driver verification and dispatch eligibility, which are in Codex's lane (#54). The
owner asked Claude to build it and flag it. Eligibility code is unchanged: the garage only feeds
the existing `vehicle` profile, so every existing check still applies.
