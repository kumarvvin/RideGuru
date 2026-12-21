# Service packages — v0.5

| Package | Eligible vehicle | Fixed fee | Reserved minutes | Extra platform allowance |
|---|---|---:|---:|---:|
| Standard | All existing classes | $0 | 0 | $0 |
| Business | Comfort, SUV, Premium | $20 | 15 | $2 |
| Executive | Premium | $50 | 30 | $5 |

Fees apply in addition to the selected vehicle rate, not as a percent of reimbursement. The extra reserve adds to modeled work time and the assignment duration; the existing 20-minute schedule buffer remains independent. All fees are transportation revenue subject to normal commission. No cashback or employee gift-card surcharge. The driver and platform floors still apply. Business trip purpose is independent of service tier. No employer-policy, reward, support or fulfillment workflow is live yet. Existing cancellation fees still use total transportation charge and the current cancellation policy; future flexible rescheduling requires policy versioning and acceptance tests. Never market planned benefits as active.

API: GET /service-packages; POST /pricing/quote with existing required fields and optional service_package. POST /bookings with quote_id persists the server snapshot. Direct booking is still allowed only as a sandbox path. GET /bookings shows the tier. Conditional savings previews currently Standard-only; pair acceptance does not reprice. Strict eligibility remains optional in sandbox. Actual vehicle capacity and service readiness must be verified before commercial dispatch. Old bookings without service_package are Standard. Tests: python -m unittest discover -s tests -v.

Which cars qualify for each tier, and how a car is classified and kept current: [Driver cars](VEHICLES.md).
