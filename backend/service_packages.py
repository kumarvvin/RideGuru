# SPDX-License-Identifier: AGPL-3.0-only
"""Server-owned service tier policy. Development only; benefits are not live SLAs."""
from dataclasses import dataclass

VERSION='service-packages-v1'
@dataclass(frozen=True)
class Package:
    vehicles: tuple
    fee_cents: int
    reserve_min: int
    platform_cost_cents: int
    benefits: tuple

PACKAGES={
    'STANDARD':Package(('SEDAN','COMFORT','XL','SUV','PREMIUM'),0,0,0,('Private ride','Standard luggage assistance','Flight monitoring (planned)')),
    'BUSINESS':Package(('COMFORT','SUV','PREMIUM'),2000,15,200,('Comfort-class or approved higher vehicle','15 additional minutes of reserved waiting','Flexible rescheduling and priority support (planned)')),
    'EXECUTIVE':Package(('PREMIUM',),5000,30,500,('Premium vehicle','30 additional minutes of reserved waiting','Meet and greet, enhanced flexibility and concierge assistance (planned)')),
}

def get_package(tier,vehicle):
    if not isinstance(tier,str) or tier not in PACKAGES: raise ValueError('Unsupported service package')
    p=PACKAGES[tier]
    if vehicle not in p.vehicles: raise ValueError('Vehicle not eligible for selected service package')
    return p

def catalogue():
    return {'policy_version':VERSION,'synthetic':True,'packages':{k:dict(vehicles=list(v.vehicles),fee_cents=v.fee_cents,reserve_min=v.reserve_min,benefits=list(v.benefits)) for k,v in PACKAGES.items()}}
