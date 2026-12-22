# SPDX-License-Identifier: AGPL-3.0-only
"""Driver verification (quick demo): license, citizenship or work authorization, expiry.

Nothing here reads a real document. In the quick demo the app sends a SAMPLE scan with a
test scenario, and a simulated verification vendor answers the way a real one would:
card checks (barcode against front), state records, live selfie against the license
photo, and the background check. Clean results are approved automatically; anything
else waits for the Membership team in the admin console. A rejection based on the
background check needs a notice first and a 5-business-day wait (FCRA-style).

Work authorization follows the design doc: U.S. citizens show a U.S. passport or
passport card (a driver's license doesn't prove citizenship); permanent residents show
a green card, never rechecked when the card expires; work-permit holders show an EAD,
rechecked before its end date, with a renewal receipt reviewed by a person.
"""
from copy import deepcopy
from datetime import date, timedelta

from .app import Problem, dt
from .community_market import fields, get_enum, new_id, request_id, synthetic_profile

STATUSES = ("US_CITIZEN", "PERMANENT_RESIDENT", "WORK_PERMIT")
DOCUMENTS = {
    "DRIVERS_LICENSE": None,
    "US_PASSPORT": "US_CITIZEN", "US_PASSPORT_CARD": "US_CITIZEN",
    "GREEN_CARD": "PERMANENT_RESIDENT",
    "EAD": "WORK_PERMIT", "EAD_RENEWAL_RECEIPT": "WORK_PERMIT",
}
EXPIRING = {"DRIVERS_LICENSE", "EAD"}
SCENARIOS = ("CLEAN", "BARCODE_MISMATCH", "RECORDS_NO_MATCH", "FACE_NO_MATCH", "BACKGROUND_RECORD", "UNREADABLE")
REASONS = {
    "BARCODE_MISMATCH": "The barcode on the back doesn't match the front of the card.",
    "RECORDS_NO_MATCH": "The state's records don't match the license details.",
    "FACE_NO_MATCH": "The selfie doesn't match the license photo.",
    "BACKGROUND_RECORD": "The background check found a record to review.",
    "WORK_DOCUMENT_REVIEW": "A person checks work-authorization documents.",
    "RECEIPT_REVIEW": "A person checks the permit renewal receipt.",
    "EXPIRED_LICENSE": "The driver's license has expired.",
    "EXPIRED_WORK_PERMIT": "The work permit has expired.",
    "INDEPENDENT_REVIEW": "A reviewer checks every driver before their first ride.",
}
REMINDER_DAYS = (60, 30, 7)
NOTICE_BUSINESS_DAYS = 5
MAX_RECEIPT_DAYS = 540
DISPUTE_MAX = 500


def business_days_between(a, b):
    """Weekdays after a, up to and including b."""
    days, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            days += 1
    return days


class DriverVerification:
    VERIFICATION = True
    # Signed-in pilot (#127): a person approves every driver (no automatic approval), drivers
    # onboarded before checks existed are not waved through, and approval never invents a profile.
    AUTO_APPROVE = True
    LEGACY_PASS = True
    PROFILE_FROM_VERIFICATION = True
    MEMBERSHIP_FIXTURES = ("driver-a", "driver-b")

    # ---------- state ----------
    def _verification(self, driver):
        v = self._verifications.get(driver)
        if v is None and driver in self.MEMBERSHIP_FIXTURES:
            # Demo drivers start verified with SAMPLE documents (a citizen and a permanent resident).
            today = self.clock().date()
            v = {"status": "ACTIVE", "work_status": "US_CITIZEN" if driver == "driver-a" else "PERMANENT_RESIDENT",
                 "documents": {}, "reasons": [], "reminders": [], "notice": None, "dispute": None, "version": 1,
                 "decided_by": "AUTOMATIC", "decided_at": self.clock().isoformat(), "fixture": True}
            v["documents"]["DRIVERS_LICENSE"] = self._doc("DRIVERS_LICENSE", "CLEAN", (today + timedelta(days=730)).isoformat())
            work = "US_PASSPORT" if driver == "driver-a" else "GREEN_CARD"
            v["documents"][work] = self._doc(work, "CLEAN", None)
            self._verifications[driver] = v
        if v is None:
            v = {"status": "NOT_STARTED", "work_status": None, "documents": {}, "reasons": [], "reminders": [],
                 "notice": None, "dispute": None, "version": 0, "decided_by": None, "decided_at": None}
        return v

    def _verified(self, driver):
        if not getattr(self, "VERIFICATION", True):
            return True
        v = self._verifications.get(driver)
        if v is None:
            # Drivers approved before verification existed (demo fixtures) keep driving
            # until they have a record; new drivers have no profile and must verify.
            return self.LEGACY_PASS and driver in self._profiles
        return v["status"] == "ACTIVE"

    def _doc(self, kind, scenario, expires_on):
        checks = {"card": scenario not in ("BARCODE_MISMATCH", "UNREADABLE"),
                  "records": scenario != "RECORDS_NO_MATCH" if kind == "DRIVERS_LICENSE" else None,
                  "face": scenario != "FACE_NO_MATCH" if kind == "DRIVERS_LICENSE" else None,
                  "background": scenario != "BACKGROUND_RECORD" if kind == "DRIVERS_LICENSE" else None}
        return {"id": new_id(), "kind": kind, "scenario": scenario, "checks": checks, "expires_on": expires_on,
                "number_last4": "S" + new_id()[:3].upper(), "source": "SAMPLE", "scanned_at": self.clock().isoformat()}

    def _need_verification_mode(self):
        if not getattr(self, "VERIFICATION", True):
            raise Problem(409, "In signed-in mode, drivers are approved through onboarding for now")

    # ---------- driver ----------
    def verification(self, driver):
        self._need_verification_mode()
        self._check_expiry(driver)
        v = deepcopy(self._verification(driver))
        v["needs"] = self._needs(v)
        v["reason_text"] = [REASONS[r] for r in v["reasons"] if r in REASONS]
        if v["notice"]:
            v["notice"]["final_decision_after"] = self._final_after(v["notice"]["sent_at"]).isoformat()
        return v

    def _needs(self, v):
        """What the driver still has to do."""
        needs = []
        docs = v["documents"]
        if "DRIVERS_LICENSE" not in docs:
            needs.append("DRIVERS_LICENSE")
        if not v["work_status"]:
            needs.append("WORK_STATUS")
        elif not any(DOCUMENTS[k] == v["work_status"] for k in docs):
            needs.append({"US_CITIZEN": "US_PASSPORT", "PERMANENT_RESIDENT": "GREEN_CARD", "WORK_PERMIT": "EAD"}[v["work_status"]])
        return needs

    def set_work_status(self, driver, body):
        self._need_verification_mode()
        fields(body, ("request_id", "work_status"))
        key = (driver, "work-status", request_id(body["request_id"]))
        if key in self._action_keys:
            return deepcopy(self._action_keys[key][1])
        status = get_enum(body["work_status"], STATUSES, "work_status")
        v = self._verification(driver)
        v = self._verifications[driver] = deepcopy(v)
        if v["status"] == "ACTIVE" and v["work_status"] != status:
            v["status"] = "CHECKING"
        # Documents for another status no longer count.
        v["documents"] = {k: d for k, d in v["documents"].items() if DOCUMENTS[k] in (None, status)}
        v.update(work_status=status, version=v["version"] + 1)
        self._decide(driver)
        result = self.verification(driver)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def scan(self, driver, body):
        """A SAMPLE scan from the app's own camera (simulated in the quick demo)."""
        self._need_verification_mode()
        fields(body, ("request_id", "document", "scenario", "expires_on"))
        key = (driver, "scan", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with a different scan")
            return deepcopy(prior[1])
        self._admit_action(driver, "scan")
        kind = get_enum(body["document"], tuple(DOCUMENTS), "document")
        scenario = get_enum(body["scenario"], SCENARIOS, "scenario")
        v = self._verifications[driver] = deepcopy(self._verification(driver))
        needed = DOCUMENTS[kind]
        if needed and v["work_status"] != needed:
            raise Problem(409, "Choose your citizenship or work status first; this document is for another status")
        expires = body["expires_on"]
        if kind in EXPIRING or kind == "EAD_RENEWAL_RECEIPT":
            try:
                end = date.fromisoformat(expires)
            except (TypeError, ValueError):
                raise Problem(400, "expires_on must be a date (YYYY-MM-DD) from the document")
            if end <= self.clock().date():
                raise Problem(409, "This document has expired. Scan a current one.")
            if kind == "EAD_RENEWAL_RECEIPT":
                ead = v["documents"].get("EAD")
                if not ead:
                    raise Problem(409, "Scan the work permit first, then its renewal receipt")
                if end > date.fromisoformat(ead["expires_on"]) + timedelta(days=MAX_RECEIPT_DAYS):
                    raise Problem(400, f"A renewal receipt extends a permit by at most {MAX_RECEIPT_DAYS} days")
        elif expires is not None:
            raise Problem(400, "This document has no end date to send")
        if scenario == "UNREADABLE":
            raise Problem(422, "We couldn't read the card. Hold it flat, out of glare, and scan again.")
        v["documents"][kind] = self._doc(kind, scenario, expires)
        v["version"] += 1
        if v["status"] in ("ACTIVE", "PAUSED", "NOT_APPROVED", "NOT_STARTED"):
            v["status"] = "CHECKING"
        self._event("DOCUMENT_SCANNED", driver, driver)
        self._decide(driver)
        result = self.verification(driver)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def dispute(self, driver, body):
        self._need_verification_mode()
        fields(body, ("request_id", "message"))
        request_id(body["request_id"])
        v = self._verification(driver)
        if not v["notice"]:
            raise Problem(409, "There is no notice to respond to")
        msg = body["message"]
        if not isinstance(msg, str) or not 5 <= len(msg.strip()) <= DISPUTE_MAX:
            raise Problem(400, f"Write 5 to {DISPUTE_MAX} characters")
        v["dispute"] = {"message": msg.strip(), "at": self.clock().isoformat()}
        v["version"] += 1
        self._event("VERIFICATION_DISPUTED", driver, driver)
        return self.verification(driver)

    # ---------- automatic decision ----------
    def _decide(self, driver):
        v = self._verifications[driver]
        if self._needs(v):
            v["status"], v["reasons"] = "CHECKING", []
            return
        reasons = []
        lic = v["documents"]["DRIVERS_LICENSE"]
        for check, reason in (("card", "BARCODE_MISMATCH"), ("records", "RECORDS_NO_MATCH"), ("face", "FACE_NO_MATCH"), ("background", "BACKGROUND_RECORD")):
            if lic["checks"][check] is False:
                reasons.append(reason)
        work_docs = [d for k, d in v["documents"].items() if DOCUMENTS[k] == v["work_status"]]
        if any(d["checks"]["card"] is False for d in work_docs):
            reasons.append("BARCODE_MISMATCH" if "BARCODE_MISMATCH" not in reasons else None)
        if v["work_status"] == "WORK_PERMIT":
            reasons.append("WORK_DOCUMENT_REVIEW")
        if "EAD_RENEWAL_RECEIPT" in v["documents"]:
            reasons.append("RECEIPT_REVIEW")
        reasons = [r for r in dict.fromkeys(reasons) if r]
        if not self.AUTO_APPROVE:
            reasons.append("INDEPENDENT_REVIEW")
        if reasons:
            v.update(status="NEEDS_REVIEW", reasons=reasons)
            self._event("VERIFICATION_REVIEW_NEEDED", driver, "AUTOMATIC")
            return
        self._approve(driver, "AUTOMATIC")

    def _approve(self, driver, by):
        v = self._verifications[driver]
        v.update(status="ACTIVE", reasons=[], notice=None, dispute=None, decided_by=by, decided_at=self.clock().isoformat(),
                 reminders=[], version=v["version"] + 1)
        if driver not in self._profiles and self.PROFILE_FROM_VERIFICATION:
            # Quick demo: a verified new driver gets the synthetic test car and approvals.
            self._profiles[driver] = synthetic_profile(self.clock())
        self._event("VERIFICATION_APPROVED", driver, by)

    # ---------- expiry ----------
    def _work_end(self, v):
        """The date the work permit stops counting, with a reviewed renewal receipt."""
        if v["work_status"] != "WORK_PERMIT" or "EAD" not in v["documents"]:
            return None
        end = date.fromisoformat(v["documents"]["EAD"]["expires_on"])
        receipt = v["documents"].get("EAD_RENEWAL_RECEIPT")
        if receipt and receipt.get("approved"):
            end = max(end, date.fromisoformat(receipt["expires_on"]))
        return end

    def _check_expiry(self, driver):
        v = self._verifications.get(driver)
        if not v or v["status"] not in ("ACTIVE", "PAUSED"):
            return
        today = self.clock().date()
        ends = {}
        lic = v["documents"].get("DRIVERS_LICENSE")
        if lic and lic["expires_on"]:
            ends["DRIVERS_LICENSE"] = date.fromisoformat(lic["expires_on"])
        work = self._work_end(v)
        if work:
            ends["EAD"] = work
        for kind, end in ends.items():
            left = (end - today).days
            for days in REMINDER_DAYS:
                tag = f"{kind}:{end.isoformat()}:{days}"
                if left <= days and tag not in v["reminders"]:
                    v["reminders"].append(tag)
                    self._event("DOCUMENT_REMINDER", driver, "AUTOMATIC")
        expired = [("EXPIRED_LICENSE" if k == "DRIVERS_LICENSE" else "EXPIRED_WORK_PERMIT") for k, end in ends.items() if end <= today]
        if expired and v["status"] == "ACTIVE":
            v.update(status="PAUSED", reasons=expired, version=v["version"] + 1)
            self._event("DRIVER_PAUSED", driver, "AUTOMATIC")
            # Booked rides go back out to other drivers; their riders are told.
            for r in list(self._requests.values()):
                if r.get("driver") == driver and r["status"] == "ASSIGNED":
                    self._retire_assignment(r, "CANNOT_FULFILL", driver)

    def check_all_expiry(self):
        for driver in list(self._verifications):
            self._check_expiry(driver)

    # ---------- Membership team ----------
    def _final_after(self, sent_at):
        d = dt(sent_at).date()
        while business_days_between(dt(sent_at).date(), d) < NOTICE_BUSINESS_DAYS:
            d += timedelta(days=1)
        return dt(sent_at) + timedelta(days=(d - dt(sent_at).date()).days)

    def admin_verifications(self):
        self.check_all_expiry()
        rows = []
        for driver in sorted(set(self._verifications) | {"driver-unverified"}):
            v = self.verification(driver)
            rows.append({"driver_id": driver, **{k: v[k] for k in ("status", "work_status", "reasons", "reason_text",
                         "notice", "dispute", "version", "decided_by", "decided_at", "needs")},
                         "documents": [{k: d[k] for k in ("kind", "checks", "expires_on", "number_last4", "source", "scanned_at")}
                                       for d in v["documents"].values()]})
        order = {"NEEDS_REVIEW": 0, "PAUSED": 1, "CHECKING": 2, "NOT_STARTED": 3, "NOT_APPROVED": 4, "ACTIVE": 5}
        return sorted(rows, key=lambda r: (order.get(r["status"], 9), r["driver_id"]))

    def decide_verification(self, uid, driver, body):
        fields(body, ("request_id", "decision", "reason", "expected_version"))
        key = (uid, driver, "verify-decision", request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            return deepcopy(prior[1])
        decision = get_enum(body["decision"], ("APPROVE", "NOTICE", "REJECT"), "decision")
        reason = body["reason"]
        if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 250:
            raise Problem(400, "Give a reason of 8 to 250 characters")
        if uid == driver:
            raise Problem(403, "Nobody can decide their own driver checks")
        v = self._verifications.get(driver)
        if not v or v["status"] not in ("NEEDS_REVIEW", "PAUSED"):
            raise Problem(409, "This driver isn't waiting for a decision")
        if body["expected_version"] != v["version"]:
            raise Problem(409, "Verification changed; refresh")
        if decision == "APPROVE":
            if v["status"] == "PAUSED" and any(r.startswith("EXPIRED") for r in v["reasons"]):
                raise Problem(409, "An expired document can't be approved; the driver scans a current one")
            if "EAD_RENEWAL_RECEIPT" in v["documents"]:
                v["documents"]["EAD_RENEWAL_RECEIPT"]["approved"] = True
            self._approve(driver, uid)
        elif decision == "NOTICE":
            if "BACKGROUND_RECORD" not in v["reasons"]:
                raise Problem(409, "A notice is for background-check results; for document problems, reject and let the driver rescan")
            v.update(notice={"sent_at": self.clock().isoformat(), "by": uid, "reason": reason.strip()}, version=v["version"] + 1)
            self._event("PRE_ADVERSE_NOTICE", driver, uid)
        else:
            if "BACKGROUND_RECORD" in v["reasons"]:
                if not v["notice"]:
                    raise Problem(409, "Send the notice first; the driver gets 5 business days to respond")
                if self.clock() < self._final_after(v["notice"]["sent_at"]):
                    raise Problem(409, "Wait 5 business days after the notice before the final decision")
            v.update(status="NOT_APPROVED", decided_by=uid, decided_at=self.clock().isoformat(), version=v["version"] + 1)
            self._event("VERIFICATION_REJECTED", driver, uid)
        self._audit(uid, "verification." + decision.lower(), driver, before=None, after=v["status"], reason=reason.strip())
        result = self.verification(driver)
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result
