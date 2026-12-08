from pathlib import Path
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "backend" / "alembic"


class MigrationCheckError(Exception):
    pass


def check_migrations(script_dir: Path = SCRIPT_DIR) -> list[str]:
    config = Config()
    config.set_main_option("script_location", str(script_dir))
    config.set_main_option("prepend_sys_path", str(script_dir.parent))
    config.set_main_option("path_separator", "os")
    try:
        scripts = ScriptDirectory.from_config(config)
        revisions = list(scripts.walk_revisions())
        for revision in revisions:
            parents = revision.down_revision
            if parents is None:
                continue
            if isinstance(parents, str):
                parents = (parents,)
            for parent in parents:
                if scripts.get_revision(parent) is None:
                    raise MigrationCheckError(
                        f"Revision {revision.revision} has unresolved down_revision {parent}"
                    )
        heads = sorted(scripts.get_heads())
    except MigrationCheckError:
        raise
    except Exception as exc:
        raise MigrationCheckError(f"Invalid Alembic migration graph: {exc}") from exc

    if not revisions:
        raise MigrationCheckError("No Alembic revisions found")
    if len(heads) != 1:
        raise MigrationCheckError(
            f"Expected one Alembic head, found {len(heads)}: {', '.join(heads) or '(none)'}"
        )
    return heads


def main() -> int:
    try:
        heads = check_migrations()
    except MigrationCheckError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Alembic head: {heads[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
