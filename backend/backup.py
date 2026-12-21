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

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError

from backend.database import ROOT, database_path
from backend.product_images import media_root, photo_path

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


def check_database(connection: sqlite3.Connection) -> str:
    connection.execute('PRAGMA trusted_schema = OFF')
    if connection.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError('Bản sao SQLite không vượt qua kiểm tra toàn vẹn.')
    revision = connection.execute('SELECT version_num FROM alembic_version').fetchone()
    if revision is None:
        raise ValueError('Bản sao thiếu phiên bản migration của June OMS.')
    if not connection.execute("SELECT 1 FROM shop_settings WHERE key = 'shop_name'").fetchone():
        raise ValueError('Bản sao thiếu cấu hình cửa hàng June OMS.')
    return revision[0]


def referenced_media(connection: sqlite3.Connection, root: Path) -> dict[str, Path]:
    if not connection.execute("SELECT 1 FROM sqlite_schema WHERE name = 'product_images'").fetchone():
        return {}
    paths = [photo_path(root, digest, thumbnail)
             for (digest,) in connection.execute('SELECT DISTINCT digest FROM product_images ORDER BY digest')
             for thumbnail in (False, True)]
    return {f'media/{path.name}': path for path in paths}


def create_backup(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix='.june-backup-') as directory:
        snapshot = Path(directory) / DATABASE_ENTRY
        archive = Path(directory) / 'backup.zip'
        with closing(read_only_database(source)) as live, closing(sqlite3.connect(snapshot)) as copy:
            live.backup(copy)
            revision = check_database(copy)
            media = referenced_media(copy, media_root(source))
            with copy:
                copy.execute('PRAGMA secure_delete = ON')
                if copy.execute("SELECT 1 FROM sqlite_schema WHERE name = 'admin_sessions'").fetchone():
                    copy.execute('DELETE FROM admin_sessions')

        files = {DATABASE_ENTRY: snapshot} | media
        manifest = {'version': 2, 'schema_revision': revision, 'created_at': datetime.now(UTC).isoformat(),
                    'files': {name: checksum(path) for name, path in files.items()}}
        with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as backup:
            backup.writestr(MANIFEST_ENTRY, json.dumps(manifest))
            for name, path in files.items():
                backup.write(path, name)
        os.link(archive, destination)


def restore_backup(archive: Path, destination: Path) -> None:
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix='.june-restore-') as directory:
        stage = Path(directory)
        snapshot = stage / DATABASE_ENTRY
        media = {}
        with ZipFile(archive) as backup:
            names = backup.namelist()
            if len(set(names)) != len(names) or not {MANIFEST_ENTRY, DATABASE_ENTRY}.issubset(names):
                raise ValueError('Gói sao lưu không đúng định dạng June OMS.')
            manifest = json.loads(backup.read(MANIFEST_ENTRY))
            if not isinstance(manifest, dict) or manifest.get('version') not in (1, 2):
                raise ValueError('Phiên bản gói sao lưu chưa được hỗ trợ.')
            files = manifest.get('files') if manifest['version'] == 2 else {DATABASE_ENTRY: manifest.get('sha256')}
            if not isinstance(files, dict) or set(names) != {MANIFEST_ENTRY, *files}:
                raise ValueError('Danh sách tệp không khớp manifest.')
            unpack_file(backup, DATABASE_ENTRY, snapshot, files.get(DATABASE_ENTRY))
            with closing(read_only_database(snapshot)) as connection:
                revision = check_database(connection)
                migrations = ScriptDirectory.from_config(Config(str(ROOT / 'backend' / 'alembic.ini')))
                try:
                    migrations.get_revision(revision)
                except CommandError as error:
                    raise ValueError('Phiên bản cơ sở dữ liệu cần bản June OMS tương thích.') from error
                if manifest['version'] == 2:
                    if revision != manifest.get('schema_revision'):
                        raise ValueError('Phiên bản migration của SQLite không khớp manifest.')
                    media = referenced_media(connection, stage)
                    if set(files) != {DATABASE_ENTRY, *media}:
                        raise ValueError('Gói sao lưu thiếu ảnh hoặc chứa ảnh không thuộc SQLite.')
            for name, path in media.items():
                unpack_file(backup, name, path, files[name])
        publish_restore(snapshot, destination, list(media.values()))


def unpack_file(backup: ZipFile, name: str, destination: Path, expected: str) -> None:
    with backup.open(name) as saved, destination.open('xb') as output:
        shutil.copyfileobj(saved, output)
    if checksum(destination) != expected:
        raise ValueError('Tệp sao lưu không khớp mã kiểm tra trong manifest.')


def publish_restore(snapshot: Path, destination: Path, media: list[Path]) -> None:
    if not media:
        os.link(snapshot, destination)
        return
    folder = media_root(destination)
    folder.mkdir()
    installed = []
    try:
        for photo in media:
            target = folder / photo.name
            os.link(photo, target)
            installed.append(target)
        os.link(snapshot, destination)
    except OSError:
        for path in installed:
            path.unlink()
        folder.rmdir()
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description='Sao lưu và phục hồi dữ liệu và ảnh của June OMS.')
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
