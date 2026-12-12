"""Explicit PostgreSQL schema install for the independently gated V6 worker."""
import argparse
from os import environ

from sqlalchemy import create_engine, inspect, text

from app.db.v6_daily import GUARD_PREDICTIONS, PREDICTION_TRIGGER, fixture_batches, metadata


def install(connection):
    connection.execute(text("SELECT pg_advisory_xact_lock(60293006)"))
    inspector = inspect(connection)
    all_tables = set(metadata.tables)
    existing = set(inspector.get_table_names()) & all_tables
    if existing:
        needs_batch_table = existing == all_tables - {fixture_batches.name}
        if existing != all_tables and not needs_batch_table:
            raise RuntimeError("V6_DAILY_SCHEMA_PARTIAL")
        trigger = connection.execute(text("""
            SELECT 1 FROM information_schema.triggers
            WHERE event_object_schema = current_schema()
              AND event_object_table = 'v6_daily_predictions'
              AND trigger_name = 'v6_prediction_guard'
              AND event_manipulation IN ('INSERT','UPDATE','DELETE')
        """)).all()
        if len(trigger) != 3 or any(
            set(metadata.tables[name].columns.keys()) != {column["name"] for column in inspector.get_columns(name)}
            for name in existing
        ):
            raise RuntimeError("V6_DAILY_SCHEMA_MISMATCH")
        if needs_batch_table:
            fixture_batches.create(connection, checkfirst=False)
            return "UPGRADED"
        return "ALREADY_INSTALLED"
    metadata.create_all(connection, checkfirst=False)
    connection.exec_driver_sql(GUARD_PREDICTIONS)
    connection.exec_driver_sql(PREDICTION_TRIGGER)
    return "INSTALLED"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.parse_args()
    url = environ["V6_DAILY_DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(url, hide_parameters=True, connect_args={
        "connect_timeout": 8, "options": "-c statement_timeout=15000 -c lock_timeout=5000",
    })
    try:
        with engine.begin() as connection:
            print(install(connection))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
