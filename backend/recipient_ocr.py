import os
import shutil
import subprocess
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from PIL import Image

from backend.auth import require_admin
from backend.product_images import image_body, normalize_image
from backend.recipient_text import ClipboardText, extract_recipient

router = APIRouter(prefix='/api/customers', tags=['customers'], dependencies=[Depends(require_admin)])


def find_tesseract() -> str | None:
    configured = os.environ.get('JUNE_TESSERACT')
    if configured:
        path = Path(configured)
        return str(path) if path.is_absolute() and path.is_file() else None
    installed = shutil.which('tesseract')
    if installed:
        return installed
    windows_path = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Tesseract-OCR' / 'tesseract.exe'
    return str(windows_path) if os.name == 'nt' and windows_path.is_file() else None


def read_recipient_image(content: bytes) -> dict:
    executable = find_tesseract()
    if executable is None:
        raise HTTPException(status_code=503, detail='OCR cần Tesseract và dữ liệu tiếng Việt trên máy này.')
    image_bytes, _, _, _ = normalize_image(content)
    with Image.open(BytesIO(image_bytes)) as image, BytesIO() as png:
        pixels = image.convert('RGBA')
        background = Image.new('RGBA', pixels.size, 'white')
        background.alpha_composite(pixels)
        background.convert('RGB').save(png, 'PNG')
        command = [executable, 'stdin', 'stdout', '-l', 'vie+eng', '--oem', '1', '--psm', '6']
        model_dir = os.environ.get('JUNE_TESSDATA')
        if model_dir:
            command.extend(['--tessdata-dir', model_dir])
        try:
            output = subprocess.run(command, input=png.getvalue(), capture_output=True, timeout=30, check=True,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired as error:
            raise HTTPException(status_code=503, detail='OCR hết thời gian xử lý. Hãy thử ảnh rõ hoặc vùng nhỏ hơn.') from error
        except (OSError, subprocess.CalledProcessError) as error:
            raise HTTPException(status_code=503, detail='Không thể chạy OCR. Kiểm tra Tesseract và các model vie, eng.') from error
    raw = output.stdout.decode('utf-8', errors='replace').strip()[:4000]
    if not raw:
        raise HTTPException(status_code=422, detail='Không tìm thấy chữ trong ảnh.')
    return extract_recipient(ClipboardText(text=raw)) | {'text': raw}


@router.post('/recipient-image')
async def extract_recipient_image(request: Request):
    return await run_in_threadpool(read_recipient_image, await image_body(request))
