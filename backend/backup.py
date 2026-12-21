import argparse
import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from backend.database import database_path

DATABASE_ENTRY = 'june.sqlite3'
MANIFEST_ENTRY = 'manifest.json'


def backup_filename() -> str:
    timestamp = datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')
    return f'june-{timestamp}-{uuid4().hex[:8]}.zip'


def read_only_database(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True)


def checksum(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_database(connection: sqlite3.Connection) -> None:
    connection.execute('PRAGMA trusted_schema = OFF')
    if connection.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError('Bản sao SQLite không vượt qua kiểm tra toàn vẹn.')
    if not connection.execute('SELECT 1 FROM alembic_version LIMIT 1').fetchone():
        raise ValueError('Bản sao thiếu phiên bản migration của June OMS.')
    if not connection.execute("SELECT 1 FROM shop_settings WHERE key = 'shop_name'").fetchone():
        raise ValueError('Bản sao thiếu cấu hình cửa hàng June OMS.')


def create_backup(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix='.june-backup-') as directory:
        snapshot = Path(directory) / DATABASE_ENTRY
        archive = Path(directory) / 'backup.zip'
        with closing(read_only_database(source)) as live, closing(sqlite3.connect(snapshot)) as copy:
            live.backup(copy)
            check_database(copy)
            with copy:
                copy.execute('PRAGMA secure_delete = ON')
                if copy.execute("SELECT 1 FROM sqlite_schema WHERE name = 'admin_sessions'").fetchone():
                    copy.execute('DELETE FROM admin_sessions')

        manifest = {'version': 1, 'sha256': checksum(snapshot), 'created_at': datetime.now(UTC).isoformat()}
        with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as backup:
            backup.writestr(MANIFEST_ENTRY, json.dumps(manifest))
            backup.write(snapshot, DATABASE_ENTRY)
        os.link(archive, destination)


def restore_backup(archive: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix='.june-restore-') as directory:
        snapshot = Path(directory) / DATABASE_ENTRY
        with ZipFile(archive) as backup:
            if sorted(backup.namelist()) != sorted([MANIFEST_ENTRY, DATABASE_ENTRY]):
                raise ValueError('Gói sao lưu không đúng định dạng June OMS.')
            manifest = json.loads(backup.read(MANIFEST_ENTRY))
            if not isinstance(manifest, dict) or manifest.get('version') != 1:
                raise ValueError('Phiên bản gói sao lưu chưa được hỗ trợ.')
            with backup.open(DATABASE_ENTRY) as saved, snapshot.open('xb') as output:
                shutil.copyfileobj(saved, output)
        if checksum(snapshot) != manifest.get('sha256'):
            raise ValueError('Tệp SQLite không khớp mã kiểm tra trong manifest.')
        with closing(read_only_database(snapshot)) as connection:
            check_database(connection)
        os.link(snapshot, destination)


def main() -> None:
    parser = argparse.ArgumentParser(description='Sao lưu và phục hồi SQLite của June OMS.')
    actions = parser.add_subparsers(dest='action', required=True)
    create = actions.add_parser('create')
    create.add_argument('--output', type=Path)
    restore = actions.add_parser('restore')
    restore.add_argument('archive', type=Path)
    restore.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    database = database_path()
    try:
        if args.action == 'create':
            output = args.output or database.parent / 'backups' / backup_filename()
            create_backup(database, output)
        else:
            output = args.output
            restore_backup(args.archive, output)
    except FileExistsError:
        parser.exit(1, 'Tệp đích đã tồn tại. Hãy chọn đường dẫn mới.\n')
    except (OSError, ValueError, sqlite3.Error, BadZipFile) as error:
        parser.exit(1, f'Sao lưu hoặc phục hồi thất bại. {error}\n')
    print(output.resolve())


if __name__ == '__main__':
    main()
