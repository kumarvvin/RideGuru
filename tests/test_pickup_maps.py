# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from backend import geocoding as geo
from backend.community_market import CommunityMarket, DEMO_ACTORS
from backend.app import Problem


class PickupMaps(unittest.TestCase):
    def setUp(self):
        geo._cache.clear()
        self.addCleanup(geo._cache.clear)

    def search(self, query, first, second, mode=''):
        with patch.dict(geo.PROVIDERS, photon=lambda q: first, nominatim=lambda q: second), \
             patch.object(geo, 'providers', return_value=['photon','nominatim']):
            return geo.handle('/geo/api/?q='+geo.urllib.parse.quote(query)+mode,'fixture')[1]['features']

    def test_number_alone_does_not_end_search(self):
        def house(street, lon, zip_code):
            return geo.feature(29.77,lon,housenumber='123',street=street,city='Katy',postcode=zip_code,source='test')
        wrong=[house('Other Road',-95.82,'77494'),house('Test Lane',-95.81,'77449')]
        right=house('Test Lane',-95.80,'77494')
        self.assertEqual(self.search('123 Test Ln, Katy TX 77494',wrong,[right])[0],dict(right,address_match=True))

    def test_suggest_does_not_query_full_address_provider(self):
        result=geo.handle
        with patch.dict(geo.PROVIDERS, photon=lambda q: [], nominatim=lambda q: self.fail('autocomplete')), \
             patch.object(geo, 'providers', return_value=['photon','nominatim']):
            self.assertEqual(result('/geo/api/?q=123+Test&suggest=1','fixture')[1]['features'],[])

    def test_intra_zone_dispatch(self):
        now=datetime(2026,12,21,16,tzinfo=timezone.utc)
        market=CommunityMarket(lambda:now)
        origin=dict(lat=29.7858,lon=-95.8244,label='Test A')
        command=dict(request_id='same-zone-001',origin=origin,destination=dict(lat=29.76,lon=-95.80,label='Test B'),
                     pickup_at=(now+timedelta(hours=2)).isoformat(),return_at=None,vehicle='SEDAN',seats=1,bags=1)
        with patch('backend.road_routing.road',return_value=None):
            market.dispatch('POST','/itineraries',DEMO_ACTORS['rider-a'],command)
            with self.assertRaises(Problem):
                market.dispatch('POST','/itineraries',DEMO_ACTORS['rider-a'],dict(command,request_id='same-zone-002',destination=origin))
        self.assertTrue(market.dispatch('GET','/invitations',DEMO_ACTORS['driver-a'],{})[1])
