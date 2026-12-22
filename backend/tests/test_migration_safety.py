import sqlite3
import sys
from contextlib import closing
from io import BytesIO, TextIOWrapper
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from backend.backup import restore_backup
from backend.database import ROOT
from backend import launcher
from backend.preupgrade_backup import backup_before_update


def test_preupgrade_archive_restores_previous_revision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    database = tmp_path / 'june.sqlite3'
    monkeypatch.setenv('JUNE_DB_PATH', str(database))
    context = Config(str(ROOT / 'backend' / 'alembic.ini'))
    assert backup_before_update(database) is None
    command.upgrade(context, '0001_shop_settings')
    archive = backup_before_update(database)
    assert archive is not None and archive.name.startswith('pre-upgrade-')
    command.upgrade(context, 'head')
    assert backup_before_update(database) is None
    restored = tmp_path / 'previous.sqlite3'
    restore_backup(archive, restored)
    with closing(sqlite3.connect(restored)) as conn:
        assert conn.execute('SELECT version_num FROM alembic_version').fetchone() == ('0001_shop_settings',)


def test_failed_migration_rolls_back_table_creation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    database = tmp_path / 'june.sqlite3'
    monkeypatch.setenv('JUNE_DB_PATH', str(database))
    migrations = tmp_path / 'migrations'
    versions = migrations / 'versions'
    versions.mkdir(parents=True)
    original = ROOT / 'backend' / 'migrations' / 'env.py'
    (migrations / 'env.py').write_text(original.read_text(encoding='utf-8'), encoding='utf-8')
    (versions / 'failed.py').write_text('''
import sqlalchemy as sa
from alembic import op

revision = 'broken_test_only'
down_revision = None

def upgrade():
    op.create_table('should_rollback', sa.Column('id', sa.Integer, primary_key=True))
    raise RuntimeError('fixture aborts after DDL')
''', encoding='utf-8')
    config = Config(str(ROOT / 'backend' / 'alembic.ini'))
    config.set_main_option('script_location', str(migrations).replace('%', '%%'))
    with pytest.raises(RuntimeError, match='fixture aborts after DDL'):
        command.upgrade(config, 'head')
    with closing(sqlite3.connect(database)) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_schema WHERE name = 'should_rollback'").fetchone()


def test_launcher_reports_unicode_on_legacy_windows_output(monkeypatch: pytest.MonkeyPatch):
    storage = BytesIO()
    stream = TextIOWrapper(storage, encoding='cp1252')

    def simulated_launch(port, open_browser):
        print('Đã tạo bản sao trước nâng cấp.')
        return f'http://127.0.0.1:{port}/'

    with monkeypatch.context() as patch:
        patch.setattr(sys, 'stdout', stream)
        patch.setattr(sys, 'stderr', TextIOWrapper(BytesIO(), encoding='cp1252'))
        patch.setattr(sys, 'argv', ['launcher', '--no-browser'])
        patch.setattr(launcher, 'launch', simulated_launch)
        launcher.main()
        stream.flush()
        assert 'Đã tạo bản sao trước nâng cấp.' in storage.getvalue().decode('utf-8')
