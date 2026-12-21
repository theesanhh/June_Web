import asyncio
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from backend.backup import create_backup
from backend.orders import VIETNAM

logger = logging.getLogger('uvicorn.error')


def ensure_daily_backup(database: Path) -> Path | None:
    if not database.is_file():
        return None
    today = datetime.now(VIETNAM).date().isoformat()
    destination = database.parent / 'backups' / f'{database.stem}-daily-{today}.zip'
    if destination.is_file():
        return None
    try:
        create_backup(database, destination)
    except FileExistsError:
        # A second local process has already published today's archive.
        return None
    return destination


async def run_daily_backup(database: Path) -> None:
    while True:
        try:
            destination = await asyncio.to_thread(ensure_daily_backup, database)
            if destination is not None:
                logger.info('Created local automatic backup %s.', destination.name)
        except (OSError, ValueError, sqlite3.Error) as error:
            logger.warning('Automatic local backup failed (%s).', type(error).__name__)
        await asyncio.sleep(300)
