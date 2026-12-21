import hashlib
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.auth import AdminDatabase
from backend.image_fingerprints import visual_fingerprint, visual_similarity
from backend.product_images import image_body, media_root, normalize_image, photo_path

router = APIRouter(prefix='/api/products', tags=['catalog'])
MIN_SIMILARITY = 0.82


def find_matches(engine: Engine, media: Path, query: bytes, active_only: bool) -> list[dict]:
    normal, _, _, _ = normalize_image(query)
    digest = hashlib.sha256(normal).hexdigest()
    needle = visual_fingerprint(normal)
    with engine.connect() as conn:
        images = conn.execute(text('''
            SELECT i.id AS image_id, i.digest, i.visual_fingerprint, p.id, p.sku, p.name, p.sale_price, p.active
            FROM product_images i JOIN products p ON p.id = i.product_id
            WHERE NOT :active_only OR p.active = 1 ORDER BY i.id
        '''), {'active_only': active_only}).mappings().all()

    ranked: dict[int, dict] = {}
    new_fingerprints = []
    for image in images:
        exact = image['digest'] == digest
        fingerprint = image['visual_fingerprint']
        if fingerprint is None:
            try:
                fingerprint = visual_fingerprint(photo_path(media, image['digest'], False).read_bytes())
            except (OSError, ValueError):
                continue
            new_fingerprints.append({'id': image['image_id'], 'value': fingerprint})
        score = 1.0 if exact else visual_similarity(needle, fingerprint)
        previous = ranked.get(image['id'])
        if score >= MIN_SIMILARITY and (previous is None or (exact, score) > (previous['exact'], previous['score'])):
            ranked[image['id']] = {key: image[key] for key in ('id', 'image_id', 'sku', 'name', 'sale_price')}
            ranked[image['id']].update({'exact': exact, 'score': score})
    if new_fingerprints:
        with engine.begin() as conn:
            conn.execute(text('''
                UPDATE product_images SET visual_fingerprint = :value WHERE id = :id AND visual_fingerprint IS NULL
            '''), new_fingerprints)
    return sorted(ranked.values(), key=lambda result: (-result['exact'], -result['score'], result['id']))[:20]


@router.post('/image-search')
async def search_products(request: Request, engine: AdminDatabase, active_only: bool = False):
    content = await image_body(request)
    return await run_in_threadpool(find_matches, engine, media_root(request.app.state.db_path), content, active_only)
