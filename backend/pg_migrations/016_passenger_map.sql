-- SPDX-License-Identifier: AGPL-3.0-only
-- #243 map-first passenger journey: the local OpenStreetMap gazetteer (places and street addresses,
-- loaded from the dataset built by scripts/build_houston_map.py) and the immutable exact pickup and
-- drop-off a passenger confirmed for a ride. Dispatch still works by service area: a ride's exact
-- places must lie in the ride's own pickup and drop-off areas.

-- One row per loaded dataset; at most one is active. Data © OpenStreetMap contributors, ODbL 1.0.
CREATE TABLE geo_dataset (
    id text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{32}$'),
    source text NOT NULL CHECK (length(source) BETWEEN 3 AND 120),
    license text NOT NULL CHECK (length(license) BETWEEN 3 AND 40),
    osm_timestamp text CHECK (osm_timestamp IS NULL OR length(osm_timestamp) <= 40),
    places integer NOT NULL CHECK (places >= 0),
    active boolean NOT NULL DEFAULT false,
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE UNIQUE INDEX geo_dataset_one_active ON geo_dataset ((true)) WHERE active;

CREATE TABLE geo_place (
    dataset_id text NOT NULL REFERENCES geo_dataset (id),
    id bigint NOT NULL CHECK (id > 0),
    osm_ref text NOT NULL CHECK (osm_ref ~ '^[nw][0-9]{1,15}$'),
    precision text NOT NULL CHECK (precision IN ('PLACE', 'ADDRESS')),
    category text NOT NULL CHECK (length(category) BETWEEN 1 AND 90),
    name text NOT NULL CHECK (length(name) <= 120),
    housenumber text NOT NULL CHECK (length(housenumber) <= 20),
    street text NOT NULL CHECK (length(street) <= 80),
    postcode text NOT NULL CHECK (length(postcode) <= 10),
    lat double precision NOT NULL CHECK (lat BETWEEN 29.0 AND 30.5),
    lon double precision NOT NULL CHECK (lon BETWEEN -96.3 AND -94.5),
    search text NOT NULL CHECK (length(search) BETWEEN 3 AND 260),
    PRIMARY KEY (dataset_id, id),
    CHECK (precision = 'ADDRESS' OR length(name) > 0),
    CHECK (precision = 'PLACE' OR (length(housenumber) > 0 AND length(street) > 0))
);
CREATE TABLE geo_place_token (
    dataset_id text NOT NULL,
    token text NOT NULL CHECK (length(token) BETWEEN 1 AND 40),
    place_id bigint NOT NULL,
    PRIMARY KEY (dataset_id, token, place_id),
    FOREIGN KEY (dataset_id, place_id) REFERENCES geo_place (dataset_id, id)
);
CREATE INDEX geo_place_token_prefix ON geo_place_token (dataset_id, token text_pattern_ops);

-- The passenger's confirmed exact pickup and drop-off for one ride, recorded once while the ride is
-- still an uninvited request, inside the ride's own service areas. The route figures are the local
-- router's answer at that moment (or UNAVAILABLE); they never set a fare.
CREATE TABLE ride_place (
    ride_id uuid PRIMARY KEY REFERENCES ride (id),
    ride_version bigint NOT NULL CHECK (ride_version > 0),
    dataset_id text NOT NULL REFERENCES geo_dataset (id),
    pickup_lat double precision NOT NULL CHECK (pickup_lat BETWEEN 29.0 AND 30.5),
    pickup_lon double precision NOT NULL CHECK (pickup_lon BETWEEN -96.3 AND -94.5),
    pickup_label text NOT NULL CHECK (length(pickup_label) BETWEEN 1 AND 160),
    pickup_area text NOT NULL,
    dropoff_lat double precision NOT NULL CHECK (dropoff_lat BETWEEN 29.0 AND 30.5),
    dropoff_lon double precision NOT NULL CHECK (dropoff_lon BETWEEN -96.3 AND -94.5),
    dropoff_label text NOT NULL CHECK (length(dropoff_label) BETWEEN 1 AND 160),
    dropoff_area text NOT NULL,
    route_source text NOT NULL CHECK (route_source IN ('LOCAL_OSM_ROUTER', 'UNAVAILABLE')),
    distance_m integer CHECK (distance_m BETWEEN 1 AND 400000),
    duration_s integer CHECK (duration_s BETWEEN 1 AND 86400),
    route_sha256 text CHECK (route_sha256 ~ '^[0-9a-f]{64}$'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((route_source = 'LOCAL_OSM_ROUTER') =
           (distance_m IS NOT NULL AND duration_s IS NOT NULL AND route_sha256 IS NOT NULL))
);

CREATE FUNCTION guard_ride_place() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM ride WHERE id=NEW.ride_id AND status='REQUESTED'
        AND version=NEW.ride_version FOR UPDATE;
    IF NOT FOUND OR EXISTS (SELECT 1 FROM invitation WHERE ride_id=NEW.ride_id) THEN
        RAISE EXCEPTION 'Ride places unavailable' USING ERRCODE='RG001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM synthetic_dispatch_context
                   WHERE ride_id=NEW.ride_id AND pickup_catalog=NEW.pickup_area)
       OR NOT EXISTS (SELECT 1 FROM fixture_ride_itinerary
                      WHERE ride_id=NEW.ride_id AND dropoff_catalog=NEW.dropoff_area) THEN
        RAISE EXCEPTION 'Ride places outside the ride areas' USING ERRCODE='RG001';
    END IF;
    NEW.recorded_at := clock_timestamp();
    RETURN NEW;
END $$;
CREATE TRIGGER guard_ride_place BEFORE INSERT ON ride_place
    FOR EACH ROW EXECUTE FUNCTION guard_ride_place();
CREATE TRIGGER immutable_ride_place BEFORE UPDATE OR DELETE ON ride_place
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();
