import logging
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from backend.auth import NO_CACHE, require_admin
from backend.backup import backup_filename, create_backup

router = APIRouter(prefix='/api/backup', tags=['backup'], dependencies=[Depends(require_admin)])
logger = logging.getLogger('uvicorn.error')


@router.get('')
def download_backup(request: Request) -> FileResponse:
    directory = TemporaryDirectory(prefix='june-download-')
    filename = backup_filename()
    archive = Path(directory.name) / filename
    try:
        create_backup(request.app.state.db_path, archive)
    except (OSError, ValueError, sqlite3.Error) as error:
        directory.cleanup()
        logger.warning('Local backup failed (%s).', type(error).__name__)
        raise HTTPException(status_code=503, detail='Không thể tạo bản sao lưu.', headers=NO_CACHE) from error
    return FileResponse(archive, filename=filename, media_type='application/zip', headers=NO_CACHE,
                        background=BackgroundTask(directory.cleanup))
