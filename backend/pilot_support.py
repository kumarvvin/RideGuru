# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic trip feedback and support. No contact exchange or real operations."""
from copy import deepcopy
from datetime import timedelta
from .app import Problem, dt, integer
from .community_market import fields, get_enum, new_id

FEEDBACK_TAGS={
    "passenger":("PUNCTUAL","CLEAN_VEHICLE","COURTEOUS","HELPFUL","SMOOTH_RIDE"),
    "driver":("READY_AT_PICKUP","COURTEOUS","CLEAR_COMMUNICATION"),
}
SUPPORT_KINDS={
    "passenger":("BOOKING","PAYMENT","SERVICE","ACCESSIBILITY","LOST_ITEM"),
    "driver":("BOOKING","PAYMENT","SERVICE","ACCESSIBILITY","FOUND_ITEM"),
}
ITEM_KINDS=("LOST_ITEM","FOUND_ITEM")
ITEM_CATEGORIES=("BAG","ELECTRONICS","CLOTHING","TRAVEL_ESSENTIAL","OTHER")
ITEM_RESPONSES=("POSSIBLE_MATCH","NO_MATCH","UNSURE")
OPEN_CASES=("OPEN","ACKNOWLEDGED","REOPENED")
SHARE_WINDOW=timedelta(days=7)
MAX_SUPPORT_CASES=300
MAX_FEEDBACK=200

class SupportDesk:
    def _prior_driver(self,r,uid):
        # Only accepted assignments, not invitations or rejected offers.
        # Older cancelled replacement assignments without a surviving grant
        # cannot be inferred; fail closed rather than leak ride ownership.
        rid=r["id"]
        return (uid in self._released.get(rid,set()) or
                uid in self._support_assignments.get(rid,[]) or
                any(o["request"]==rid and o["driver"]==uid and o["status"]=="CANCELLED"
                    for o in self._offers.values()))

    def cancel(self,uid,rid,body):
        r=self._requests.get(rid)
        driver=r.get("driver") if r and r["status"]=="ASSIGNED" else None
        result=super().cancel(uid,rid,body)
        if driver and self._requests[rid]["status"]=="CANCELLED":
            grants=self._support_assignments.setdefault(rid,[])
            if driver not in grants:grants.append(driver)
        return result

    def _support_ride(self,uid,role,rid,completed=False):
        r=self._requests.get(rid)
        if not r or role not in ("passenger","driver"):raise Problem(404,"Ride not found")
        if role=="passenger":
            if r["passenger"]!=uid:raise Problem(404,"Ride not found")
        elif r.get("driver")!=uid and (completed or not self._prior_driver(r,uid)):
            raise Problem(404,"Ride not found")
        if completed and r["status"]!="COMPLETED":
            raise Problem(409,"Completed ride required")
        return r

    def prior_support_rides(self,uid):
        # Former driver receives their old ride reference only: no current
        # booking status, passenger identity, replacement driver or location.
        former={rid for rid,drivers in self._released.items() if uid in drivers}
        former.update(rid for rid,drivers in self._support_assignments.items() if uid in drivers)
        former.update(o["request"] for o in self._offers.values()
                      if o["driver"]==uid and o["status"]=="CANCELLED")
        return [{"id":r["id"]} for r in self._requests.values()
                if r["id"] in former and r.get("driver")!=uid]

    def _feedback_view(self,row):
        return {k:deepcopy(row[k]) for k in ("id","ride_id","author_role","rating","tags","created_at","synthetic")}

    def feedback_list(self,uid,role):
        past = [v for _, v in self._archived().entities("_feedback", person=None if role == "reviewer" else uid)]
        return [self._feedback_view(row) for row in past + list(self._feedback.values())
                if role=="reviewer" or row["author"]==uid]

    def submit_feedback(self,uid,role,rid,body):
        fields(body,("request_id","rating","tags"))
        self._support_ride(uid,role,rid,completed=True)
        rating=integer(body["rating"],1,5,"rating")
        tags=body["tags"]
        if (not isinstance(tags,list) or len(tags)>3
            or any(not isinstance(t,str) or t not in FEEDBACK_TAGS[role] for t in tags)
            or len(set(tags))!=len(tags)):
            raise Problem(400,"Choose up to three distinct feedback tags")
        key=rid+":"+uid
        def operation():
            if key in self._feedback:raise Problem(409,"You already rated this ride")
            if len(self._feedback)>=MAX_FEEDBACK:raise Problem(409,"Local feedback capacity reached")
            row={"id":new_id(),"ride_id":rid,"author":uid,"author_role":role,
                 "rating":rating,"tags":list(tags),"created_at":self.clock().isoformat(),"synthetic":True}
            self._feedback[key]=row
            self._event("TEST_FEEDBACK_SUBMITTED",row["id"],uid)
            return 201,self._feedback_view(row)
        return self._once(uid,rid,"feedback-submit",body,operation)

    def _shared(self,c):
        return (c["kind"] in ITEM_KINDS and c["status"] in OPEN_CASES and c.get("share_enabled") is True
                and self.clock()<dt(c["share_until"]))

    def _case_access(self,c,uid,role):
        if role=="reviewer":return "REVIEWER"
        if c["reporter"]==uid:return "REPORTER"
        if c.get("counterpart")==uid and self._shared(c):return "COUNTERPART"
        return None

    def _support_case_view(self,c,access):
        row={k:deepcopy(c[k]) for k in ("id","ride_id","kind","reporter_role","status","version",
                                      "created_at","updated_at","appeal_used","synthetic")}
        row["access"]=access
        if c["kind"] in ITEM_KINDS:
            row.update(item_category=c["item_category"],shared=self._shared(c),
                       share_until=c["share_until"],response=c.get("response"))
        if c.get("resolution"):row["resolution"]=c["resolution"]
        return row

    def support_list(self,uid,role):
        rows=[]
        for c in self._support_cases.values():
            access=self._case_access(c,uid,role)
            if access:rows.append(self._support_case_view(c,access))
        # Open work first. Within open/closed groups oldest first.
        return sorted(rows,key=lambda c:(c["status"] not in OPEN_CASES,c["created_at"],c["id"]))

    def open_support(self,uid,role,rid,body):
        fields(body,("request_id","kind","item_category","share_with_counterpart"))
        kind=get_enum(body["kind"],SUPPORT_KINDS[role],"support category")
        item=kind in ITEM_KINDS
        r=self._support_ride(uid,role,rid,completed=item)
        share=body["share_with_counterpart"]
        if type(share) is not bool:raise Problem(400,"Sharing requires explicit boolean consent")
        if item:
            category=get_enum(body["item_category"],ITEM_CATEGORIES,"item category")
        elif body["item_category"] is not None or share:
            raise Problem(400,"Only lost/found item cases may be shared")
        def operation():
            if len(self._support_cases)>=MAX_SUPPORT_CASES:raise Problem(409,"Local support capacity reached")
            # One case per category per ride and reporter. Reopen existing
            # case rather than silently create duplicate queues/notifications.
            same=[c for c in self._support_cases.values() if c["ride_id"]==rid and c["reporter"]==uid and c["kind"]==kind]
            withdrawn=[c for c in same if c["status"]=="WITHDRAWN"]
            if withdrawn and len(withdrawn)==len(same):
                # Asking again after a withdrawal reopens that case instead of a duplicate (#47).
                c=withdrawn[-1]
                self._restore_withdrawn(c)
                if item:
                    c.update(item_category=category,share_enabled=share and self.clock()<dt(c["share_until"]))
                c.update(version=c["version"]+1,updated_at=self.clock().isoformat())
                self._event("TEST_SUPPORT_RESTORED",c["id"],uid)
                return 200,self._support_case_view(c,"REPORTER")
            if same:
                raise Problem(409,"A case for this category already exists; review your cases")
            now=self.clock()
            c={"id":new_id(),"ride_id":rid,"reporter":uid,"reporter_role":role,"kind":kind,
               "status":"OPEN","version":1,"created_at":now.isoformat(),"updated_at":now.isoformat(),
               "appeal_used":False,"synthetic":True}
            if item:
                c.update(item_category=category,counterpart=r["driver"] if role=="passenger" else r["passenger"],
                         share_enabled=share,share_until=(now+SHARE_WINDOW).isoformat(),response=None)
            self._support_cases[c["id"]]=c
            self._event("TEST_SUPPORT_OPENED",c["id"],uid)
            return 201,self._support_case_view(c,"REPORTER")
        return self._once(uid,rid,"support-open",body,operation)

    def _restore_withdrawn(self,c):
        if c.get("restored_after_withdrawal"):
            raise Problem(409,"This case was already reopened once after withdrawal; contact support")
        c.update(status="OPEN",restored_after_withdrawal=True)
        if c["kind"] in ITEM_KINDS:c["share_enabled"]=False

    def support_action(self,uid,role,cid,action,body):
        required={
            "decision":("decision","reason"),"reopen":(),"withdraw":(),
            "share":("enabled",),"respond":("response",),
        }
        fields(body,("request_id","expected_version",*required[action]))
        c=self._support_cases.get(cid)
        access=self._case_access(c,uid,role) if c else None
        expected_access={"decision":"REVIEWER","reopen":"REPORTER","withdraw":"REPORTER",
                         "share":"REPORTER","respond":"COUNTERPART"}[action]
        # Authorize before replay so a former counterpart cannot retrieve a
        # cached response after consent expires or is withdrawn.
        if access!=expected_access:raise Problem(404,"Support case not found")
        def operation():
            if integer(body["expected_version"],1,1000000,"expected_version")!=c["version"]:
                raise Problem(409,"Support case changed; refresh")
            status=c["status"];item=c["kind"] in ITEM_KINDS
            if action=="decision":
                decision=get_enum(body["decision"],("ACKNOWLEDGE","RESOLVE"),"support decision")
                if decision=="ACKNOWLEDGE":
                    if status not in ("OPEN","REOPENED") or body["reason"]!="REVIEW_IN_PROGRESS":
                        raise Problem(409,"Open or reopened case required")
                    c["status"]="ACKNOWLEDGED"
                else:
                    outcomes=("ITEM_NOT_LOCATED","EXTERNAL_COORDINATION_REQUIRED","INFORMATION_PROVIDED") if item else (
                        "INFORMATION_PROVIDED","REFERRED_TO_FINANCE","REFERRED_TO_DISPATCH","NO_ACTION_REQUIRED")
                    outcome=get_enum(body["reason"],outcomes,"resolution")
                    if status!="ACKNOWLEDGED":raise Problem(409,"Acknowledge before resolving")
                    c.update(status="RESOLVED",resolution=outcome)
                    if item:c["share_enabled"]=False
            elif action=="reopen" and status=="WITHDRAWN":
                self._restore_withdrawn(c)  # sharing stays off until the reporter opts in again
            elif action=="reopen":
                if status!="RESOLVED" or c["appeal_used"]:
                    raise Problem(409,"One reopen is allowed after resolution")
                c.update(status="REOPENED",appeal_used=True)
                c.pop("resolution",None)
                if item:c["share_enabled"]=False
            elif action=="withdraw":
                if status not in OPEN_CASES:raise Problem(409,"Only open cases may be withdrawn")
                c["status"]="WITHDRAWN"
                if item:c["share_enabled"]=False
            elif action=="share":
                enabled=body["enabled"]
                if not item or type(enabled) is not bool:raise Problem(400,"Item consent requires boolean value")
                if status not in OPEN_CASES or enabled==c["share_enabled"] or (enabled and self.clock()>=dt(c["share_until"])):
                    raise Problem(409,"Sharing cannot be changed in this state")
                c["share_enabled"]=enabled
            elif action=="respond":
                response=get_enum(body["response"],ITEM_RESPONSES,"item response")
                if not self._shared(c):raise Problem(404,"Support case not found")
                if c.get("response")==response:raise Problem(409,"Response already recorded")
                c["response"]=response
            c.update(version=c["version"]+1,updated_at=self.clock().isoformat())
            event=body["decision"] if action=="decision" else (
                "SHARE_ENABLED" if body["enabled"] else "SHARE_DISABLED") if action=="share" else action.upper()
            self._event("TEST_SUPPORT_"+event,cid,uid)
            return 200,self._support_case_view(c,access)
        return self._once(uid,cid,"support-"+action,body,operation)
