# SPDX-License-Identifier: AGPL-3.0-only
"""Reviewed safety continuity for the authenticated synthetic pilot.

No actual screening, adjudication, emergency response, or sanctions. All
mutations run within the existing SQLite transaction. No new storage buckets.
"""
from copy import deepcopy
from datetime import timedelta
from .app import Problem, dt, integer
from .community_market import fields, get_enum, request_id
from .eligibility import evaluate, CLEAN_FLAGS
from .community_recovery import conflicts
from . import community_journey as journey

SERIOUS = ("IDENTITY_MISMATCH", "UNSAFE_DRIVING", "HARASSMENT", "EMERGENCY")


class SafetyContinuity:
    def _held_cases(self, driver):
        return [c for c in self._cases.values() if c.get("assignment_driver")==driver
                and c.get("hold_status")=="ACTIVE"]

    def _eligible(self, driver, ride):
        return not self._held_cases(driver) and super()._eligible(driver, ride)

    def eligibility_status(self, driver):
        p=self._profiles.get(driver)
        if not p:
            return {"eligible_now":False,"reasons":["PROFILE_MISSING"],"synthetic":True}
        now=self.clock()
        # Generic readiness only. Exact itinerary/party eligibility is rechecked
        # at invitation, acceptance, arrival and start.
        checks=[evaluate(p,{"pickup_at":now.isoformat(),"duration_min":0,"airport":airport,
                            "vehicle":vehicle,"seats":1,"bags":0},now)
                for airport in ("IAH","HOU") for vehicle in p["vehicle"]["approved_classes"]]
        reasons=min(checks,key=len) if checks else ["VEHICLE_CLASS"]
        if self._held_cases(driver):reasons=[*reasons,"PRECAUTIONARY_REVIEW"]
        return {"eligible_now":not reasons,"reasons":reasons,
                "cleanliness_checked_at":p["cleanliness"]["checked_at"],
                "cleanliness_until":(dt(p["cleanliness"]["checked_at"])+timedelta(hours=24)).isoformat(),
                "document_expiries":{key:p[key] for key in ("license_until","background_until","driving_record_until","training_until")},
                "vehicle_expiries":{key:p["vehicle"][key] for key in ("insurance_until","registration_until","inspection_until")},
                "airport_expiries":deepcopy(p["vehicle"]["airport_authorized_until"]),
                "renewal":deepcopy(self._onboarding.get(driver,{}).get("renewal")),
                "synthetic":True}

    def availability(self, driver, body=None):
        row=super().availability(driver,body)
        # Retries return historical receipt for write. GET always current; don't
        # overwrite persisted availability consent when eligibility expires.
        if body is not None:return row
        readiness=self.eligibility_status(driver)
        return {**row,"effective":row["effective"] and readiness["eligible_now"],
                "eligibility_reasons":readiness["reasons"]}

    def renewal_submit(self,uid,body):
        fields(body,("request_id","expected_version","kind","fixture"))
        kind=get_enum(body["kind"],("CLEANLINESS","FULL"),"renewal type")
        fixture=get_enum(body["fixture"],("VALID_TEST_EVIDENCE","INVALID_TEST_EVIDENCE"),"synthetic evidence")
        def operation():
            row=self._onboarding.get(uid)
            if not row or row["status"]!="APPROVED" or uid not in self._profiles:
                raise Problem(403,"Approved test profile required")
            old=row.get("renewal",{});version=old.get("version",0)
            if integer(body["expected_version"],0,1000000,"expected_version")!=version or old.get("status")=="PENDING":
                raise Problem(409,"Renewal changed or already pending")
            renewal={"kind":kind,"fixture":fixture,"status":"PENDING","version":version+1,
                     "submitted_at":self.clock().isoformat(),"synthetic":True}
            row["renewal"]=renewal
            self._event("TEST_RENEWAL_SUBMITTED",uid,uid)
            return 201,deepcopy(renewal)
        return self._once(uid,uid,"renewal-submit",body,operation)

    def renewal_decide(self,reviewer,driver,body):
        fields(body,("request_id","expected_version","decision"))
        decision=get_enum(body["decision"],("APPROVE","REJECT"),"renewal decision")
        def operation():
            row=self._onboarding.get(driver,{}).get("renewal")
            p=self._profiles.get(driver)
            if not row or not p:raise Problem(404,"Renewal not found")
            if row["status"]!="PENDING" or integer(body["expected_version"],1,1000000,"expected_version")!=row["version"]:
                raise Problem(409,"Renewal changed; refresh")
            submitted=dt(row["submitted_at"]);now=self.clock()
            if decision=="APPROVE":
                if row["fixture"]!="VALID_TEST_EVIDENCE" or not timedelta(0)<=now-submitted<timedelta(hours=24):
                    raise Problem(409,"Synthetic evidence invalid or stale; reject and request new evidence")
                p["cleanliness"]={"checked_at":submitted.isoformat(),**{k:True for k in CLEAN_FLAGS}}
                if row["kind"]=="FULL":
                    expiry=(submitted+timedelta(days=100)).isoformat()
                    # Renew expiry dates only. No vehicle substitution, clearing
                    # safety holds, or upgrading eligibility flags.
                    for k in ("license_until","background_until","driving_record_until","training_until"):p[k]=expiry
                    for k in ("insurance_until","registration_until","inspection_until"):p["vehicle"][k]=expiry
                    for airport in p["vehicle"]["airport_authorized_until"]:p["vehicle"]["airport_authorized_until"][airport]=expiry
            row.update(status="APPROVED" if decision=="APPROVE" else "REJECTED",
                       version=row["version"]+1,decided_at=now.isoformat())
            self._refresh()
            self._event("TEST_RENEWAL_"+decision,driver,reviewer)
            return 200,deepcopy(row)
        return self._once(reviewer,driver,"renewal-decision",body,operation)

    def safety_report(self,uid,role,rid,body):
        # Existing historical replay must never relink a case to a replacement.
        fields(body,("request_id","category"))
        replay=(uid,rid,"safety-report",request_id(body["request_id"])) in self._action_keys
        result=super().safety_report(uid,role,rid,body)
        if not replay:
            self._cases[result["id"]]["assignment_driver"]=self._requests[rid].get("driver")
            if self.location_buffer and self._safety_block(rid):
                self.location_buffer.clear(rid)
        return result

    def _case_view(self,c):
        # Internal subject, appeal and reviewer details excluded from reports.
        return super()._case_view({k:v for k,v in c.items() if k not in
                ("assignment_driver","hold_status","hold_started_at","hold_due_at","hold_ended_at","appeal_status")})

    def case_list(self,uid,role):
        rows=super().case_list(uid,role)
        if role=="reviewer":
            for row in rows:
                c=self._cases[row["id"]]
                for key in ("assignment_driver","hold_status","hold_started_at","hold_due_at","hold_ended_at","appeal_status"):
                    if key in c:row[key]=c[key]
                row["hold_review_due"]=c.get("hold_status")=="ACTIVE" and dt(c["hold_due_at"])<=self.clock()
        return rows

    def _safety_block(self,rid):
        driver=self._requests.get(rid,{}).get("driver")
        # A report by a driver may concern the passenger; an old report with
        # no known subject is also kept blocked until explicitly reviewed.
        return any(c["ride_id"]==rid and c["status"]!="RESOLVED" and c["category"] in SERIOUS
                   and (c["reporter_role"]!="passenger" or not c.get("assignment_driver") or c["assignment_driver"]==driver)
                   for c in self._cases.values())

    def case_decision(self,uid,cid,body):
        c=self._cases.get(cid,{})
        if isinstance(body,dict) and body.get("decision")=="RESOLVE" and c.get("hold_status")=="ACTIVE":
            raise Problem(409,"Review the precautionary restriction before resolving the case")
        return super().case_decision(uid,cid,body)

    def hold_view(self,c):
        return {"id":c["id"],"status":c["hold_status"],"version":c["version"],
                "review_due_at":c["hold_due_at"],"appeal_status":c.get("appeal_status"),
                "review_due":c["hold_status"]=="ACTIVE" and dt(c["hold_due_at"])<=self.clock(),"synthetic":True}

    def driver_holds(self,uid):
        return [self.hold_view(c) for c in self._cases.values()
                if c.get("assignment_driver")==uid and c.get("hold_status")]

    def hold_decide(self,reviewer,cid,body):
        fields(body,("request_id","expected_version","decision","reason"))
        decision=get_enum(body["decision"],("PLACE","LIFT"),"restriction decision")
        reason=get_enum(body["reason"],("PRECAUTIONARY_REVIEW","REVIEWED_AND_CLEARED"),"restriction reason")
        def operation():
            c=self._cases.get(cid)
            if not c or not c.get("assignment_driver"):raise Problem(404,"Reported driver not found")
            if c["reporter_role"]!="passenger" or c["category"] not in SERIOUS or c["status"]!="ACKNOWLEDGED":
                raise Problem(409,"Acknowledged serious passenger report required")
            if integer(body["expected_version"],1,1000000,"expected_version")!=c["version"]:raise Problem(409,"Case changed; refresh")
            if decision=="PLACE":
                if c.get("hold_status") or reason!="PRECAUTIONARY_REVIEW":raise Problem(409,"Invalid restriction action")
                if self.location_buffer:
                    for ride in self._requests.values():
                        if ride.get("driver")==c["assignment_driver"]:
                            self.location_buffer.clear(ride["id"])
                c.update(hold_status="ACTIVE",hold_started_at=self.clock().isoformat(),
                         hold_due_at=(self.clock()+timedelta(hours=24)).isoformat())
            else:
                if c.get("hold_status")!="ACTIVE" or reason!="REVIEWED_AND_CLEARED":raise Problem(409,"Invalid restriction action")
                c.update(hold_status="LIFTED",hold_ended_at=self.clock().isoformat())
                if c.get("appeal_status")=="REQUESTED":c["appeal_status"]="REVIEWED"
            c["version"]+=1
            self._refresh()
            self._event("TEST_PRECAUTION_"+decision,cid,reviewer)
            return 200,self.hold_view(c)
        return self._once(reviewer,cid,"hold-decision",body,operation)

    def appeal_hold(self,uid,cid,body):
        fields(body,("request_id","expected_version"))
        def operation():
            c=self._cases.get(cid)
            if not c or c.get("assignment_driver")!=uid or c.get("hold_status")!="ACTIVE":raise Problem(404,"Restriction not found")
            if integer(body["expected_version"],1,1000000,"expected_version")!=c["version"] or c.get("appeal_status"):
                raise Problem(409,"Restriction changed or already appealed")
            c.update(appeal_status="REQUESTED",version=c["version"]+1)
            self._event("TEST_PRECAUTION_APPEAL",cid,uid)
            return 200,self.hold_view(c)
        return self._once(uid,cid,"hold-appeal",body,operation)

    def _request_view(self,ride,share_readiness=True):
        result=super()._request_view(ride,share_readiness)
        if ride["status"]=="ASSIGNED":
            result["driver_eligibility_review"]=not self._eligible(ride["driver"],ride)
            result["pickup_reset_available"]=self._coordination_locked(ride) and not ride.get("coordination_reset_used")
        return result

    def _coordination_locked(self,r):
        status=journey.state_view(self._journeys.get(r["id"]),self.clock()).get("pin_status")
        return bool(r.get("no_show_reported") or status in ("LOCKED","SUPPORT_REQUIRED"))

    def request_reset(self,uid,rid,body):
        def operation(r):
            if r["status"]!="ASSIGNED" or not self._coordination_locked(r) or r.get("coordination_reset_used") or r.get("coordination_reset_requested"):
                raise Problem(409,"No eligible pickup reset")
            r.update(coordination_reset_requested=True,version=r["version"]+1)
            self._event("PICKUP_RESET_REQUESTED",rid,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"request-reset",body,(),operation)

    def reset_coordination(self,uid,rid,body):
        def operation(r):
            now=self.clock()
            if (r["status"]!="ASSIGNED" or not self._coordination_locked(r) or not r.get("coordination_reset_requested")
                or r.get("coordination_reset_used") or r.get("pickup_change_pending") or self._safety_block(rid)
                or not self._eligible(r["driver"],r) or now>dt(r["pickup_at"])+timedelta(minutes=30)):
                raise Problem(409,"Cannot reset pickup; resolve safety, timing or eligibility first")
            # A late start must not jeopardize a subsequent booking. Evaluate
            # the actual possible start time, including completed anchors.
            d=r["driver"];candidate={**r,"pickup_at":max(now,dt(r["pickup_at"])).isoformat(),"status":"ASSIGNED"}
            if not self._eligible(d,candidate) or conflicts(self._itinerary(d,rid)+[candidate],now):
                raise Problem(409,"Reset would create a schedule conflict; recover the ride instead")
            # One audited reset per reservation. Old PIN/arrival/readiness destroyed.
            self._journeys[rid]=journey.new_journey()
            if self.location_buffer:self.location_buffer.clear(rid)
            r.pop("no_show_reported",None);r.pop("coordination_reset_requested",None)
            r.update(coordination_reset_used=True,version=r["version"]+1)
            self._event("PICKUP_RESET_REVIEWED",rid,uid)
            self._recheck(d)
            return self._receipt(r)
        return self._mutate(uid,rid,"review-reset",body,(),operation)

    def _retire_assignment(self,r,reason,actor):
        r.pop("coordination_reset_requested",None)
        super()._retire_assignment(r,reason,actor)
        if self.location_buffer:self.location_buffer.clear(r["id"])

    def review_recovery(self,uid,rid,body):
        def operation(r):
            if r["status"]!="ASSIGNED":raise Problem(409,"Only an unstarted assigned ride may be recovered")
            reason=get_enum(body["reason"],("ELIGIBILITY","SAFETY","COORDINATION","SCHEDULE"),"recovery reason")
            valid={"ELIGIBILITY":not self._eligible(r["driver"],r),"SAFETY":self._safety_block(rid),
                   "COORDINATION":self._coordination_locked(r),"SCHEDULE":r.get("schedule_status")=="CONFLICT" or r.get("pickup_change_pending")}
            if not valid[reason]:raise Problem(409,"Selected recovery reason is not present")
            self._retire_assignment(r,"REVIEW_"+reason,uid)
            return self._receipt(r)
        return self._mutate(uid,rid,"review-recovery",body,("reason",),operation)
