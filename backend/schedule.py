# SPDX-License-Identifier: AGPL-3.0-only
"""Conservative sandbox driver schedule, with optimistic transactional updates."""
from datetime import datetime, timedelta, timezone

BUFFER_MIN = 20
MAX_RESERVATIONS = 200

def interval(ride):
    start = datetime.fromisoformat(ride['pickup_at'])
    end = start + timedelta(minutes=int(ride['duration_min']) + BUFFER_MIN)
    return {'id':ride['id'], 'start':start.isoformat(), 'end':end.isoformat()}

def plan(schedule, add, remove, now):
    reservations = [dict(r) for r in schedule.get('reservations', [])
                    if r['id'] not in remove and datetime.fromisoformat(r['end']) > now]
    for ride in add:
        item = interval(ride)
        if any(item['start'] < r['end'] and r['start'] < item['end'] for r in reservations):
            raise ValueError('Driver schedule conflicts with an existing reservation')
        reservations.append(item)
    if len(reservations) > MAX_RESERVATIONS:
        raise ValueError('Driver reservation limit reached')
    return {'id': schedule['id'], 'kind':'SCHEDULE', 'version':int(schedule.get('version',0))+1,
            'reservations': sorted(reservations,key=lambda x:x['start'])}
