# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned eligibility policy. Inputs are trusted, reviewed attestations, not driver claims.
Development only: no live verification or compliance certification.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from math import isfinite

POLICY_VERSION='houston-driver-draft-v1'
# Maximum age and minimum verified passenger/cargo capacity by service class.
CLASS_RULES={'SEDAN':(12,4,3),'COMFORT':(8,4,4),'XL':(12,6,4),'SUV':(10,6,6),'PREMIUM':(6,4,3)}
DRIVER_FLAGS=('identity_verified','background_pass','driving_record_pass','training_complete','nondiscrimination_ack','service_animal_ack','authorized_to_drive')
VEHICLE_FLAGS=('registration_verified','use_authorized','tnc_coverage_verified','roadworthy','title_approved','seatbelts_ok','ac_ok','recall_review_pass','cargo_verified')
CLEAN_FLAGS=('interior_clean','exterior_clean','odor_free','cargo_clear','no_smoke','no_hazard')

def moment(value):
    try:
        t=datetime.fromisoformat(value.replace('Z','+00:00'))
        if t.tzinfo is None: return None
        return t.astimezone(timezone.utc)
    except (ValueError,TypeError,AttributeError): return None

def evaluate(profile,ride,now):
    """Return reason codes. Fail closed on absent/unverified data. Single reviewed vehicle per profile.
    Profile must come from a trusted admin store. Review valid through scheduled end + buffer.
    Cleanliness attestation is current at assignment; recheck before dispatch is future work.
    """
    if not isinstance(profile,dict): return ['PROFILE_MISSING']
    reasons=[]; p=profile; v=p.get('vehicle') or {}; c=p.get('cleanliness') or {}
    if not isinstance(v,dict) or not isinstance(c,dict): return ['PROFILE_INVALID']
    if p.get('status')!='APPROVED': reasons.append('DRIVER_NOT_APPROVED')
    if not isinstance(p.get('age'),(int,Decimal)) or p['age']<21: reasons.append('MINIMUM_AGE')
    for k in DRIVER_FLAGS:
        if p.get(k) is not True: reasons.append(k.upper())
    pickup=moment(ride.get('pickup_at'))
    if pickup is None: return reasons+['PICKUP_INVALID']
    end=max(pickup,now)+timedelta(minutes=int(ride.get('duration_min',60))+20)
    for k in ('license_until','background_until','driving_record_until','training_until'):
        if not moment(p.get(k)) or moment(p[k])<=max(now,end): reasons.append(k.upper())
    for k in VEHICLE_FLAGS:
        if v.get(k) is not True: reasons.append(k.upper())
    for k in ('insurance_until','registration_until','inspection_until'):
        if not moment(v.get(k)) or moment(v[k])<=max(now,end): reasons.append(k.upper())
    # Equipment here is synthetic only; never infer actual accessibility certification.
    wheelchair=int(ride.get('wheelchair_accessible',False))
    occupied=int(ride.get('seats',1))+wheelchair
    if wheelchair and (p.get('test_only') is not True or v.get('test_wheelchair_accessible') is not True): reasons.append('WHEELCHAIR_EQUIPMENT_UNVERIFIED')
    if ride.get('child_seats',0) and (p.get('test_only') is not True or v.get('test_child_seats',0)<ride['child_seats']): reasons.append('CHILD_SEAT_EQUIPMENT_UNVERIFIED')
    if v.get('doors',0)<4: reasons.append('DOOR_REQUIREMENT')
    seats=v.get('passenger_seats',0); bags=v.get('bag_capacity',0)
    if not isinstance(seats,(int,Decimal)) or not 1<=seats<=7 or seats<occupied: reasons.append('SEAT_CAPACITY')
    if not isinstance(bags,(int,Decimal)) or bags<int(ride.get('bags',0)): reasons.append('CARGO_CAPACITY')
    # Capacity measured with occupied seats, not brochure maximum.
    capacity_by_seats=v.get('bags_by_occupied_seats',{})
    if not isinstance(capacity_by_seats,dict) or capacity_by_seats.get(str(occupied),-1)<int(ride.get('bags',0))+wheelchair: reasons.append('OCCUPIED_CARGO_CAPACITY')
    requested=ride.get('vehicle','SEDAN'); rules=CLASS_RULES.get(requested)
    if not rules or requested not in v.get('approved_classes',[]): reasons.append('VEHICLE_CLASS')
    if rules:
        max_age,min_seats,min_bags=rules; year=v.get('model_year',0)
        if not isinstance(year,(int,Decimal)) or not 0<=pickup.year-year<=max_age: reasons.append('VEHICLE_AGE')
        if isinstance(seats,(int,Decimal)) and isinstance(bags,(int,Decimal)) and (seats<min_seats or bags<min_bags): reasons.append('CLASS_CAPACITY')
    permit=moment((v.get('airport_authorized_until') or {}).get(ride.get('airport')))
    city = False
    if ride.get('direction') == 'CITY' and ride.get('airport') is None:
        from .city_routes import ZONES
        start, finish = ride.get('zone'), ride.get('destination_zone')
        city = (isinstance(start,str) and isinstance(finish,str) and
                start in ZONES and finish in ZONES and start != finish)
        if not city and isinstance(start, str) and start == finish and start in ZONES:
            # Same area is valid only for two independently validated city points.
            from . import places_geo as geo
            from .app import Problem
            try:
                a = geo.point(ride.get("pickup_point"), "pickup")
                b = geo.point(ride.get("dropoff_point"), "drop-off")
                city = (geo.area_of(a) == geo.area_of(b) == start and
                        geo.miles_between((a["lat"], a["lon"]), (b["lat"], b["lon"])) >= geo.MIN_TRIP_MI)
            except Problem:
                city = False
    if not city and (permit is None or permit<=max(now,end)): reasons.append('AIRPORT_AUTHORIZATION')
    stamp=moment(c.get('checked_at'))
    if stamp is None or not timedelta(0)<=now-stamp<=timedelta(hours=24): reasons.append('CLEANLINESS_CHECK_STALE')
    for k in CLEAN_FLAGS:
        if c.get(k) is not True: reasons.append(k.upper())
    if p.get('safety_hold') is not False: reasons.append('SAFETY_HOLD')
    return reasons
