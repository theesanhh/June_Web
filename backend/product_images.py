import hashlib
import io
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.auth import AdminDatabase, NO_CACHE
from backend.catalog import find_product
from backend.image_fingerprints import visual_fingerprint

router = APIRouter(prefix='/api/products/{product_id}/images', tags=['catalog'])
MAX_UPLOAD = 12 * 1024 * 1024
MAX_PIXELS = 32_000_000


def media_root(db_path: Path) -> Path:
    return db_path.with_name(f'{db_path.stem}-media')


def photo_path(root: Path, digest: str, thumbnail: bool) -> Path:
    if len(digest) != 64 or any(char not in '0123456789abcdef' for char in digest):
        raise ValueError('Invalid product image digest')
    return root / f"{digest}{'-thumb' if thumbnail else ''}.webp"


def encode(image: Image.Image, quality: int) -> bytes:
    with io.BytesIO() as buffer:
        image.save(buffer, format='WEBP', quality=quality)
        return buffer.getvalue()


def normalize_image(content: bytes) -> tuple[bytes, bytes, int, int]:
    try:
        with Image.open(io.BytesIO(content), formats=('JPEG', 'PNG', 'WEBP')) as original:
            if original.width * original.height > MAX_PIXELS or getattr(original, 'is_animated', False):
                raise HTTPException(status_code=422, detail='Chọn ảnh tĩnh có tối đa 32 triệu điểm ảnh.')
            image = ImageOps.exif_transpose(original).convert('RGBA' if original.has_transparency_data else 'RGB')
            image.thumbnail((1920, 1920))
            large = encode(image, quality=87)
            width, height = image.size
            image.thumbnail((360, 360))
            return large, encode(image, quality=82), width, height
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as error:
        raise HTTPException(status_code=422, detail='Chọn ảnh JPEG, PNG hoặc WebP hợp lệ.') from error


def write_photo(path: Path, content: bytes) -> None:
    if path.is_file():
        return
    with NamedTemporaryFile(dir=path.parent, prefix='.image-', delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
            file.close()
            os.link(temporary, path)
        except FileExistsError:
            pass
        finally:
            file.close()
            temporary.unlink(missing_ok=True)


def store_image(engine: Engine, root: Path, product_id: int, content: bytes) -> dict:
    normal, thumb, width, height = normalize_image(content)
    digest = hashlib.sha256(normal).hexdigest()
    with engine.begin() as conn:
        find_product(conn, product_id)
        root.mkdir(parents=True, exist_ok=True)
        write_photo(photo_path(root, digest, False), normal)
        write_photo(photo_path(root, digest, True), thumb)
        conn.execute(text('''
            INSERT INTO product_images (product_id, digest, width, height, created_at, visual_fingerprint)
            VALUES (:product, :digest, :width, :height, :time, :fingerprint)
            ON CONFLICT(product_id, digest) DO UPDATE SET visual_fingerprint = excluded.visual_fingerprint
        '''), {'product': product_id, 'digest': digest, 'width': width, 'height': height, 'time': int(time.time()),
               'fingerprint': visual_fingerprint(normal)})
        return dict(conn.execute(text('''
            SELECT id, width, height FROM product_images WHERE product_id = :product AND digest = :digest
        '''), {'product': product_id, 'digest': digest}).mappings().one())


@router.get('')
def list_images(product_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        find_product(conn, product_id)
        return conn.execute(text('SELECT id, width, height FROM product_images WHERE product_id = :id ORDER BY id'),
                            {'id': product_id}).mappings().all()


async def image_body(request: Request) -> bytes:
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(status_code=413, detail='Ảnh sản phẩm phải dưới 12 MB.')
        content.extend(chunk)
    return bytes(content)


@router.post('', status_code=201)
async def upload_image(product_id: int, request: Request, engine: AdminDatabase):
    content = await image_body(request)
    root = media_root(request.app.state.db_path)
    try:
        return await run_in_threadpool(store_image, engine, root, product_id, content)
    except OSError as error:
        raise HTTPException(status_code=503, detail='Không thể lưu ảnh vào thư mục dữ liệu local.') from error


@router.get('/{image_id}')
def get_image(product_id: int, image_id: int, request: Request, engine: AdminDatabase, thumbnail: bool = False):
    with engine.connect() as conn:
        digest = conn.execute(text('SELECT digest FROM product_images WHERE product_id = :product AND id = :image'),
                              {'product': product_id, 'image': image_id}).scalar_one_or_none()
    if digest is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy ảnh sản phẩm.')
    path = photo_path(media_root(request.app.state.db_path), digest, thumbnail)
    if not path.is_file():
        raise HTTPException(status_code=404, detail='Tệp ảnh không còn trong thư mục dữ liệu.')
    return FileResponse(path, media_type='image/webp', headers=NO_CACHE)
