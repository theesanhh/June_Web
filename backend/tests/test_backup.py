import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from alembic import command
from alembic.config import Config

from backend.automatic_backup import ensure_daily_backup
from backend.backup import DATABASE_ENTRY, MANIFEST_ENTRY, restore_backup
from backend.database import ROOT


def test_restore_rejects_corrupted_snapshot_without_creating_database(tmp_path: Path):
    archive = tmp_path / 'wrong.zip'
    with ZipFile(archive, 'w') as backup:
        backup.writestr(MANIFEST_ENTRY, json.dumps({'version': 1, 'sha256': 'invalid'}))
        backup.writestr(DATABASE_ENTRY, b'corrupted')
    destination = tmp_path / 'restored.sqlite3'
    with pytest.raises(ValueError, match='manifest'):
        restore_backup(archive, destination)
    assert not destination.exists()


def test_daily_backup_creates_one_archive_per_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    source = tmp_path / 'local.sqlite3'
    assert ensure_daily_backup(source) is None
    monkeypatch.setenv('JUNE_DB_PATH', str(source))
    command.upgrade(Config(str(ROOT / 'backend' / 'alembic.ini')), 'head')
    archive = ensure_daily_backup(source)
    assert archive is not None and archive.parent == tmp_path / 'backups'
    assert archive.name.startswith('local-daily-')
    assert ensure_daily_backup(source) is None
    assert list(archive.parent.glob('*.zip')) == [archive]
