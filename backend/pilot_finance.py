# SPDX-License-Identifier: AGPL-3.0-only
"""Local payment simulator and balanced postings. No network/card/real settlement."""
from copy import deepcopy
from .app import Problem, dt

def locked_total(pricing):
    keys=("driver_payout_cents","commission_cents","operating_fee_cents","external_fee_cents","estimated_processing_cents","tax_cents","total_cents")
    if any(type(pricing.get(k)) is not int or pricing[k]<0 for k in keys):
        raise Problem(409,"Invalid locked monetary components")
    # Quotes locked before fair fares (v5) carry no insurance line.
    insurance=pricing.get("insurance_cents",0)
    if type(insurance) is not int or insurance<0:
        raise Problem(409,"Invalid locked monetary components")
    expected=sum(pricing[k] for k in keys[:-1])+insurance
    if expected!=pricing["total_cents"] or pricing["commission_cents"]!=0 or pricing["driver_payout_cents"]!=pricing.get("driver_fare_cents"):
        raise Problem(409,"Locked quote does not balance")
    return expected

def authorize(ride,now):
    return {"ride_id":ride["id"],"payer":ride["passenger"],"quote":deepcopy(ride["locked_pricing"]),
            "amount_cents":locked_total(ride["locked_pricing"]),"currency":"USD","state":"AUTHORIZED",
            "payout_status":"NOT_DUE","authorized_at":now.isoformat(),"synthetic":True}

def post(journal,entry_id,kind,ride_id,now,lines):
    if entry_id in journal:raise Problem(409,"Journal entry already posted")
    lines=[{"account":a,"debit_cents":d,"credit_cents":c} for a,d,c in lines if d or c]
    if not lines or any(type(x[k]) is not int or x[k]<0 for x in lines for k in ("debit_cents","credit_cents")) or any(bool(x["debit_cents"])==bool(x["credit_cents"]) for x in lines):
        raise Problem(409,"Invalid posting")
    if sum(x["debit_cents"] for x in lines)!=sum(x["credit_cents"] for x in lines):
        raise Problem(409,"Unbalanced journal")
    journal[entry_id]={"id":entry_id,"kind":kind,"ride_id":ride_id,"at":now.isoformat(),"currency":"USD","synthetic":True,"lines":lines}

def capture(payment,ride,journal,now):
    if payment["state"]!="AUTHORIZED" or ride["status"]!="COMPLETED":
        raise Problem(409,"Capture requires completed authorized ride")
    q=payment["quote"];total=locked_total(q);rid=ride["id"];driver=ride["driver"]
    if q!=ride["locked_pricing"]:raise Problem(409,"Locked fare mismatch")
    post(journal,"capture:"+rid,"CAPTURE",rid,now,[
        ("processor_clearing",total,0),
        ("driver_payable:"+driver,0,q["driver_payout_cents"]),
        ("operating_cost_contribution",0,q["operating_fee_cents"]),
        ("insurance_payable",0,q.get("insurance_cents",0)),
        ("external_fee_payable",0,q["external_fee_cents"]),
        ("processing_fee_payable",0,q["estimated_processing_cents"]),
        ("tax_payable",0,q["tax_cents"]),
    ])
    payment.update(state="CAPTURED",payout_status="AVAILABLE",captured_at=now.isoformat(),driver=driver)
    from .city_routes import endpoints
    origin, dest = endpoints(ride)
    payment["receipt"]={"receipt_id":"SIM-"+rid,"ride_id":rid,"origin_zone":origin,"destination_zone":dest,
        "started_at":ride.get("started_at"),"completed_at":ride["completed_at"],"modeled_distance_miles10":ride["distance_miles10"],
        "modeled_duration_min":ride["duration_min"],"elapsed_seconds":max(0,int((now-dt(ride["started_at"])).total_seconds())) if ride.get("started_at") else None,"fare":deepcopy(q),"paid_cents":total,"currency":"USD",
        "synthetic":True,"notice":"Simulation only: no money charged; distance/time estimates are modeled, not measured."}

def capture_tip(payment,tip,journal,now):
    """A tip after the fare was captured: its own balanced entry. The driver gets the whole
    tip; the card cost the rider paid on top goes to processing (issue #88)."""
    if payment["state"] not in ("CAPTURED","REFUNDED") or payment.get("tip_cents"):
        raise Problem(409,"Tip needs a captured fare and no earlier tip")
    rid=payment["ride_id"];amount,cost=tip["amount_cents"],tip["card_cost_cents"]
    post(journal,"tip:"+rid,"TIP_CAPTURE",rid,now,[
        ("processor_clearing",amount+cost,0),
        ("driver_payable:"+payment["driver"],0,amount),
        ("processing_fee_payable",0,cost),
    ])
    payment.update(tip_cents=amount,tip_card_cost_cents=cost,tip_payout_status="AVAILABLE",tip_captured_at=now.isoformat())
    if payment.get("receipt"):
        payment["receipt"].update(tip_cents=amount,tip_card_cost_cents=cost,total_with_tip_cents=payment["receipt"]["paid_cents"]+amount+cost)

def capture_extras(payment,extras,journal,now):
    """Waiting and approved tolls (#95), right after the fare: their own balanced entry. The
    driver gets the whole amount; the card cost on top goes to processing, as for a tip."""
    if payment["state"]!="CAPTURED" or payment.get("extras_cents"):
        raise Problem(409,"Extras need a captured fare and no earlier extras")
    rid=payment["ride_id"];amount,cost=extras["amount_cents"],extras["card_cost_cents"]
    post(journal,"extras:"+rid,"EXTRAS_CAPTURE",rid,now,[
        ("processor_clearing",amount+cost,0),
        ("driver_payable:"+payment["driver"],0,amount),
        ("processing_fee_payable",0,cost),
    ])
    payment.update(extras_cents=amount,extras_card_cost_cents=cost,extras_captured_at=now.isoformat())
    if payment.get("receipt"):
        payment["receipt"].update(waiting=deepcopy(extras.get("waiting")),tolls=deepcopy(extras.get("tolls")),
                                  extras_cents=amount,extras_card_cost_cents=cost,paid_cents=payment["receipt"]["paid_cents"]+amount+cost)

def tip_payout(payment,journal,now):
    if payment.get("tip_payout_status")!="AVAILABLE":
        raise Problem(409,"No tip waiting to be paid out")
    rid=payment["ride_id"]
    post(journal,"tip-payout:"+rid,"TIP_PAYOUT",rid,now,[
        ("driver_payable:"+payment["driver"],payment["tip_cents"],0),("processor_clearing",0,payment["tip_cents"])])
    payment.update(tip_payout_status="SIMULATED_PAID",tip_paid_at=now.isoformat())

def void(payment,now):
    if payment["state"]!="AUTHORIZED":raise Problem(409,"Only an authorization can be voided")
    payment.update(state="VOIDED",voided_at=now.isoformat(),payout_status="NOT_DUE")

def payout(payment,journal,now):
    if payment["state"]!="CAPTURED" or payment["payout_status"]!="AVAILABLE":
        raise Problem(409,"Payout requires a captured, unsettled ride")
    rid=payment["ride_id"];amount=payment["quote"]["driver_payout_cents"]+payment.get("extras_cents",0)
    if amount:
        post(journal,"payout:"+rid,"PAYOUT",rid,now,[
            ("driver_payable:"+payment["driver"],amount,0),("processor_clearing",0,amount)])
    payment.update(payout_status="SIMULATED_PAID",paid_at=now.isoformat())

def refund(payment,journal,now):
    if payment["state"]!="CAPTURED" or payment["payout_status"]!="AVAILABLE":
        raise Problem(409,"Full automatic simulation only before payout; post-payout cases require reconciliation")
    rid=payment["ride_id"]
    original=journal.get("capture:"+rid)
    if not original:raise Problem(409,"Capture journal missing")
    post(journal,"refund:"+rid,"REFUND",rid,now,
         [(x["account"],x["credit_cents"],x["debit_cents"]) for x in original["lines"]])
    extras=journal.get("extras:"+rid)
    if extras:   # #95: a full refund gives back waiting and tolls too
        post(journal,"extras-refund:"+rid,"EXTRAS_REFUND",rid,now,
             [(x["account"],x["credit_cents"],x["debit_cents"]) for x in extras["lines"]])
    payment.update(state="REFUNDED",payout_status="REVERSED",refunded_at=now.isoformat(),
                   refunded_cents=payment["amount_cents"]+payment.get("extras_cents",0)+payment.get("extras_card_cost_cents",0))

def rider_view(payment):
    return {k:deepcopy(v) for k,v in payment.items() if k not in ("payer","driver")}
