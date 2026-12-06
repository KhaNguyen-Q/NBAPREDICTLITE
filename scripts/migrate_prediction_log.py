"""One-time import of reports/prediction_log.csv into the Postgres prediction_log table.

Safe to re-run: rows whose (predicted_at_utc, game_id, model) already exist in the table are skipped.
Use --truncate to empty the table first and import the CSV from scratch.

    DATABASE_URL=postgresql://... python scripts/migrate_prediction_log.py [--csv PATH] [--truncate]

Prefer the direct (non-pooler) Neon URL for this script. If the app uses a pooled
DATABASE_URL, set DATABASE_URL_UNPOOLED to the direct URL so schema setup and
TRUNCATE run outside PgBouncer. Inserts are batched with executemany.
"""
import argparse
import os
import sys

import pandas as pd

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.services import prediction_store


def _key(predicted_at, game_id, model):
    ts = pd.to_datetime(predicted_at, errors="coerce", utc=True)
    return (None if pd.isna(ts) else ts.isoformat(), str(game_id), str(model).lower())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", default=prediction_store.CSV_PATH, help="CSV to import")
    parser.add_argument("--truncate", action="store_true", help="delete all rows in the table before importing")
    args = parser.parse_args(argv)

    if prediction_store.backend() != "postgres":
        print("DATABASE_URL is not set; nothing to migrate into.")
        return 1
    if not os.path.exists(args.csv):
        print(f"{args.csv} not found; nothing to migrate.")
        return 1

    df = pd.read_csv(args.csv, dtype={"game_id": str, "game_date": str, "model": str})
    missing = [c for c in prediction_store.HEADERS if c not in df.columns]
    if missing:
        print(f"{args.csv} is missing columns {missing}")
        return 1
    df = df[prediction_store.HEADERS]
    df = df[pd.to_datetime(df["predicted_at_utc"], errors="coerce", utc=True).notna()]

    prediction_store._ensure_schema()
    table = prediction_store.TABLE_NAME

    records = df.to_dict(orient="records")

    # One transaction, so a failed import never leaves a truncated table behind.
    def migrate(cur):
        cur.execute(f"SELECT predicted_at_utc, game_id, model FROM {table}")
        rows = cur.fetchall()
        before = len(rows)
        if args.truncate:
            cur.execute(f"TRUNCATE {table}")
            existing = set()
        else:
            existing = {_key(*row) for row in rows}
        to_insert = []
        skipped = 0
        for record in records:
            key = _key(record["predicted_at_utc"], record["game_id"], record["model"])
            if key in existing:
                skipped += 1
                continue
            existing.add(key)
            to_insert.append(prediction_store.to_db_values(record))
        cur.executemany(prediction_store.INSERT_SQL, to_insert)
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        return before, skipped, len(to_insert), cur.fetchone()[0]

    before, skipped, inserted, total = prediction_store._run(migrate)
    print(
        f"CSV rows: {len(df)}; skipped (already present): {skipped}; inserted: {inserted}; "
        f"table rows before: {before}; after: {total}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
