import hashlib
import json
import re
import time
from typing import Annotated, BinaryIO

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from backend.auth import AuthDatabase, require_admin
from backend.customers import record_change
from backend.excel_import_preview import excel_upload
from backend.historical_excel_rows import HistoryMapping, read_history

router = APIRouter(prefix='/api/import/history', tags=['import'], dependencies=[Depends(require_admin)])


def parse_mapping(value: str) -> HistoryMapping:
    try:
        return HistoryMapping.model_validate_json(value)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail='Kiểm tra sheet, dòng đầu và các cột đã ánh xạ.') from error


def classify_rows(conn: Connection, rows: list[dict], file_hash: str, sheet: str) -> None:
    existing = set(conn.execute(text('''
        SELECT source_row FROM archived_orders WHERE source_sha256 = :sha AND source_sheet = :sheet
    '''), {'sha': file_hash, 'sheet': sheet}).scalars())
    fingerprints = set(conn.execute(text('''
        SELECT DISTINCT fingerprint FROM archived_orders WHERE source_sha256 != :sha
        AND fingerprint IN (SELECT value FROM json_each(:hashes))
    '''), {'sha': file_hash, 'hashes': json.dumps([row['fingerprint'] for row in rows])}).scalars())
    for row in rows:
        if row['source_row'] in existing:
            row['state'] = 'existing'
        elif row['fingerprint'] in fingerprints:
            row['state'] = 'possible_duplicate'
        else:
            row['state'] = 'ready'


def history_customer(conn: Connection, row: dict, cache: dict[str, int]) -> int | None:
    instagram = row['instagram'].strip().removeprefix('@').lower()
    if not re.fullmatch(r'[a-z0-9._]{1,30}', instagram):
        return None
    if instagram in cache:
        return cache[instagram]
    customer = conn.execute(text('SELECT id FROM customers WHERE instagram = :instagram'), {'instagram': instagram}).scalar_one_or_none()
    if customer is None:
        name = row['customer_name']
        customer = conn.execute(text('''
            INSERT INTO customers (name, search_name, instagram, notes) VALUES (:name, :search_name, :instagram, '')
        '''), {'name': name, 'search_name': name.casefold(), 'instagram': instagram}).lastrowid
        record_change(conn, customer, 'profile_created', {'id': customer, 'name': name, 'instagram': instagram})
    cache[instagram] = customer
    return customer


def process_history(stream: BinaryIO, file_hash: str, mapping: HistoryMapping, engine: Engine, reviewed: str | None = None) -> dict:
    fingerprint = hashlib.sha256((file_hash + '\n' + mapping.model_dump_json()).encode('utf-8')).hexdigest()
    if reviewed is not None and reviewed != fingerprint:
        raise HTTPException(status_code=409, detail='Tệp hoặc ánh xạ đã thay đổi. Hãy xem trước lại.')
    sheet, rows, errors = read_history(stream, mapping)
    if not rows and not errors:
        raise HTTPException(status_code=422, detail='Không có dòng dữ liệu trong phần sheet đã chọn.')
    for row in rows:
        values = {key: value for key, value in row.items() if key not in {'source_row', 'notes', 'source_status'}}
        row['fingerprint'] = hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    counts = {'ready': 0, 'existing': 0, 'possible_duplicate': 0}
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE' if reviewed is not None else 'BEGIN')
        classify_rows(conn, rows, file_hash, sheet)
        for row in rows:
            counts[row['state']] += 1
        if reviewed is not None and counts['ready']:
            write_archive(conn, rows, file_hash, sheet)
    return {'sheet': sheet, 'review_hash': fingerprint, 'counts': counts | {'invalid': len(errors)},
            'imported': counts['ready'] if reviewed is not None else 0,
            'rows': rows[:40], 'errors': errors[:100]}


def write_archive(conn: Connection, rows: list[dict], file_hash: str, sheet: str) -> None:
    result = conn.execute(text('''
        INSERT INTO historical_import_batches (source_sha256, source_sheet, imported_at) VALUES (:sha, :sheet, :time)
    '''), {'sha': file_hash, 'sheet': sheet, 'time': int(time.time())})
    batch_id = result.lastrowid
    cache: dict[str, int] = {}
    values = []
    for row in rows:
        if row['state'] != 'ready':
            continue
        customer_id = history_customer(conn, row, cache)
        product_id = conn.execute(text('SELECT id FROM products WHERE sku = :sku'), {'sku': row['sku'].upper()}).scalar_one_or_none() if row['sku'] else None
        values.append(row | {'sha': file_hash, 'sheet': sheet, 'batch': batch_id, 'customer_id': customer_id, 'product_id': product_id})
    conn.execute(text('''
        INSERT INTO archived_orders (batch_id, source_sha256, source_sheet, source_row, fingerprint, customer_id, product_id,
            customer_name, instagram, product_name, sku, quantity, unit_price, deposit, ordered_on, source_status, sale_class, address, recipient_phone, notes)
        VALUES (:batch, :sha, :sheet, :source_row, :fingerprint, :customer_id, :product_id,
            :customer_name, :instagram, :product_name, :sku, :quantity, :unit_price, :deposit, :ordered_on, :source_status, :sale_class, :address, :recipient_phone, :notes)
    '''), values)


@router.post('/preview')
async def preview_history(request: Request, engine: AuthDatabase, mapping: Annotated[str, Header(alias='X-June-Mapping')]):
    parsed = parse_mapping(mapping)
    async with excel_upload(request) as (stream, file_hash):
        return await run_in_threadpool(process_history, stream, file_hash, parsed, engine)


@router.post('/apply')
async def apply_history(request: Request, engine: AuthDatabase, mapping: Annotated[str, Header(alias='X-June-Mapping')],
                        review_hash: Annotated[str, Header(alias='X-June-Review-Hash')]):
    parsed = parse_mapping(mapping)
    async with excel_upload(request) as (stream, file_hash):
        return await run_in_threadpool(process_history, stream, file_hash, parsed, engine, review_hash)


@router.get('/orders')
def list_history(engine: AuthDatabase, q: Annotated[str, Query(max_length=200)] = '', offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT id, source_sheet, source_row, customer_name, instagram, product_name, sku, quantity,
                   unit_price, deposit, ordered_on, source_status, sale_class, address, recipient_phone, notes
            FROM archived_orders WHERE :term = '' OR instr(lower(product_name), lower(:term)) > 0
              OR instr(lower(customer_name), lower(:term)) > 0 OR instr(lower(instagram), lower(:term)) > 0
              OR instr(lower(sku), lower(:term)) > 0
            ORDER BY ordered_on DESC, id DESC LIMIT 51 OFFSET :offset
        '''), {'term': q.strip(), 'offset': offset}).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}
