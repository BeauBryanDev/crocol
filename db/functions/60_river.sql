-- River towns for the weather tool. Names match the town name or an alias
-- by trigram similarity; a reach returns its towns; no name and no reach
-- returns the whole river. Rows come back in river order.
CREATE OR REPLACE FUNCTION geo.river_towns(town_names text[],
                                           reach_code text)
    RETURNS TABLE (town_id text, name text, department text, reach text,
                   river_order smallint, altitude_m real,
                   lat double precision, lon double precision,
                   matched text)
    LANGUAGE sql STABLE
    SET search_path = core, geo, public
AS $$
    WITH keys AS (
        SELECT t.town_id, core.name_key(t.name) AS k
        FROM core.river_towns t
        UNION ALL
        SELECT t.town_id, core.name_key(a)
        FROM core.river_towns t, unnest(t.aliases) AS a
    ), asked AS (
        SELECT DISTINCT ON (q.q) q.q, k.town_id
        FROM unnest(coalesce(river_towns.town_names, '{}')) AS q (q)
        JOIN keys k ON similarity(k.k, core.name_key(q.q)) >= 0.5
        ORDER BY q.q, similarity(k.k, core.name_key(q.q)) DESC
    ), picked AS (
        SELECT a.town_id, a.q AS matched FROM asked a
        UNION ALL
        SELECT t.town_id, t.reach FROM core.river_towns t
        WHERE t.reach = river_towns.reach_code
        UNION ALL
        SELECT t.town_id, 'rio_magdalena' FROM core.river_towns t
        WHERE coalesce(cardinality(river_towns.town_names), 0) = 0
          AND river_towns.reach_code IS NULL
    )
    SELECT DISTINCT ON (t.river_order)
           t.town_id, t.name, t.department, t.reach, t.river_order,
           t.altitude_m, ST_Y(t.geom), ST_X(t.geom), p.matched
    FROM picked p
    JOIN core.river_towns t ON t.town_id = p.town_id
    ORDER BY t.river_order, p.matched
$$;
