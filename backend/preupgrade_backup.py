from contextlib import closing
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from backend.backup import backup_filename, create_backup, read_only_database
from backend.database import ROOT


def backup_before_update(database: Path) -> Path | None:
    if not database.is_file() or database.stat().st_size == 0:
        return None
    migrations = ScriptDirectory.from_config(Config(str(ROOT / 'backend' / 'alembic.ini')))
    with closing(read_only_database(database)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'alembic_version'").fetchone():
            return None
        current = {row[0] for row in conn.execute('SELECT version_num FROM alembic_version')}
    if not current or current == set(migrations.get_heads()):
        return None
    archive = database.parent / 'backups' / f'pre-upgrade-{backup_filename()}'
    create_backup(database, archive)
    return archive
