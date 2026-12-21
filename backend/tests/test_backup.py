import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from backend.backup import DATABASE_ENTRY, MANIFEST_ENTRY, restore_backup


def test_restore_rejects_corrupted_snapshot_without_creating_database(tmp_path: Path):
    archive = tmp_path / 'wrong.zip'
    with ZipFile(archive, 'w') as backup:
        backup.writestr(MANIFEST_ENTRY, json.dumps({'version': 1, 'sha256': 'invalid'}))
        backup.writestr(DATABASE_ENTRY, b'corrupted')
    destination = tmp_path / 'restored.sqlite3'
    with pytest.raises(ValueError, match='manifest'):
        restore_backup(archive, destination)
    assert not destination.exists()
