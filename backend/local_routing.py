# SPDX-License-Identifier: AGPL-3.0-only
"""Optional local OSRM adapter. Fixed zone-centre test coordinates only.
No public routing endpoint, exact pickup address or production navigation.
"""
from decimal import Decimal, ROUND_HALF_UP
import json
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
from urllib.error import URLError
from .app import Problem

# Illustrative route-centre coordinates, not actual pickup points. Not airport
# curbside authorizations or a real geocoding dataset.
POINTS={"IAH":(29.9902,-95.3368),"HOU":(29.6454,-95.2789),
        "Katy":(29.7858,-95.8244),"West Houston":(29.7600,-95.6200),
        "Cypress":(29.9691,-95.6972),"Sugar Land":(29.6197,-95.6349),
        "Downtown":(29.7604,-95.3698),"Galveston":(29.3013,-94.7977),
        "Clear Lake":(29.5609,-95.0835),"League City":(29.5075,-95.0949),"Texas City":(29.3838,-94.9027)}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def route_preview(ride,port=None,opener=None):
    origin,dest=(ride["zone"],ride["airport"]) if ride["direction"]=="TO_AIRPORT" else (ride["airport"],ride["zone"])
    fallback={"source":"MODELED_CORRIDOR","origin":origin,"destination":dest,
              "distance_miles10":ride["distance_miles10"],"duration_min":ride["duration_min"],
              "geometry":None,"notice":"Model estimate only; not live routing or traffic."}
    if ride.get("stop_extra_minutes"):
        return {**fallback,"notice":"Modeled trip with planned stops; exact stop locations not collected. No road geometry or live traffic."}
    if port is None:return fallback
    if type(port) is not int or not 1<=port<=65535:raise Problem(503,"Invalid local OSRM configuration")
    if origin not in POINTS or dest not in POINTS:raise Problem(409,"Unsupported route centre")
    def pair(point):
        lat,lon=point
        return f"{lon:.6f},{lat:.6f}"
    url=f"http://127.0.0.1:{port}/route/v1/driving/{pair(POINTS[origin])};{pair(POINTS[dest])}?overview=full&geometries=geojson&steps=false"
    # No remote host, no redirects, no inherited HTTP proxy, bounded response.
    opener=opener or build_opener(NoRedirect(),ProxyHandler({}))
    try:
        with opener.open(Request(url,headers={"Accept":"application/json"}),timeout=3) as res:
            data=res.read(500001)
        if len(data)>500000:raise ValueError("Oversized route")
        obj=json.loads(data)
        if not isinstance(obj,dict) or obj.get("code")!="Ok":raise ValueError("Route not available")
        route=obj["routes"][0];geometry=route["geometry"]
        coords=geometry["coordinates"]
        if geometry["type"]!="LineString" or not 2<=len(coords)<=10000:raise ValueError("Unexpected route geometry")
        if any(not isinstance(p,list) or len(p)!=2 or any(type(v) not in (int,float) for v in p) or not (-180<=p[0]<=180 and -90<=p[1]<=90) for p in coords):raise ValueError("Invalid geometry")
        distance=Decimal(str(route["distance"]));duration=Decimal(str(route["duration"]))
        if not distance.is_finite() or not duration.is_finite() or not 0<distance<=1000000 or not 0<duration<=86400:raise ValueError("Invalid route estimate")
        return {"source":"OSRM_LOCAL","origin":origin,"destination":dest,
                "distance_miles10":int((distance/Decimal("160.9344")).quantize(Decimal("1"),rounding=ROUND_HALF_UP)),
                "duration_min":int((duration/60).quantize(Decimal("1"),rounding=ROUND_HALF_UP)),
                "geometry":geometry,"notice":"Route between illustrative zone centres; not live traffic, exact addresses or airport curbside guidance."}
    except (URLError,OSError,ValueError,KeyError,IndexError,TypeError,ArithmeticError,AttributeError):
        # Explicit degraded mode, never disguise static estimates as live routing.
        return {**fallback,"notice":"Local OSRM unavailable; modeled corridor estimate only."}
