import argparse
import os
from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url-env", required=True)
    args = parser.parse_args()

    load_dotenv(BACKEND / ".env", override=False)
    raw_url = os.environ.get(args.url_env)
    if not raw_url:
        print(f"ERROR: {args.url_env} is not set", file=sys.stderr)
        return 1

    try:
        if raw_url.startswith("postgres://"):
            raw_url = raw_url.replace("postgres://", "postgresql://", 1)
        url = make_url(raw_url)
        print(f"host={url.host or '(not set)'}")
        print(f"database={url.database or '(not set)'}")

        sys.path.insert(0, str(BACKEND))
        from app.db.session import Base
        import app.models
        import app.test_lab.models

        model_tables = Base.metadata.tables
        engine = create_engine(url, poolclass=NullPool)
        try:
            with engine.connect() as connection:
                rows = connection.execute(
                    text(
                        "SELECT table_name, column_name, is_nullable "
                        "FROM information_schema.columns "
                        "WHERE table_schema = 'public' "
                        "ORDER BY table_name, ordinal_position"
                    )
                ).mappings().all()
        finally:
            engine.dispose()
    except Exception as exc:
        print(f"ERROR: schema comparison failed ({type(exc).__name__})", file=sys.stderr)
        return 1

    db_tables: dict[str, dict[str, bool]] = {}
    for row in rows:
        db_tables.setdefault(row["table_name"], {})[row["column_name"]] = (
            row["is_nullable"] == "YES"
        )

    model_names = set(model_tables)
    db_names = set(db_tables)
    print("Tables missing in DB:", ", ".join(sorted(model_names - db_names)) or "none")
    print("Tables missing in models:", ", ".join(sorted(db_names - model_names)) or "none")

    missing_in_db = []
    missing_in_models = []
    nullability_differences = []
    for table_name in sorted(model_names & db_names):
        model_columns = {
            column.name: column.nullable for column in model_tables[table_name].columns
        }
        db_columns = db_tables[table_name]
        missing_in_db.extend(
            f"{table_name}.{name}" for name in sorted(set(model_columns) - set(db_columns))
        )
        missing_in_models.extend(
            f"{table_name}.{name}" for name in sorted(set(db_columns) - set(model_columns))
        )
        for name in sorted(set(model_columns) & set(db_columns)):
            if model_columns[name] != db_columns[name]:
                model_nullability = "NULL" if model_columns[name] else "NOT NULL"
                db_nullability = "NULL" if db_columns[name] else "NOT NULL"
                nullability_differences.append(
                    f"{table_name}.{name}: model={model_nullability}, DB={db_nullability}"
                )

    def print_list(title: str, items: list[str]) -> None:
        print(f"{title}:", ", ".join(items) if items else "none")

    print_list("Columns missing in DB", missing_in_db)
    print_list("Columns missing in models", missing_in_models)
    print_list("Nullability differences", nullability_differences)
    return 1 if any(
        (
            model_names - db_names,
            db_names - model_names,
            missing_in_db,
            missing_in_models,
            nullability_differences,
        )
    ) else 0


if __name__ == "__main__":
    raise SystemExit(main())
