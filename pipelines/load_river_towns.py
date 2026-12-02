import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from config.settings import ROOT, get_settings

DESCRIPTION = (
    "Seed core.river_towns from the owner's river_towns.json (18 landmark "
    "towns along the Magdalena river). Reloaded from scratch in one "
    "transaction. Usage: magdalena/bin/python pipelines/load_river_towns.py "
    "[--dry-run]"
)
SOURCE = ROOT / "river_towns.json"
REACHES = ("alto_magdalena", "medio_magdalena", "bajo_magdalena")
REQUIRED = {
    "id": str,
    "town": str,
    "departament": str,
    "geolocation": list,
    "altitud": (int, float),
    "basin": str,
    "population": int,
}
RIVER_ARMS = ("brazo_de_mompox", "brazo_de_loba")
MAX_ALIASES = 10
MAX_ALIAS_CHARS = 80
LAT_RANGE = (-4.3, 13.5)
LON_RANGE = (-79.1, -66.8)
MAX_TOWNS = 100
SYNC_TARGET = "spatial_river_towns"
INSERT = """
INSERT INTO core.river_towns
    (town_id, name, department, reach, river_order, altitude_m, population,
     river_arm, aliases, geom)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
        ST_SetSRID(ST_MakePoint(%s, %s), 4326))
"""
MUNICIPALITY_MATCHES = """
SELECT t.town_id, m.municipality_id, m.name
FROM core.river_towns t
JOIN core.municipalities m
  ON m.name_key = t.name_key AND core.name_key(m.department) = t.department_key
ORDER BY t.river_order
"""
SYNC_STATE = """
INSERT INTO ops.sync_state
    (target, pipeline_version, item_count, checksum, synced_at, details)
VALUES (%s, 'river-towns-v1', %s, %s, now(), %s)
ON CONFLICT (target) DO UPDATE SET
    pipeline_version = EXCLUDED.pipeline_version,
    item_count = EXCLUDED.item_count,
    checksum = EXCLUDED.checksum,
    synced_at = now(),
    details = EXCLUDED.details
"""


def check_record(record: dict) -> None:

    for key, kind in REQUIRED.items():
        if not isinstance(record.get(key), kind) or isinstance(
                record.get(key), bool):
            raise ValueError(f"{record.get('id')}: bad or missing '{key}'")

    if record["basin"] not in REACHES:
        raise ValueError(f"{record['id']}: unknown basin {record['basin']}")

    arm = record.get("river_arm")
    if arm is not None and arm not in RIVER_ARMS:
        raise ValueError(f"{record['id']}: unknown river_arm {arm}")

    aliases = record.get("aliases", [])
    if not isinstance(aliases, list) or len(aliases) > MAX_ALIASES:
        raise ValueError(f"{record['id']}: aliases must be a short list")
    for alias in aliases:
        if not isinstance(alias, str) or not 0 < len(alias) <= MAX_ALIAS_CHARS:
            raise ValueError(f"{record['id']}: bad alias {alias!r}")

    point = record["geolocation"]
    if len(point) != 2:
        raise ValueError(f"{record['id']}: geolocation must be [lat, lon]")
    lat, lon = point
    if not LAT_RANGE[0] <= lat <= LAT_RANGE[1]:
        raise ValueError(f"{record['id']}: latitude {lat} outside Colombia")
    if not LON_RANGE[0] <= lon <= LON_RANGE[1]:
        raise ValueError(f"{record['id']}: longitude {lon} outside Colombia")


def river_chain(records: list[dict]) -> list[dict]:
    """Records ordered source to mouth, following upstream_of links."""
    by_id = {record["id"]: record for record in records}
    if len(by_id) != len(records):
        raise ValueError("duplicate town ids")

    for record in records:
        below = record.get("upstream_of")
        if below is not None and by_id.get(below, {}).get(
                "downstream_of") != record["id"]:
            raise ValueError(f"{record['id']} -> {below}: links disagree")

    heads = [r for r in records if r.get("downstream_of") is None]
    if len(heads) != 1:
        raise ValueError(f"expected one source town, found {len(heads)}")

    chain = [heads[0]]
    while chain[-1].get("upstream_of") is not None:
        chain.append(by_id[chain[-1]["upstream_of"]])
        if len(chain) > len(records):
            raise ValueError("upstream_of links form a cycle")
    if len(chain) != len(records):
        raise ValueError(f"chain covers {len(chain)} of {len(records)} towns")
    return chain


def check_order(chain: list[dict]) -> None:

    for upper, lower in zip(chain, chain[1:]):
        if lower["altitud"] > upper["altitud"]:
            raise ValueError(f"{lower['id']} sits above {upper['id']}")
        if REACHES.index(lower["basin"]) < REACHES.index(upper["basin"]):
            raise ValueError(f"{lower['id']}: reach order goes upstream")


def read_towns(path: Path) -> list[dict]:

    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, list) or not 0 < len(records) <= MAX_TOWNS:
        raise ValueError(f"{path.name}: expected a list of towns")

    for record in records:
        if not isinstance(record, dict):
            raise ValueError(f"{path.name}: every town must be an object")
        check_record(record)

    chain = river_chain(records)
    check_order(chain)
    return chain


def rows_of(chain: list[dict]) -> list[tuple]:

    rows = []
    for order, record in enumerate(chain, start=1):
        lat, lon = record["geolocation"]
        rows.append((
            record["id"],
            record["town"].strip(),
            record["departament"].strip(),
            record["basin"],
            order,
            float(record["altitud"]),
            record["population"],
            record.get("river_arm"),
            [alias.strip() for alias in record.get("aliases", [])],
            float(lon),
            float(lat),
        ))
    return rows


def load(conn: psycopg.Connection, rows: list[tuple]) -> dict:

    conn.execute("TRUNCATE core.river_towns")
    with conn.cursor() as cur:
        cur.executemany(INSERT, rows)

    count = conn.execute("SELECT count(*) FROM core.river_towns").fetchone()[0]
    if count != len(rows):
        raise RuntimeError(f"{count} towns loaded, {len(rows)} expected")

    matches = conn.execute(MUNICIPALITY_MATCHES).fetchall()
    return {
        "towns": count,
        "municipality_matches": len(matches),
        "matched": [f"{town} -> {mid} {name}" for town, mid, name in matches],
    }


def run(dry_run: bool) -> None:

    started = time.perf_counter()
    if not SOURCE.exists():
        sys.exit(f"missing {SOURCE}")
    try:
        chain = read_towns(SOURCE)
    except (ValueError, json.JSONDecodeError) as error:
        sys.exit(f"{SOURCE.name}: {error}")

    rows = rows_of(chain)
    for row in rows:
        print(f"  {row[4]:2d} {row[0]:<22} {row[3]:<16} {row[5]:6.0f} m "
              f"{row[7] or ''} {', '.join(row[8])}")
    if dry_run:
        return

    dsn = get_settings().pg_dsn
    if dsn is None:
        sys.exit("PG_DSN is not set in .env")
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    with psycopg.connect(dsn.get_secret_value()) as conn, conn.transaction():
        notes = load(conn, rows)
        conn.execute(SYNC_STATE, (SYNC_TARGET, notes["towns"], digest,
                                  Jsonb({**notes, "file": SOURCE.name})))

    print(f"loaded {notes['towns']} towns; "
          f"{notes['municipality_matches']} match core.municipalities")
    for line in notes["matched"]:
        print(f"  {line}")
    print(f"done in {time.perf_counter() - started:.1f} s")


def main() -> None:

    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--dry-run", action="store_true",
                        help="read and check the JSON, no database writes")
    run(parser.parse_args().dry_run)


if __name__ == "__main__":
    main()
