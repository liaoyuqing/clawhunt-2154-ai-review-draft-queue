"""Write the live table shape (columns, indexes, constraints) to docs/checks/schema.log.

Only structural facts are printed: the connection string and credentials never
reach stdout or the log.
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import inspect, text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "checks" / "schema.log"
TABLES = ("drafts", "ai_draft_events")


def main() -> int:
    from app.db import get_engine

    engine = get_engine()
    inspector = inspect(engine)
    lines: list[str] = []

    with engine.connect() as connection:
        version = str(connection.execute(text("select version()")).scalar_one())
        index_rows = connection.execute(
            text(
                "select tablename, indexname, indexdef from pg_indexes "
                "where schemaname = current_schema() "
                "and tablename in ('drafts','ai_draft_events') "
                "order by tablename, indexname"
            )
        ).all()
        constraint_rows = connection.execute(
            text(
                "select conrelid::regclass::text as table_name, conname, "
                "pg_get_constraintdef(oid) as definition from pg_constraint "
                "where connamespace = current_schema()::regnamespace "
                "and conrelid::regclass::text in ('drafts','ai_draft_events') "
                "order by 1, 2"
            )
        ).all()

    lines.append(f"server: {version.split(' on ')[0]}")
    lines.append(f"dialect: {engine.dialect.name}")
    lines.append("")

    for table in TABLES:
        lines.append(f"table {table}")
        for column in inspector.get_columns(table):
            nullable = "NOT NULL" if not column["nullable"] else "NULL"
            default = f" default={column['default']}" if column.get("default") else ""
            lines.append(
                f"  column {column['name']:<20} {str(column['type']):<30} {nullable}{default}"
            )
        lines.append("")

    lines.append("indexes")
    for row in index_rows:
        lines.append(f"  {row.indexdef}")
    lines.append("")
    lines.append("constraints")
    for row in constraint_rows:
        lines.append(f"  {row.table_name}.{row.conname}: {row.definition}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    print(f"tables={len(TABLES)} indexes={len(index_rows)} constraints={len(constraint_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
