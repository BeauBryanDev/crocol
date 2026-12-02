CREATE TABLE core.river_towns (
    town_id        text PRIMARY KEY CHECK (town_id ~ '^[a-z0-9_]+$'),
    name           text NOT NULL,
    department     text NOT NULL,
    name_key       text GENERATED ALWAYS AS (core.name_key(name)) STORED,
    department_key text GENERATED ALWAYS AS (core.name_key(department)) STORED,
    reach          text NOT NULL CHECK (reach IN
                       ('alto_magdalena', 'medio_magdalena', 'bajo_magdalena')),
    river_order    smallint NOT NULL UNIQUE CHECK (river_order > 0),
    altitude_m     real NOT NULL CHECK (altitude_m BETWEEN 0 AND 4000),
    population     integer CHECK (population > 0),
    geom           geometry(Point, 4326) NOT NULL,
    geom_ctm12     geometry(Point, 9377)
                   GENERATED ALWAYS AS (ST_Transform(geom, 9377)) STORED,
    UNIQUE (name_key, department_key)
);
CREATE INDEX river_towns_geom_idx ON core.river_towns USING gist (geom);
