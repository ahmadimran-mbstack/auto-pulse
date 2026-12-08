# Migration safety

- Only the deploy pre-deploy/release step runs `alembic upgrade head` on production.
- Never run Alembic from a laptop against the production database.
- Keep development and production database URLs separate.
- Run `python scripts/check_migrations.py` before every deploy. It needs no database.
- Run `python scripts/check_db_revision.py` before upgrading. It only reads `alembic_version`.
- If two branches add migrations, the second branch to merge changes its `down_revision` to the new head.
- Do not leave two heads and do not invent a new base revision.
- Do not roll back application code after a migration ran without checking the database revision first.
- A database revision missing from the code means stop and investigate; do not stamp or delete it.
- A failed pre-deploy migration must stop the deploy. Do not hide the error in application startup.
- Adding columns is separate from updating models and application code; keep those changes reviewable.
