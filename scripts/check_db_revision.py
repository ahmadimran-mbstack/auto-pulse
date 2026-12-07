import os
from pathlib import Path
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def main() -> int:
    load_dotenv(BACKEND / ".env", override=False)
    raw_url = os.environ.get("DATABASE_URL_DIRECT")
    if not raw_url:
        print("ERROR: DATABASE_URL_DIRECT is not set", file=sys.stderr)
        return 1

    try:
        if raw_url.startswith("postgres://"):
            raw_url = raw_url.replace("postgres://", "postgresql://", 1)
        url = make_url(raw_url)
        print(f"host={url.host or '(not set)'}")
        print(f"database={url.database or '(not set)'}")

        config = Config()
        config.set_main_option("script_location", str(BACKEND / "alembic"))
        config.set_main_option("prepend_sys_path", str(BACKEND))
        config.set_main_option("path_separator", "os")
        scripts = ScriptDirectory.from_config(config)
        known_revisions = {revision.revision for revision in scripts.walk_revisions()}

        engine = create_engine(url, poolclass=NullPool)
        try:
            with engine.connect() as connection:
                rows = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalars().all()
        finally:
            engine.dispose()
    except Exception as exc:
        print(
            f"ERROR: read-only database revision check failed ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1

    if not rows:
        print("ERROR: alembic_version contains no revision", file=sys.stderr)
        return 1

    unknown = sorted(set(rows) - known_revisions)
    if unknown:
        print(f"Database revision not found in code: {', '.join(unknown)}", file=sys.stderr)
        print("the database is ahead of or different from this code", file=sys.stderr)
        print("Likely causes:", file=sys.stderr)
        print("- a migration was applied from a feature branch", file=sys.stderr)
        print("- code was rolled back after a migration ran", file=sys.stderr)
        print("- development and production share one database", file=sys.stderr)
        return 1

    print(f"Database revision present in code: {', '.join(sorted(set(rows)))}")
    print(f"Code head(s): {', '.join(sorted(scripts.get_heads()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
