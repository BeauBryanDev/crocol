import psycopg

from graph_entities import EntityRow, GraphDraft, key_of

SOURCE_FILE = "river_towns.json"
REACHES = {
    "alto_magdalena": ("Río Magdalena, tramo alto",
                       ["Alto Magdalena"]),
    "medio_magdalena": ("Río Magdalena, tramo medio",
                        ["Medio Magdalena"]),
    "bajo_magdalena": ("Río Magdalena, tramo bajo",
                       ["Bajo Magdalena"]),
}
RIVER_TOWNS = """
SELECT t.town_id, t.name, t.department, t.reach, t.river_order,
       t.altitude_m, t.population, t.river_arm, t.aliases,
       ST_Y(t.geom), ST_X(t.geom), m.municipality_id
FROM core.river_towns t
LEFT JOIN core.municipalities m
  ON m.name_key = t.name_key AND core.name_key(m.department) = t.department_key
ORDER BY t.river_order
"""


def add_reaches(draft: GraphDraft) -> dict[str, tuple[str, str]]:

    reaches = {}
    for code, (name, aliases) in REACHES.items():
        reaches[code] = draft.add(EntityRow(
            "basin", key_of(name), name,
            props={"river_reach": True, "code": code},
            aliases=[name, *aliases]))
    return reaches


def town_props(row: tuple) -> dict:

    (town_id, _, _, reach, order, altitude, population, arm, _,
     lat, lon, _) = row
    return {
        "river_town": True,
        "river_town_id": town_id,
        "reach": reach,
        "river_order": order,
        "altitude_m": altitude,
        "population": population,
        "river_arm": arm,
        "lat": round(lat, 6),
        "lon": round(lon, 6),
    }


def town_entity(draft: GraphDraft, row: tuple) -> tuple[tuple[str, str], bool]:
    """Enrich the matching municipality, or add a new one for the town."""
    town_id, name, department, aliases, municipality_id = (
        row[0], row[1], row[2], row[8], row[11])
    props = town_props(row)

    ident = ("municipality", str(municipality_id))
    if municipality_id is not None and ident in draft.entities:
        known = draft.entities[ident]
        known.props.update(props)
        known.aliases.extend(a for a in aliases if a not in known.aliases)
        return ident, True

    label = f"{name.upper()} ({department.upper()})"
    ident = draft.add(EntityRow(
        "municipality", 
        f"river:{town_id}",
        label,
        "core.river_towns", 
        town_id, {"department": department, **props},
        [name, *aliases]))
    
    return ident, False


def load_river_towns(conn: psycopg.Connection, draft: GraphDraft) -> dict:
    """River towns as municipalities, chained source to mouth by UPSTREAM_OF."""
    reaches = add_reaches(draft)
    chain = []
    enriched = 0

    for row in conn.execute(RIVER_TOWNS):
        ident, matched = town_entity(draft, row)
        enriched += matched
        draft.link(ident, "IN_REACH", reaches[row[3]], "curated",
                   {"file": SOURCE_FILE})
        chain.append((ident, row[0], row[7]))

    for (upper, upper_id, upper_arm), (lower, lower_id, lower_arm) in zip(
            chain, chain[1:]):
        evidence = {"file": SOURCE_FILE, "towns": [upper_id, lower_id]}
        if upper_arm and lower_arm and upper_arm != lower_arm:
            evidence["parallel_arms"] = [upper_arm, lower_arm]
        draft.link(upper, "UPSTREAM_OF", lower, "curated", evidence)

    return {
        "river_towns": len(chain),
        "enriched_municipalities": enriched,
        "new_municipalities": len(chain) - enriched,
    }
