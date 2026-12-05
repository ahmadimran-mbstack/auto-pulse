import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "scripts" / "check_migrations.py"
SPEC = importlib.util.spec_from_file_location("check_migrations", MODULE_PATH)
check_migrations = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_migrations)


def write_revision(versions: Path, revision: str, down_revision: str | None) -> None:
    parent = repr(down_revision)
    (versions / f"{revision}_test.py").write_text(
        f'revision = "{revision}"\ndown_revision = {parent}\n',
        encoding="utf-8",
    )


def test_repository_has_one_migration_head():
    heads = check_migrations.check_migrations(ROOT / "backend" / "alembic")
    assert len(heads) == 1


def test_two_heads_fail(tmp_path: Path):
    versions = tmp_path / "versions"
    versions.mkdir()
    write_revision(versions, "aaaaaaaaaaaa", None)
    write_revision(versions, "bbbbbbbbbbbb", None)

    with pytest.raises(check_migrations.MigrationCheckError, match="Expected one Alembic head"):
        check_migrations.check_migrations(tmp_path)


def test_missing_down_revision_fails(tmp_path: Path):
    versions = tmp_path / "versions"
    versions.mkdir()
    write_revision(versions, "cccccccccccc", "missing12345")

    with pytest.raises(check_migrations.MigrationCheckError, match="Invalid Alembic migration graph"):
        check_migrations.check_migrations(tmp_path)
