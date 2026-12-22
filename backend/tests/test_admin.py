import json
import sqlite3
import subprocess
import time
from contextlib import closing
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from PIL import Image
from sqlalchemy import text

from backend.auth import COOKIE_NAME, session_digest, set_admin_password
from backend.backup import restore_backup
from backend.database import ROOT, open_database
from backend.main import create_app
from backend import excel_import_preview, recipient_ocr

PASSWORD = 'test-password-only'
BASE_URL = 'http://127.0.0.1:8000'
SESSION = '/api/admin/session'


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = tmp_path / 'june.sqlite3'
    monkeypatch.setenv('JUNE_DB_PATH', str(db))
    config = Config(str(ROOT / 'backend' / 'alembic.ini'))
    command.upgrade(config, '0001_shop_settings')
    command.upgrade(config, 'head')
    with TestClient(create_app(db_path=db), base_url=BASE_URL) as session_client:
        yield session_client


def test_unconfigured_admin_and_invalid_origin(client: TestClient):
    assert client.get(SESSION).json() == {'configured': False, 'authenticated': False}
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 409
    assert client.post(SESSION, json={'password': PASSWORD}, headers={'Origin': 'https://other.example'}).status_code == 403
    assert client.get(SESSION, headers={'Host': 'other.example'}).status_code == 403


def test_login_logout_and_expiry(client: TestClient):
    engine = client.app.state.engine
    set_admin_password(engine, PASSWORD)
    with engine.connect() as conn:
        stored_hash = conn.execute(text('SELECT password_hash FROM admin_account')).scalar_one()
        assert PASSWORD not in stored_hash
    assert client.post(SESSION, json={'password': 'incorrect-password'}).status_code == 401

    response = client.post(SESSION, json={'password': PASSWORD}, headers={'Origin': BASE_URL})
    assert response.status_code == 200
    cookie = response.headers['set-cookie']
    assert 'httponly' in cookie.lower()
    assert 'samesite=strict' in cookie.lower()
    assert response.headers['cache-control'] == 'no-store'
    assert client.get(SESSION).json() == {'configured': True, 'authenticated': True}
    token = client.cookies.get(COOKIE_NAME)
    assert token is not None
    with engine.connect() as conn:
        assert conn.execute(text('SELECT token_hash FROM admin_sessions')).scalar_one() == session_digest(token)

    assert client.delete(SESSION, headers={'Origin': BASE_URL}).status_code == 204
    assert client.cookies.get(COOKIE_NAME) is None
    assert not client.get(SESSION, headers={'Cookie': f'{COOKIE_NAME}={token}'}).json()['authenticated']

    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    with engine.begin() as conn:
        conn.execute(text('UPDATE admin_sessions SET expires_at = :expiry'), {'expiry': int(time.time()) - 1})
    assert not client.get(SESSION).json()['authenticated']


def test_setting_new_password_revokes_active_sessions(client: TestClient):
    engine = client.app.state.engine
    new_password = 'á🙂' * 48
    set_admin_password(engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    set_admin_password(engine, new_password)
    assert not client.get(SESSION).json()['authenticated']
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 401
    assert client.post(SESSION, json={'password': new_password}).status_code == 200


def test_session_reports_unmigrated_database(tmp_path: Path):
    db = tmp_path / 'unmigrated.sqlite3'
    engine = open_database(db)
    with engine.connect() as conn:
        conn.execute(text('SELECT 1'))
    engine.dispose()
    with TestClient(create_app(db_path=db), base_url=BASE_URL) as client:
        assert client.get(SESSION).status_code == 503


def test_settings_require_an_active_session_and_save_vnd(client: TestClient):
    endpoint = '/api/settings'
    settings = {'shop_name': '  June Studio  ', 'high_value_set_threshold': 600_000}
    assert client.get(endpoint).status_code == 401
    assert client.put(endpoint, json=settings).status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    assert client.get(endpoint).json() == {'shop_name': 'June', 'high_value_set_threshold': None}
    assert client.put(endpoint, json={**settings, 'high_value_set_threshold': 1.5}).status_code == 422
    assert client.put(endpoint, json=settings).json() == {**settings, 'shop_name': 'June Studio'}
    assert client.get(endpoint).json()['high_value_set_threshold'] == 600_000
    assert client.get('/api/health').json()['shop_name'] == 'June Studio'
    assert client.put(endpoint, json={**settings, 'high_value_set_threshold': None}).status_code == 200
    assert client.get(endpoint).json()['high_value_set_threshold'] is None


def test_admin_backup_restore_preserves_data_and_excludes_sessions(client: TestClient, tmp_path: Path):
    endpoint = '/api/backup'
    assert client.get(endpoint).status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    response = client.get(endpoint)
    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/zip'
    assert response.headers['cache-control'] == 'no-store'
    assert client.get(SESSION).json()['authenticated']

    archive = tmp_path / 'backup.zip'
    archive.write_bytes(response.content)
    restored = tmp_path / 'restored.sqlite3'
    restore_backup(archive, restored)
    with pytest.raises(FileExistsError):
        restore_backup(archive, restored)
    with closing(sqlite3.connect(restored)) as connection:
        assert connection.execute('SELECT COUNT(*) FROM admin_sessions').fetchone() == (0,)
        assert connection.execute('SELECT COUNT(*) FROM admin_account').fetchone() == (1,)
        assert connection.execute("SELECT value FROM shop_settings WHERE key = 'shop_name'").fetchone() == ('June',)


def test_customer_phone_matching_and_address_history(client: TestClient):
    endpoint = '/api/customers'
    assert client.get(endpoint).status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    assert client.post(endpoint, json={}).status_code == 422
    buyer = {'name': 'Ánh Nguyễn', 'instagram': '@Anh.Test', 'buyer_phone': '0912 345 678'}
    response = client.post(endpoint, json=buyer)
    assert response.status_code == 201
    customer = response.json()
    path = f"{endpoint}/{customer['id']}"
    assert customer['instagram'] == 'anh.test'
    assert customer['buyer_phone'] == '+84912345678'
    assert client.get(endpoint, params={'q': 'ÁNH'}).json()['items'][0]['id'] == customer['id']
    assert client.get(endpoint, params={'q': '0912345678'}).json()['items'][0]['id'] == customer['id']
    assert client.post(endpoint, json={'instagram': 'anh.test'}).status_code == 409

    other = client.post(endpoint, json={'name': 'Khách mua hộ'}).json()
    other_path = f"{endpoint}/{other['id']}"
    address_input = {'recipient_name': 'Ánh', 'recipient_phone': '+84912345678', 'address': 'Địa chỉ cũ'}
    address_response = client.post(f'{other_path}/addresses', json=address_input)
    assert address_response.status_code == 201
    address = address_response.json()
    assert client.get(path).json()['phone_matches'] == []
    assert client.put(f"{path}/addresses/{address['id']}", json=address).status_code == 404
    address_path = f"{other_path}/addresses/{address['id']}"
    assert client.put(address_path, json={**address, 'address': 'Địa chỉ mới'}).status_code == 200
    assert client.put(address_path, json=address).status_code == 409
    detail = client.get(other_path).json()
    assert [event['snapshot']['address'] for event in detail['history'][:2]] == ['Địa chỉ mới', 'Địa chỉ cũ']
    assert client.put(other_path, json={**other, 'buyer_phone': '0912345678'}).status_code == 200
    assert client.put(other_path, json=other).status_code == 409
    assert client.get(path).json()['phone_matches'][0]['id'] == other['id']

    assert client.post(f'{path}/links', json={'linked_id': other['id']}).status_code == 204
    merged = client.get(path).json()
    assert merged['linked_profiles'][0]['id'] == other['id']
    assert merged['addresses'][0]['customer_id'] == other['id']
    assert merged['phone_matches'] == []
    assert client.get(endpoint, params={'q': 'mua hộ'}).json()['items'][0]['id'] == customer['id']
    assert client.post(f'{other_path}/links', json={'linked_id': customer['id']}).status_code == 409
    assert client.delete(f"{path}/links/{other['id']}").status_code == 204
    assert client.get(path).json()['addresses'] == []
    assert client.get(other_path).json()['addresses'][0]['address'] == 'Địa chỉ mới'


def test_catalog_price_history_profit_and_inactive_filter(client: TestClient):
    endpoint = '/api/products'
    assert client.get(endpoint).status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    values = {'sku': 'ao-01', 'name': 'Áo thử', 'sale_price': 150_000, 'purchase_estimate': 100_000}
    result = client.post(endpoint, json=values)
    assert result.status_code == 201
    product = result.json()
    assert product['sku'] == 'AO-01'
    assert product['estimated_profit'] is None
    assert client.get(endpoint, params={'q': 'ÁO'}).json()['items'][0]['id'] == product['id']
    assert client.post(endpoint, json=values).status_code == 409
    assert client.post(endpoint, json={**values, 'sale_price': -1}).status_code == 422
    path = f"{endpoint}/{product['id']}"
    result = client.put(path, json={**product, 'sale_price': 160_000, 'shipping_estimate': 10_000, 'active': False})
    assert result.status_code == 200
    assert result.json()['estimated_profit'] == 50_000
    assert client.put(path, json=product).status_code == 409
    assert [record['sale_price'] for record in client.get(path).json()['price_history']] == [160_000, 150_000]
    assert client.get(endpoint, params={'state': 'active'}).json()['items'] == []
    assert client.get(endpoint, params={'state': 'inactive'}).json()['items'][0]['id'] == product['id']


def test_variant_inherits_or_overrides_product_price(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    product = client.post('/api/products', json={'sku': 'dam-01', 'name': 'Đầm', 'sale_price': 500_000}).json()
    base = f"/api/products/{product['id']}"
    variants = f'{base}/variants'
    response = client.post(variants, json={'color': 'Tím', 'size': 'M'})
    assert response.status_code == 201
    variant = response.json()
    assert variant['sale_price'] is None and variant['effective_price'] == 500_000
    assert client.post(variants, json={'color': 'TÍM', 'size': 'm'}).status_code == 409
    assert client.put(base, json={**product, 'sale_price': 550_000}).status_code == 200
    assert client.get(variants).json()[0]['effective_price'] == 550_000
    path = f"{variants}/{variant['id']}"
    assert client.put(path, json={**variant, 'sale_price': 600_000}).json()['effective_price'] == 600_000
    assert client.put(path, json=variant).status_code == 409


def test_set_tracks_physical_units_and_freeship_units_separately(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    products = [client.post('/api/products', json={'sku': sku, 'name': sku, 'sale_price': 300_000}).json()
                for sku in ('SET-01', 'AO-01', 'QUAN-01')]
    product_set, shirt, pants = products
    variant = client.post(f"/api/products/{shirt['id']}/variants", json={'size': 'M'}).json()
    endpoint = f"/api/products/{product_set['id']}/set"
    first = {'product_id': shirt['id'], 'variant_id': variant['id'], 'quantity': 1}
    second = {'product_id': pants['id'], 'quantity': 1}
    values = {'supplier_mode': 'components', 'freeship_units': 1, 'components': [first, second]}
    assert client.get(endpoint).json() is None
    assert client.put(endpoint, json={**values, 'freeship_units': 3}).status_code == 422
    assert client.put(endpoint, json={**values, 'components': [first, {**second, 'variant_id': variant['id']}]}).status_code == 422
    result = client.put(endpoint, json=values)
    assert result.status_code == 200
    assert result.json()['freeship_units'] == 1
    assert sum(item['quantity'] for item in result.json()['components']) == 2
    assert client.get(endpoint).json()['components'][0]['size'] == 'M'
    assert client.put(endpoint, json=values).status_code == 409
    assert client.put(f"/api/products/{shirt['id']}/set", json=values).status_code == 409
    customer = client.post('/api/customers', json={'name': 'Đặt set'}).json()
    order = {'customer_id': customer['id'], 'items': [{'product_id': product_set['id'], 'quantity': 1, 'unit_price': 600_000}]}
    assert client.put('/api/settings', json={'shop_name': 'June', 'high_value_set_threshold': 600_000}).status_code == 200
    assert client.put('/api/orders/draft', json=order).json()['required_deposit'] == 300_000


def test_confirm_order_without_address_and_keep_quoted_price(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'instagram': 'preorder.test'}).json()
    product = client.post('/api/products', json={'sku': 'ITEM-01', 'name': 'Áo', 'sale_price': 180_000}).json()
    line = {'product_id': product['id'], 'quantity': 3, 'unit_price': 180_000, 'line_discount': 10_000}
    values = {'customer_id': customer['id'], 'items': [line], 'order_discount': 20_000}
    assert client.put('/api/orders/draft', json={**values, 'order_discount': 600_000}).status_code == 422
    draft_response = client.put('/api/orders/draft', json=values)
    assert draft_response.status_code == 200
    draft = draft_response.json()
    assert draft['status'] == 'draft' and draft['required_deposit'] == 150_000
    assert draft['total_amount'] == 510_000 and draft['received_deposit'] == 0
    assert client.put('/api/orders/draft', json=values).status_code == 409
    path = f"/api/orders/{draft['id']}"
    confirmation = {'version': draft['version'], 'received_deposit': 150_000}
    assert client.post(f'{path}/confirm', json=confirmation).json()['status'] == 'confirmed'
    assert client.post(f'{path}/confirm', json=confirmation).status_code == 409
    assert client.get('/api/orders/draft').json() is None
    assert client.put(f"/api/products/{product['id']}", json={**product, 'sale_price': 220_000}).status_code == 200
    confirmed = client.get(path).json()
    assert confirmed['items'][0]['unit_price'] == 180_000
    assert confirmed['received_deposit'] == 150_000
    assert client.get('/api/orders').json()['items'][0]['total_amount'] == 510_000

    deposit = {'request_id': str(uuid4()), 'amount': 25_000, 'received_on': '2026-01-10'}
    outcome = client.post(f'{path}/payments', json=deposit)
    assert outcome.status_code == 201 and outcome.json()['received_deposit'] == 175_000
    assert client.post(f'{path}/payments', json=deposit).json()['received_deposit'] == 175_000
    assert client.post(f'{path}/payments', json={**deposit, 'amount': 30_000}).status_code == 409
    assert len(client.get(path).json()['payments']) == 2
    refund_day = client.get('/api/finance/summary').json()['end']
    cancellation = {'version': outcome.json()['version'], 'reason': 'Khách đổi ý', 'disposition': 'refund', 'refunded_on': refund_day}
    assert client.post(f'{path}/cancel', json={**cancellation, 'disposition': 'forfeit', 'refunded_on': None}).status_code == 422
    result = client.post(f'{path}/cancel', json=cancellation)
    assert result.status_code == 200 and result.json()['status'] == 'cancelled'
    assert client.post(f'{path}/cancel', json=cancellation).status_code == 200
    assert client.get('/api/finance/summary').json()['refunds'] == 175_000
    assert client.get('/api/procurement/demand').json() == []


def test_purchase_only_counts_confirmed_demand_and_is_retry_safe(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    endpoint = '/api/procurement'
    customer = client.post('/api/customers', json={'name': 'Khách đặt hàng'}).json()
    product = client.post('/api/products', json={'sku': 'PO-01', 'name': 'Quần', 'sale_price': 200_000}).json()
    line = {'product_id': product['id'], 'quantity': 3, 'unit_price': 200_000}
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [line]}).json()
    assert client.get(f'{endpoint}/demand').json() == []
    assert client.post(f"/api/orders/{draft['id']}/confirm", json={
        'version': draft['version'], 'received_deposit': 150_000,
    }).status_code == 200
    demand = client.get(f'{endpoint}/demand').json()[0]
    assert (demand['required'], demand['placed'], demand['remaining']) == (3, 0, 3)
    allocation = {'order_item_id': demand['lines'][0]['order_item_id'], 'component_position': -1, 'quantity': 2}
    placement = {'request_id': str(uuid4()), 'allocations': [allocation]}
    result = client.post(f'{endpoint}/batches', json=placement)
    assert result.status_code == 201
    assert client.post(f'{endpoint}/batches', json=placement).json()['id'] == result.json()['id']
    assert client.post(f'{endpoint}/batches', json={**placement, 'request_id': str(uuid4())}).status_code == 409
    demand = client.get(f'{endpoint}/demand').json()[0]
    assert (demand['required'], demand['placed'], demand['remaining']) == (3, 2, 1)
    assert client.get(f'{endpoint}/batches').json()['items'][0]['quantity'] == 2

    receipts = f"{endpoint}/batches/{result.json()['id']}/receipts"
    target = client.get(receipts).json()['targets'][0]
    assert target['expected'] == 2 and target['remaining'] == 2
    received = {'order_item_id': target['order_item_id'], 'purchase_position': -1, 'received_position': -1,
                'good': 1, 'damaged': 0}
    receipt_data = {'request_id': str(uuid4()), 'parcel_code': 'CN-12', 'lines': [received]}
    created = client.post(receipts, json=receipt_data)
    assert created.status_code == 201
    assert client.post(receipts, json=receipt_data).json()['id'] == created.json()['id']
    assert client.post(receipts, json={**receipt_data, 'request_id': str(uuid4()),
                                      'lines': [{**received, 'good': 2}]}).status_code == 409
    assert client.post(receipts, json={**receipt_data, 'request_id': str(uuid4()),
                                      'lines': [{**received, 'good': 0, 'damaged': 1}]}).status_code == 201
    inspected = client.get(receipts).json()
    assert inspected['targets'][0]['good'] == 1 and inspected['targets'][0]['damaged'] == 1
    assert len(inspected['history']) == 2

    order_path = f"/api/orders/{draft['id']}"
    lot = {'request_id': str(uuid4()), 'product_id': product['id'], 'cancelled_order_id': draft['id'], 'source': 'cancelled',
           'condition': 'normal', 'quantity': 1, 'resale_price': 180_000, 'inspected': True}
    assert client.post('/api/inventory', json=lot).status_code == 409
    order_version = client.get(order_path).json()['version']
    assert client.post(f'{order_path}/cancel', json={'version': order_version, 'reason': 'Khách hủy sau khi đặt',
                                                    'disposition': 'forfeit'}).status_code == 200
    stock = client.post('/api/inventory', json=lot)
    assert stock.status_code == 201 and stock.json()['available'] == 1
    assert client.post('/api/inventory', json={**lot, 'request_id': str(uuid4()), 'quantity': 2}).status_code == 409
    assert client.post('/api/inventory', json={**lot, 'request_id': str(uuid4()), 'condition': 'damaged',
                                               'resale_price': None}).json()['available'] == 0
    assert client.post('/api/inventory', json={**lot, 'request_id': str(uuid4())}).status_code == 409


def test_shipping_quote_split_discount_and_ready_quantity(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách thử giao'}).json()
    product = client.post('/api/products', json={'sku': 'GIAO-01', 'name': 'Áo', 'sale_price': 170_000}).json()
    item_input = {'product_id': product['id'], 'quantity': 3, 'unit_price': 170_000}
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [item_input], 'order_discount': 180_000}).json()
    order_id = draft['id']
    assert client.post(f'/api/orders/{order_id}/confirm', json={'version': draft['version'], 'received_deposit': 150_000}).status_code == 200
    item = draft['items'][0]['id']
    assert client.get('/api/shipments/ready').json() == []
    batch = client.post('/api/procurement/batches', json={'request_id': str(uuid4()), 'allocations': [
        {'order_item_id': item, 'component_position': -1, 'quantity': 3},
    ]}).json()
    assert client.post(f"/api/procurement/batches/{batch['id']}/receipts", json={'request_id': str(uuid4()), 'lines': [
        {'order_item_id': item, 'purchase_position': -1, 'received_position': -1, 'good': 3},
    ]}).status_code == 201

    path = '/api/shipments'
    grouped = {'items': [{'order_item_id': item, 'quantity': 3}]}
    quote = client.post(f'{path}/quote', json=grouped).json()
    assert quote['freeship_eligible'] and quote['cod'] == 330_000
    partial = {'items': [{'order_item_id': item, 'quantity': 1}], 'deposit_applied': 30_000}
    assert client.post(f'{path}/quote', json=partial).status_code == 422
    partial['customer_requested_split'] = True
    quote = client.post(f'{path}/quote', json=partial).json()
    assert quote['shipping_fee'] == 18_000 and quote['cod'] == 0 and quote['excess_deposit'] == 12_000
    preparation = partial | {'request_id': str(uuid4()), 'expected_cod': 0, 'recipient_name': 'Người nhận',
                             'recipient_phone': '0912345678', 'address': 'Địa chỉ thử', 'service_pending': True}
    saved = client.post(path, json=preparation)
    assert saved.status_code == 201
    shipment_id = saved.json()['id']
    assert client.post(path, json=preparation).json()['id'] == shipment_id
    assert client.post(f'{path}/quote', json=grouped).status_code == 409
    quote = client.post(f'{path}/quote', json={'items': [{'order_item_id': item, 'quantity': 2}]}).json()
    assert quote['order_discount'] == 10_000 and quote['deposit_previously_applied']
    assert quote['shipping_fee'] == 18_000 and not quote['freeship_eligible']
    export_path = '/api/reports/shipments.xlsx'
    export_request = {'request_id': str(uuid4()), 'shipment_ids': [shipment_id]}
    assert client.post(export_path, json=export_request).status_code == 409
    assert client.post(f'{path}/{shipment_id}/pack').json()['status'] == 'packed'
    assert client.post(export_path, json=export_request).status_code == 409

    handover = {'carrier': 'Hãng thử', 'tracking_code': '00001'}
    assert client.post(f'{path}/{shipment_id}/dispatch', json=handover).status_code == 409
    assert client.post(f'{path}/{shipment_id}/service-completed').json()['service_pending'] is False
    exported = client.post(export_path, json=export_request)
    assert exported.status_code == 200
    with closing(load_workbook(BytesIO(exported.content), read_only=True)) as book:
        assert book['Lần giao nội bộ']['A2'].value == shipment_id
        assert book['Lần giao nội bộ']['C2'].value == '+84912345678'
    with closing(load_workbook(BytesIO(exported.content))) as book, BytesIO() as spreadsheet:
        book['Lần giao nội bộ']['F2'] = handover['carrier']
        book['Lần giao nội bộ']['G2'] = handover['tracking_code']
        book.save(spreadsheet)
        uploaded = spreadsheet.getvalue()
    tracking = '/api/import/tracking'
    tracking_preview = client.post(f'{tracking}/preview', content=uploaded)
    assert tracking_preview.status_code == 200 and tracking_preview.json()['ready'] == 1
    assert client.get(f'{path}/{shipment_id}').json()['tracking_code'] is None
    assert client.post(f'{tracking}/apply', content=uploaded, headers={'X-June-File-Hash': 'changed'}).status_code == 409
    headers = {'X-June-File-Hash': tracking_preview.json()['file_hash']}
    assert client.post(f'{tracking}/apply', content=uploaded, headers=headers).json()['updated'] == 1
    assert client.post(f'{tracking}/apply', content=uploaded, headers=headers).json()['updated'] == 0
    imported = client.get(f'{path}/{shipment_id}').json()
    assert imported['status'] == 'packed' and imported['tracking_code'] == '00001'
    assert client.post(f'{path}/{shipment_id}/dispatch', json={**handover, 'tracking_code': 'DIFFERENT'}).status_code == 409
    assert client.post(export_path, json=export_request).status_code == 200
    reexport = {**export_request, 'request_id': str(uuid4())}
    assert client.post(export_path, json=reexport).json()['detail']['code'] == 'reexport_required'
    assert client.post(export_path, json={**reexport, 'confirm_reexport': True}).status_code == 200
    assert client.post(f'{path}/{shipment_id}/dispatch', json=handover).json()['status'] == 'dispatched'
    assert client.post(f'{path}/{shipment_id}/delivered').json()['status'] == 'delivered'
    assert client.get(f'/api/orders/{order_id}').json()['status'] == 'confirmed'
    exemption_path = f"/api/customers/{customer['id']}/deposit-exemption"
    assert client.put(exemption_path, json={'enabled': True}).status_code == 409

    second = client.post(path, json={**preparation, 'request_id': str(uuid4()), 'expected_cod': quote['cod'],
                                    'items': [{'order_item_id': item, 'quantity': 2}],
                                    'deposit_applied': 0, 'service_pending': False}).json()
    second_path = f"{path}/{second['id']}"
    assert client.post(f'{second_path}/dispatch', json=handover).status_code == 409
    assert client.post(f'{second_path}/pack').status_code == 200
    assert client.post(f'{second_path}/dispatch', json=handover).status_code == 409
    assert client.post(f'{second_path}/dispatch', json={**handover, 'tracking_code': 'TRACK-02'}).status_code == 200
    assert client.post(f'{second_path}/delivered').json()['status'] == 'delivered'
    assert client.get(f'/api/orders/{order_id}').json()['status'] == 'completed'

    before = client.get('/api/finance/summary').json()
    assert before['merchandise_revenue'] == 330_000
    assert before['cash_in'] == 150_000 and before['pending_cod'] == 348_000
    assert [item['id'] for item in client.get('/api/finance/cod/outstanding').json()] == [second['id']]
    settle = '/api/finance/cod/settlements'
    payout = {'shipment_ids': [second['id']], 'received': 340_000, 'received_on': before['end'], 'request_id': str(uuid4())}
    assert client.post(settle, json=payout).status_code == 422
    result = client.post(settle, json={**payout, 'confirm_difference': True})
    assert result.status_code == 201 and result.json()['difference'] == -8_000
    assert client.post(settle, json={**payout, 'confirm_difference': True}).json()['id'] == result.json()['id']
    assert client.post(settle, json={**payout, 'request_id': str(uuid4()), 'confirm_difference': True}).status_code == 409
    after = client.get('/api/finance/summary').json()
    assert after['merchandise_revenue'] == 330_000 and after['cash_in'] == 490_000 and after['pending_cod'] == 0
    assert after['revenue_by_class'] == {'normal': 330_000, 'sale': 0, 'unclassified': 0}
    report = client.get('/api/reports/finance.xlsx', params={'start': after['start'], 'end': after['end']})
    assert report.status_code == 200
    with closing(load_workbook(BytesIO(report.content), read_only=True)) as book:
        rows = list(book['Kỳ báo cáo'].values)
        assert rows == [('Từ ngày', 'Đến ngày', 'Tiền tệ'), (after['start'], after['end'], 'VND')]
        amounts = dict(book['Tài chính'].values)
        assert amounts['Doanh thu hàng thường'] == 330_000
        assert amounts['COD hãng đã chuyển'] == 340_000
        assert amounts['Tổng tiền vào được ghi nhận'] == 490_000
        assert amounts['COD còn chờ đối soát tại thời điểm xuất'] == 0
    total = client.get('/api/dashboard').json()
    assert total['work']['delivered'] == 2 and total['money']['merchandise_revenue'] == 330_000
    assert total['products'][0]['units'] == 3 and total['customers'][0]['id'] == customer['id']
    assert client.put(exemption_path, json={'enabled': True}).json()['active'] is True
    exempt_order = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [item_input]}).json()
    assert exempt_order['required_deposit'] == 0
    with client.app.state.engine.begin() as conn:
        conn.execute(text("UPDATE deposit_exemptions SET expires_on = '2020-01-01'"))
    assert client.get(f"/api/customers/{customer['id']}").json()['deposit_exemption']['active'] is False
    assert client.post(f"/api/orders/{exempt_order['id']}/confirm", json={
        'version': exempt_order['version'], 'received_deposit': 0,
    }).json()['required_deposit'] == 150_000
    assert client.delete(SESSION).status_code == 204
    assert client.get('/api/dashboard').status_code == 401


def test_inspected_stock_reduces_procurement_and_prevents_overallocation(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách lấy hàng kho'}).json()
    product = client.post('/api/products', json={'sku': 'KHO-01', 'name': 'Khăn', 'sale_price': 100_000}).json()
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [
        {'product_id': product['id'], 'quantity': 2, 'unit_price': 100_000},
    ]}).json()
    assert client.post(f"/api/orders/{draft['id']}/confirm", json={'version': draft['version'], 'received_deposit': 0}).status_code == 200
    payload = {'request_id': str(uuid4()), 'product_id': product['id'], 'quantity': 1,
               'source': 'surplus', 'condition': 'normal', 'resale_price': 90_000, 'inspected': True}
    assert client.post('/api/inventory', json={**payload, 'inspected': False}).status_code == 422
    response = client.post('/api/inventory', json=payload)
    assert response.status_code == 201 and response.json()['available'] == 1
    lot_id = response.json()['id']
    assert client.post('/api/inventory', json=payload).json()['id'] == lot_id
    assert client.post('/api/inventory', json={**payload, 'request_id': str(uuid4()), 'condition': 'damaged',
                                               'resale_price': None}).json()['available'] == 0
    path = f'/api/inventory/{lot_id}'
    line_id = client.get(f'{path}/candidates').json()[0]['id']
    reserve = {'request_id': str(uuid4()), 'order_item_id': line_id, 'quantity': 1}
    assert client.post(f'{path}/reserve', json=reserve).json()['available'] == 0
    assert client.post(f'{path}/reserve', json=reserve).status_code == 200
    assert client.post(f'{path}/reserve', json={**reserve, 'request_id': str(uuid4())}).status_code == 409
    report = client.get('/api/reports/inventory.xlsx')
    assert report.status_code == 200
    with closing(load_workbook(BytesIO(report.content), read_only=True)) as book:
        headers, damaged, reserved = list(book['Lô hàng'].values)
        read_lot = dict(zip(headers, damaged))
        assert (read_lot['Tình trạng'], read_lot['Chưa phân bổ'], read_lot['Có thể bán']) == ('Hỏng', 1, 0)
        read_lot = dict(zip(headers, reserved))
        assert (read_lot['Mã lô'], read_lot['Số lượng nhập'], read_lot['Có thể bán']) == (lot_id, 1, 0)
    demand = client.get('/api/procurement/demand').json()[0]
    assert demand['stock'] == demand['remaining'] == 1
    assert client.get('/api/shipments/ready').json()[0]['ready'] == 1
    order_path = f"/api/orders/{draft['id']}"
    version = client.get(order_path).json()['version']
    assert client.post(f'{order_path}/cancel', json={'version': version, 'reason': 'Không còn nhu cầu',
                                                    'disposition': 'held_outside'}).status_code == 200
    assert next(item for item in client.get('/api/inventory').json()['items'] if item['id'] == lot_id)['available'] == 1
    assert client.get('/api/shipments/ready').json() == []


def test_draft_trash_restore_and_retention(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách lưu nháp'}).json()
    values = {'customer_id': customer['id'], 'items': [], 'notes': 'Bản nháp A'}
    draft = client.put('/api/orders/draft', json=values).json()
    draft_id = draft['id']
    trash = f'/api/orders/trash/{draft_id}/restore'
    assert client.delete(f"/api/orders/{draft_id}/draft?version={draft['version']}").status_code == 200
    assert client.get(f'/api/orders/{draft_id}').status_code == 404
    assert client.get('/api/orders/trash').json()[0]['id'] == draft_id
    assert client.get('/api/orders/draft').json() is None
    second = client.put('/api/orders/draft', json=values).json()
    assert client.post(trash).status_code == 409
    assert client.delete(f"/api/orders/{second['id']}/draft?version={second['version']}").status_code == 200
    restored = client.post(trash).json()
    assert restored['id'] == draft_id and restored['notes'] == 'Bản nháp A'
    assert client.delete(f"/api/orders/{draft_id}/draft?version={restored['version']}").status_code == 200
    with client.app.state.engine.begin() as conn:
        conn.execute(text('UPDATE orders SET trashed_at = :expired'), {'expired': int(time.time()) - 31 * 86400})
    assert client.get('/api/orders/trash').json() == []
    assert client.post(trash).status_code == 404
    third = client.put('/api/orders/draft', json=values).json()
    assert third['id'] > second['id']
    with client.app.state.engine.connect() as conn:
        assert conn.execute(text('SELECT COUNT(*) FROM orders')).scalar_one() == 1


def test_product_images_are_normalized_deduplicated_and_private(client: TestClient, tmp_path: Path):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    product = client.post('/api/products', json={'sku': 'IMG-01', 'name': 'Ảnh thử', 'sale_price': 100_000}).json()
    endpoint = f"/api/products/{product['id']}/images"
    assert client.post(endpoint, content=b'not an image').status_code == 422
    with BytesIO() as sample:
        Image.new('RGB', (640, 480), 'purple').save(sample, 'PNG')
        content = sample.getvalue()
    response = client.post(endpoint, content=content, headers={'Content-Type': 'image/png'})
    assert response.status_code == 201
    photo = response.json()
    assert photo['width'] == 640 and photo['height'] == 480
    assert client.post(endpoint, content=content).json()['id'] == photo['id']
    assert len(client.get(endpoint).json()) == 1
    matches = client.post('/api/products/image-search?active_only=true', content=content).json()
    assert len(matches) == 1 and matches[0]['id'] == product['id'] and matches[0]['exact']
    assert client.put(f"/api/products/{product['id']}", json={**product, 'active': False}).status_code == 200
    assert client.post('/api/products/image-search?active_only=true', content=content).json() == []
    path = f"{endpoint}/{photo['id']}?thumbnail=true"
    image = client.get(path)
    assert image.status_code == 200 and image.headers['Content-Type'] == 'image/webp'
    with Image.open(BytesIO(image.content)) as thumbnail:
        assert thumbnail.size == (360, 270)
    backup = client.get('/api/backup')
    assert backup.status_code == 200
    archive = tmp_path / 'photos.zip'
    archive.write_bytes(backup.content)
    restored = tmp_path / 'product-photo-restore.sqlite3'
    restore_backup(archive, restored)
    with TestClient(create_app(db_path=restored), base_url=BASE_URL) as restored_client:
        assert restored_client.post(SESSION, json={'password': PASSWORD}).status_code == 200
        assert restored_client.get(path).content == image.content
    assert client.delete(SESSION).status_code == 204
    assert client.get(path).status_code == 401


def test_recipient_text_suggests_fields_without_writing_customer_data(client: TestClient):
    endpoint = '/api/customers/recipient-text'
    raw = {'text': 'Người nhận: Mai\nSĐT: 0912 345 678\nĐịa chỉ: 12 Nguyễn Trãi\nPhường Bến Thành, TP. HCM'}
    assert client.post(endpoint, json=raw).status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    result = client.post(endpoint, json=raw)
    assert result.status_code == 200
    assert result.json()['recipient_phone'] == '+84912345678'
    assert result.json()['recipient_name'] == 'Mai'
    assert result.json()['address'] == '12 Nguyễn Trãi\nPhường Bến Thành, TP. HCM'
    assert client.get('/api/customers').json()['items'] == []
    result = client.post(endpoint, json={'text': 'SĐT: 0912345678 / 0987654321'}).json()
    assert result['recipient_phone'] is None and len(result['phone_candidates']) == 2


def test_excel_export_requires_admin_and_treats_notes_as_text(client: TestClient):
    path = '/api/reports/orders.xlsx'
    assert client.get(path).status_code == 401
    assert client.get('/api/reports/catalog.xlsx').status_code == 401
    assert client.get('/api/reports/finance.xlsx').status_code == 401
    assert client.get('/api/reports/inventory.xlsx').status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Excel thử'}).json()
    assert client.get('/api/reports/finance.xlsx', params={'start': '2025-04-02', 'end': '2025-04-01'}).status_code == 422
    assert client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [], 'notes': '=1+1'}).status_code == 200
    filtered = client.get(path, params={'status': 'confirmed'})
    assert filtered.status_code == 200
    with closing(load_workbook(BytesIO(filtered.content), read_only=True)) as book:
        assert len(list(book['Đơn hàng'].rows)) == 1
    response = client.get(path, params={'status': 'draft'})
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert 'attachment' in response.headers['content-disposition']
    with closing(load_workbook(BytesIO(response.content), read_only=True)) as book:
        assert book.sheetnames == ['Đơn hàng', 'Dòng hàng']
        assert book['Đơn hàng']['H2'].value == '=1+1'
        assert book['Đơn hàng']['H2'].data_type == 's'


def test_excel_import_preview_is_read_only_and_limits_formula_content(client: TestClient):
    endpoint = '/api/import/preview'
    assert client.post(endpoint, content=b'not-a-workbook').status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    assert client.post(endpoint, content=b'not-a-workbook').status_code == 422
    book = Workbook()
    book.active.title = 'Hàng thường'
    book.active.append(['Instagram', 'Tiền cọc', 'Tiền hàng'])
    book.active.append(['test.preview', None, '=2+2'])
    book.create_sheet('Hàng sale')
    with BytesIO() as buffer:
        book.save(buffer)
        result = client.post(endpoint, content=buffer.getvalue())
    assert result.status_code == 200
    assert result.json()['sheet_count'] == 2
    assert result.json()['sheets'][0]['preview'][1] == ['test.preview', None, '[Công thức]']
    assert client.get('/api/orders').json()['items'] == []


def test_recipient_image_reports_missing_engine_and_reviews_ocr_output(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    endpoint = '/api/customers/recipient-image'
    assert client.post(endpoint, content=b'').status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    monkeypatch.setattr(recipient_ocr, 'find_tesseract', lambda: None)
    assert client.post(endpoint, content=b'').status_code == 503
    monkeypatch.setattr(recipient_ocr, 'find_tesseract', lambda: 'tesseract-test')

    def simulated_ocr(command, *, input, **options):
        assert command[:3] == ['tesseract-test', 'stdin', 'stdout']
        assert '-l' in command and 'vie+eng' in command and options['timeout'] == 30
        assert input.startswith(b'\x89PNG\r\n\x1a\n')
        return subprocess.CompletedProcess(command, 0, 'Người nhận: Hạnh\nSĐT: 0912345678\nĐịa chỉ: 12 Nguyễn Trãi'.encode())

    monkeypatch.setattr(recipient_ocr.subprocess, 'run', simulated_ocr)
    with BytesIO() as image:
        Image.new('RGB', (200, 100), 'white').save(image, 'PNG')
        response = client.post(endpoint, content=image.getvalue())
    assert response.status_code == 200
    assert response.json()['recipient_name'] == 'Hạnh'
    assert response.json()['recipient_phone'] == '+84912345678'
    assert client.get('/api/customers').json()['items'] == []


def test_excel_upload_limits_declared_and_streamed_bytes(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    endpoint = '/api/import/preview'
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    book = Workbook()
    book.active.append(['Tên khách'])
    with BytesIO() as buffer:
        book.save(buffer)
        content = buffer.getvalue()
    assert excel_import_preview.MAX_FILE_BYTES == 500 * 1024 * 1024
    monkeypatch.setattr(excel_import_preview, 'MAX_FILE_BYTES', len(content))
    at_limit = client.post(endpoint, content=iter((content[:20], content[20:])))
    assert at_limit.status_code == 200
    assert at_limit.json()['sheets'][0]['preview'][0] == ['Tên khách']
    assert client.post(endpoint, content=content + b'x').status_code == 413
    assert client.post(endpoint, content=iter((content, b'x'))).status_code == 413
    monkeypatch.setattr(excel_import_preview, 'MAX_EXPANDED_BYTES', 1)
    assert client.post(endpoint, content=content).status_code == 413


def test_bom_requires_manual_decision_and_ignores_carrier_failure(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách thử bom'}).json()
    product = client.post('/api/products', json={'sku': 'BOM-01', 'name': 'Áo', 'sale_price': 170_000}).json()
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [
        {'product_id': product['id'], 'quantity': 2, 'unit_price': 170_000},
    ]}).json()
    item = draft['items'][0]['id']
    assert client.post(f"/api/orders/{draft['id']}/confirm", json={'version': draft['version'], 'received_deposit': 0}).status_code == 200
    with client.app.state.engine.begin() as conn:
        for shipment_id in (1, 2):
            conn.execute(text('''
                INSERT INTO shipments (id, request_id, request_payload, status, recipient_name, recipient_phone, address,
                                       service_pending, amounts, created_at)
                VALUES (:id, :key, '{}', 'dispatched', 'Người nhận', '0912345678', 'Địa chỉ thử', 0, '{}', 1)
            '''), {'id': shipment_id, 'key': str(uuid4())})
            conn.execute(text('INSERT INTO shipment_items VALUES (:shipment, :item, 1, 0)'), {'shipment': shipment_id, 'item': item})
    customer_path = f"/api/customers/{customer['id']}"
    decision = {'customer_id': customer['id'], 'counted': True}
    assert client.post('/api/shipments/1/failed', json={'source': 'carrier'}).status_code == 200
    assert client.get(customer_path).json()['bom_count'] == 0
    assert client.put('/api/shipments/1/bom', json=decision).status_code == 422
    assert client.post('/api/shipments/2/failed', json={'source': 'customer'}).status_code == 200
    assert client.get(customer_path).json()['bom_count'] == 0
    assert client.put('/api/shipments/2/bom', json=decision).json()['bom']['counted'] is True
    assert client.get(customer_path).json()['bom_count'] == 1
    assert client.put('/api/shipments/2/bom', json={**decision, 'counted': False}).status_code == 200
    assert client.get(customer_path).json()['bom_count'] == 0
    assert client.delete(SESSION).status_code == 204
    assert client.put('/api/shipments/2/bom', json=decision).status_code == 401


def test_order_amendment_preserves_purchased_quantity_and_historical_line_ids(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách đổi size'}).json()
    product = client.post('/api/products', json={'sku': 'EDIT-01', 'name': 'Áo', 'sale_price': 200_000}).json()
    variant = client.post(f"/api/products/{product['id']}/variants", json={'size': 'L'}).json()
    initial = {'product_id': product['id'], 'quantity': 3, 'unit_price': 200_000, 'line_discount': 30_000}
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [initial]}).json()
    order_path = f"/api/orders/{draft['id']}"
    confirmed = client.post(f'{order_path}/confirm', json={'version': draft['version'], 'received_deposit': 150_000}).json()
    original_id = confirmed['items'][0]['id']
    purchase = {'request_id': str(uuid4()), 'allocations': [{'order_item_id': original_id, 'component_position': -1, 'quantity': 1}]}
    ordered = client.post('/api/procurement/batches', json=purchase)
    assert ordered.status_code == 201
    path = f'{order_path}/amendments'
    assert client.get(path).json()['locked'][str(original_id)] == 1
    changes = {'version': confirmed['version'], 'line_id': original_id, 'order_discount': 0, 'reason': 'Đổi hai áo chưa đặt sang size L',
               'replacement': {**initial, 'variant_id': variant['id'], 'quantity': 2, 'line_discount': 20_000}}
    response = client.post(path, json=changes)
    assert response.status_code == 200
    saved = response.json()
    original, replacement = saved['items']
    assert original['id'] == original_id and original['quantity'] == 1 and original['line_discount'] == 10_000
    assert replacement['variant_id'] == variant['id'] and replacement['quantity'] == 2
    assert saved['received_deposit'] == 150_000 and saved['total_amount'] == 570_000
    assert client.post(path, json=changes).status_code == 409
    assert client.post(path, json={**changes, 'version': saved['version']}).status_code == 409
    removed = client.post(path, json={'version': saved['version'], 'line_id': replacement['id'],
                                     'order_discount': 0, 'reason': 'Bỏ phần chưa đặt'})
    assert removed.status_code == 200 and len(removed.json()['items']) == 1
    assert client.get('/api/procurement/demand').json() == []
    assert len(client.get(path).json()['history']) == 2

    batch_path = f"/api/procurement/batches/{ordered.json()['id']}"
    shortage = {**purchase['allocations'][0], 'request_id': str(uuid4()), 'reason': 'Nhà cung cấp xác nhận hết hàng'}
    assert client.post(f'{batch_path}/shortages', json={**shortage, 'quantity': 2}).status_code == 409
    result = client.post(f'{batch_path}/shortages', json=shortage)
    assert result.status_code == 201 and len(result.json()) == 1
    assert len(client.post(f'{batch_path}/shortages', json=shortage).json()) == 1
    allocation = client.get(batch_path).json()['allocations'][0]
    assert allocation['quantity'] == allocation['shortage'] == 1
    assert client.get(f'{batch_path}/receipts').json()['targets'][0]['remaining'] == 0
    assert client.get('/api/procurement/demand').json()[0]['remaining'] == 1
    assert client.get(path).json()['locked'][str(original_id)] == 0
    after = client.post(path, json={**changes, 'version': removed.json()['version'],
                                    'replacement': {**initial, 'variant_id': variant['id'], 'quantity': 1, 'line_discount': 0}})
    assert after.status_code == 200 and after.json()['items'][0]['id'] != original_id
    assert client.get(batch_path).json()['allocations'][0]['order_item_id'] == original_id


def test_partial_cancellation_retains_deposit_without_recording_new_cash(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách hủy một món'}).json()
    product = client.post('/api/products', json={'sku': 'PC-01', 'name': 'Áo', 'sale_price': 200_000}).json()
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [
        {'product_id': product['id'], 'quantity': 3, 'unit_price': 200_000},
    ]}).json()
    path = f"/api/orders/{draft['id']}"
    order = client.post(f'{path}/confirm', json={'version': draft['version'], 'received_deposit': 150_000}).json()
    item = order['items'][0]['id']
    batch = client.post('/api/procurement/batches', json={'request_id': str(uuid4()), 'allocations': [
        {'order_item_id': item, 'component_position': -1, 'quantity': 3},
    ]}).json()
    cancel = {'request_id': str(uuid4()), 'version': order['version'], 'order_item_id': item, 'quantity': 1,
              'forfeited_deposit': 50_000, 'remaining_line_discount': 0, 'remaining_order_discount': 0,
              'reason': 'Khách hủy một món sau khi đặt'}
    endpoint = f'{path}/partial-cancellations'
    assert client.post(endpoint, json={**cancel, 'forfeited_deposit': 150_001}).status_code == 422
    response = client.post(endpoint, json=cancel)
    assert response.status_code == 200
    result = response.json()
    assert result['items'][0]['quantity'] == 2 and result['items'][0]['cancelled_quantity'] == 1
    assert result['received_deposit'] == 150_000 and result['forfeited_deposit'] == 50_000
    assert result['total_amount'] == 400_000
    assert len(client.post(endpoint, json=cancel).json()['partial_cancellations']) == 1
    assert client.get('/api/finance/summary').json()['cash_in'] == 150_000
    assert client.get('/api/procurement/demand').json() == []

    receipts = f"/api/procurement/batches/{batch['id']}/receipts"
    received = {'order_item_id': item, 'purchase_position': -1, 'received_position': -1, 'good': 2}
    assert client.post(receipts, json={'request_id': str(uuid4()), 'lines': [received]}).status_code == 201
    lot = {'request_id': str(uuid4()), 'product_id': product['id'], 'cancelled_order_id': draft['id'], 'source': 'cancelled',
           'condition': 'normal', 'quantity': 1, 'resale_price': 200_000, 'inspected': True}
    assert client.post('/api/inventory', json=lot).status_code == 409
    assert client.post(receipts, json={'request_id': str(uuid4()), 'lines': [{**received, 'good': 1}]}).status_code == 201
    assert client.post('/api/inventory', json=lot).status_code == 201
    assert client.post('/api/inventory', json={**lot, 'request_id': str(uuid4())}).status_code == 409
    assert client.get('/api/shipments/ready').json()[0]['ready'] == 2
    quote = {'items': [{'order_item_id': item, 'quantity': 2}], 'shipping_fee': 18_000, 'deposit_applied': 100_000}
    assert client.post('/api/shipments/quote', json=quote).json()['deposit_exceeds_recorded'] is False
    assert client.post('/api/shipments/quote', json={**quote, 'deposit_applied': 101_000}).json()['deposit_exceeds_recorded'] is True


def test_purchase_surplus_becomes_stock_only_after_inspection(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    product = client.post('/api/products', json={'sku': 'DU-01', 'name': 'Hàng đặt dư', 'sale_price': 200_000}).json()
    endpoint = '/api/procurement/batches/surplus'
    order = {'request_id': str(uuid4()), 'supplier_ref': 'D-DU', 'items': [{'product_id': product['id'], 'quantity': 3}]}
    result = client.post(endpoint, json=order)
    assert result.status_code == 201
    batch = result.json()
    item = batch['surplus'][0]
    assert batch['allocations'] == [] and item['remaining'] == 3
    assert client.post(endpoint, json=order).json()['id'] == batch['id']
    assert client.get('/api/procurement/batches').json()['items'][0]['quantity'] == 3
    assert client.get('/api/procurement/demand').json() == []
    assert client.get('/api/inventory').json()['items'] == []

    lot = {'request_id': str(uuid4()), 'source': 'surplus', 'surplus_purchase_id': item['id'], 'product_id': product['id'],
           'condition': 'normal', 'quantity': 2, 'resale_price': 205_000, 'inspected': True}
    assert client.post('/api/inventory', json={**lot, 'inspected': False}).status_code == 422
    inspected = client.post('/api/inventory', json=lot)
    assert inspected.status_code == 201 and inspected.json()['available'] == 2
    assert client.post('/api/inventory', json={**lot, 'request_id': str(uuid4())}).status_code == 409
    assert client.post('/api/inventory', json={**lot, 'request_id': str(uuid4()), 'quantity': 1,
                                               'condition': 'damaged', 'resale_price': None}).json()['available'] == 0
    detail = client.get(f"/api/procurement/batches/{batch['id']}").json()
    assert detail['surplus'][0]['inspected'] == 3 and detail['surplus'][0]['remaining'] == 0


def test_ship_set_component_then_apply_remaining_set_value(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách giao trước áo'}).json()
    kit, shirt, pants = [client.post('/api/products', json={'sku': sku, 'name': sku, 'sale_price': 600_000}).json()
                         for sku in ('SET-SHIP', 'AO-SHIP', 'QUAN-SHIP')]
    assert client.put(f"/api/products/{kit['id']}/set", json={'supplier_mode': 'whole', 'freeship_units': 1, 'components': [
        {'product_id': shirt['id'], 'quantity': 1}, {'product_id': pants['id'], 'quantity': 1},
    ]}).status_code == 200
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'order_discount': 20_000, 'items': [
        {'product_id': kit['id'], 'quantity': 1, 'unit_price': 600_000, 'line_discount': 60_000, 'sale_class': 'sale'},
    ]}).json()
    order = f"/api/orders/{draft['id']}"
    assert client.post(f'{order}/confirm', json={'version': draft['version'], 'received_deposit': 0}).status_code == 200
    item = draft['items'][0]['id']
    batch = client.post('/api/procurement/batches', json={'request_id': str(uuid4()), 'allocations': [
        {'order_item_id': item, 'component_position': -1, 'quantity': 1},
    ]}).json()
    receipt_path = f"/api/procurement/batches/{batch['id']}/receipts"
    receipt = {'order_item_id': item, 'purchase_position': -1, 'received_position': 0, 'good': 1}
    assert client.post(receipt_path, json={'request_id': str(uuid4()), 'lines': [receipt]}).status_code == 201
    assert client.get('/api/shipments/ready').json() == []
    parts = '/api/shipments/set-components'
    assert [part['ready'] for part in client.get(f'{parts}/ready').json()[0]['parts']] == [1, 0]
    first = {'order_item_id': item, 'component_position': 0, 'quantity': 1, 'goods_value': 350_000}
    assert client.post(f'{parts}/quote', json=first).status_code == 422
    first['customer_requested_split'] = True
    quote = client.post(f'{parts}/quote', json=first).json()
    assert (quote['goods'], quote['remaining_set_value'], quote['cod']) == (350_000, 250_000, 313_000)
    recipient = {'recipient_name': 'Người nhận', 'recipient_phone': '0912345678', 'address': 'Địa chỉ thử'}
    shipment = first | recipient | {'request_id': str(uuid4()), 'expected_goods': quote['goods'], 'expected_cod': quote['cod']}
    response = client.post(parts, json=shipment)
    assert response.status_code == 201
    assert response.json()['items'][0]['product_snapshot']['sku'] == 'AO-SHIP'
    first_id = response.json()['id']
    assert client.post(parts, json=shipment).json()['id'] == first_id
    assert client.post(f'{parts}/quote', json=first).status_code == 409
    first_path = f'/api/shipments/{first_id}'
    assert client.post(f'{first_path}/pack').status_code == 200
    assert client.post(f'{first_path}/dispatch', json={'carrier': 'Hãng thử', 'tracking_code': 'SET-1'}).status_code == 200
    assert client.post(f'{first_path}/delivered').status_code == 200
    assert client.get(order).json()['status'] == 'confirmed'

    assert client.post(receipt_path, json={'request_id': str(uuid4()), 'lines': [{**receipt, 'received_position': 1}]}).status_code == 201
    assert client.get('/api/shipments/ready').json() == []
    remaining = {'order_item_id': item, 'component_position': 1, 'quantity': 1}
    assert client.post(f'{parts}/quote', json={**remaining, 'goods_value': 260_000}).status_code == 422
    quote = client.post(f'{parts}/quote', json=remaining).json()
    assert (quote['goods'], quote['remaining_set_value'], quote['cod']) == (250_000, 0, 243_000)
    result = client.post(parts, json=remaining | recipient | {
        'request_id': str(uuid4()), 'expected_goods': 250_000, 'expected_cod': 243_000,
    })
    assert result.status_code == 201
    second_path = f"/api/shipments/{result.json()['id']}"
    assert client.post(f'{second_path}/pack').status_code == 200
    assert client.post(f'{second_path}/dispatch', json={'carrier': 'Hãng thử', 'tracking_code': 'SET-2'}).status_code == 200
    assert client.post(f'{second_path}/delivered').status_code == 200
    assert client.get(order).json()['status'] == 'completed'
    finance = client.get('/api/finance/summary').json()
    assert finance['merchandise_revenue'] == 520_000
    assert finance['revenue_by_class'] == {'normal': 0, 'sale': 520_000, 'unclassified': 0}


def test_one_china_parcel_can_link_receipts_from_multiple_batches(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách nhiều đợt'}).json()
    product = client.post('/api/products', json={'name': 'Hàng theo kiện', 'sku': 'K-01', 'sale_price': 150_000}).json()
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'items': [
        {'product_id': product['id'], 'quantity': 2, 'unit_price': 150_000},
    ]}).json()
    assert client.post(f"/api/orders/{draft['id']}/confirm", json={'version': draft['version'], 'received_deposit': 0}).status_code == 200
    item = draft['items'][0]['id']
    batches = []
    for code in ('CN-BOX-1', 'cn-box-1'):
        response = client.post('/api/procurement/batches', json={'request_id': str(uuid4()), 'allocations': [
            {'order_item_id': item, 'component_position': -1, 'quantity': 1},
        ]})
        assert response.status_code == 201
        batch = response.json()['id']
        batches.append(batch)
        assert client.post(f'/api/procurement/batches/{batch}/receipts', json={'request_id': str(uuid4()), 'parcel_code': code,
            'lines': [{'order_item_id': item, 'purchase_position': -1, 'received_position': -1, 'good': 1}],
        }).status_code == 201
    found = client.get('/api/procurement/parcels', params={'q': 'BOX'}).json()['items']
    assert len(found) == 1 and found[0]['batches'] == 2 and found[0]['weight_grams'] is None
    path = f"/api/procurement/parcels/{found[0]['id']}"
    detail = client.get(path).json()
    assert [receipt['batch_id'] for receipt in detail['receipts']] == batches
    edit = {'version': detail['version'], 'weight_grams': 1250, 'notes': 'Cân cả kiện'}
    assert client.put(path, json=edit).json()['weight_grams'] == 1250
    assert client.put(path, json=edit).status_code == 409


def test_mixed_order_revenue_apportions_discount_by_net_line_value(client: TestClient):
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    customer = client.post('/api/customers', json={'name': 'Khách mua hàng sale'}).json()
    product = client.post('/api/products', json={'sku': 'CLASS-01', 'name': 'Áo', 'sale_price': 200_000}).json()
    lines = [
        {'product_id': product['id'], 'quantity': 1, 'unit_price': 101, 'sale_class': 'normal'},
        {'product_id': product['id'], 'quantity': 1, 'unit_price': 203, 'line_discount': 3, 'sale_class': 'sale'},
    ]
    draft = client.put('/api/orders/draft', json={'customer_id': customer['id'], 'order_discount': 100, 'items': lines}).json()
    order = client.post(f"/api/orders/{draft['id']}/confirm", json={'version': draft['version'], 'received_deposit': 0}).json()
    with client.app.state.engine.begin() as conn:
        shipment = conn.execute(text('''
            INSERT INTO shipments (request_id, request_payload, status, recipient_name, recipient_phone, address,
                                   service_pending, amounts, created_at, delivered_at)
            VALUES (:key, '{}', 'delivered', 'Người nhận', '0912345678', 'Địa chỉ thử', 0, :amounts, :now, :now)
        '''), {'key': str(uuid4()), 'now': int(time.time()), 'amounts': '{"cod":0}'}).lastrowid
        conn.execute(text('INSERT INTO shipment_items VALUES (:shipment, :item, 1, :discount)'),
                     [{'shipment': shipment, 'item': item['id'], 'discount': item['line_discount']} for item in order['items']])
        conn.execute(text('INSERT INTO shipment_order_discounts VALUES (:shipment, :order, 100)'),
                     {'shipment': shipment, 'order': order['id']})
    report = client.get('/api/finance/summary').json()
    assert report['merchandise_revenue'] == 201
    assert report['revenue_by_class'] == {'normal': 68, 'sale': 133, 'unclassified': 0}


def test_mapped_historical_import_preserves_missing_deposits_and_avoids_duplicates(client: TestClient):
    mapping = {'sheet': 0, 'first_row': 2, 'instagram': 1, 'product_name': 2, 'unit_price': 3,
               'deposit': 4, 'date': 5, 'source_status': 6}
    headers = {'X-June-Mapping': json.dumps(mapping)}
    book = Workbook()
    sheet = book.active
    sheet.title = 'Lịch sử thử'
    sheet.append(['Instagram', 'Sản phẩm', 'Đơn giá', 'Cọc', 'Ngày chốt', 'Trạng thái'])
    sheet.append(['@June.Test', 'Áo A', '150.000', None, '10/10/2025', 'Đã giao'])
    sheet.append(['june.test', 'Áo B', 250_000, 50_000, '2025-10-11', 'Chưa rõ'])
    sheet.append(['june.test', 'Áo C', '=5+5', None, '', ''])
    with BytesIO() as buffer:
        book.save(buffer)
        content = buffer.getvalue()
    endpoint = '/api/import/history'
    assert client.post(f'{endpoint}/preview', content=content, headers=headers).status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    result = client.post(f'{endpoint}/preview', content=content, headers=headers)
    assert result.status_code == 200
    preview = result.json()
    assert preview['counts'] == {'ready': 2, 'existing': 0, 'possible_duplicate': 0, 'invalid': 1}
    assert [row['deposit'] for row in preview['rows']] == [None, 50_000]
    assert client.get(f'{endpoint}/orders').json()['items'] == []
    reviewed = headers | {'X-June-Review-Hash': preview['review_hash']}
    assert client.post(f'{endpoint}/apply', content=content, headers={**reviewed, 'X-June-Review-Hash': 'different'}).status_code == 409
    assert client.post(f'{endpoint}/apply', content=content, headers=reviewed).json()['imported'] == 2
    assert client.post(f'{endpoint}/apply', content=content, headers=reviewed).json()['imported'] == 0
    saved = client.get(f'{endpoint}/orders').json()['items']
    assert len(saved) == 2 and saved[1]['deposit'] is None and saved[1]['ordered_on'] == '2025-10-10'
    assert saved[0]['source_status'] == 'Chưa rõ'
    customers = client.get('/api/customers').json()['items']
    assert len(customers) == 1
    customer_history = f"/api/customers/{customers[0]['id']}/purchases"
    assert len(client.get(customer_history, params={'kind': 'archived'}).json()['items']) == 2

    assert client.get(customer_history).json()['items'] == []
    assert client.get('/api/orders').json()['items'] == []
    assert client.get('/api/procurement/demand').json() == []
    assert client.get('/api/finance/summary').json()['cash_in'] == 0
    book.create_sheet('Ghi chú thêm')
    with BytesIO() as buffer:
        book.save(buffer)
        modified = buffer.getvalue()
    candidates = client.post(f'{endpoint}/preview', content=modified, headers=headers).json()['counts']
    assert candidates['possible_duplicate'] == 2 and candidates['ready'] == 0

    product = client.post('/api/products', json={'sku': 'H-LIVE', 'name': 'Hàng mới', 'sale_price': 100_000}).json()
    draft = client.put('/api/orders/draft', json={'customer_id': customers[0]['id'], 'items': [
        {'product_id': product['id'], 'quantity': 1, 'unit_price': 100_000},
    ]}).json()
    assert client.get(customer_history).json()['items'] == []
    assert client.post(f"/api/orders/{draft['id']}/confirm", json={'version': draft['version'], 'received_deposit': 0}).status_code == 200
    items = client.get(customer_history).json()['items']
    assert len(items) == 1 and items[0]['id'] == draft['id'] and items[0]['total_amount'] == 100_000
    assert len(client.get(customer_history, params={'kind': 'archived'}).json()['items']) == 2


def test_customer_excel_import_creates_reviewed_profiles_without_overwriting(client: TestClient):
    mapping = {'sheet': 0, 'first_row': 2, 'name': 1, 'instagram': 2, 'buyer_phone': 3,
               'recipient_name': 4, 'recipient_phone': 5, 'address': 6, 'notes': 7}
    headers = {'X-June-Mapping': json.dumps(mapping)}
    book = Workbook()
    sheet = book.active
    sheet.title = 'Khách thử'
    sheet.append(['Tên', 'Instagram', 'SĐT mua', 'Người nhận', 'SĐT nhận', 'Địa chỉ', 'Ghi chú'])
    sheet.append(['Khách Mới', '@new.test', '0912345678', 'Người nhận A', '0901234567', 'Địa chỉ thử', 'Từ sổ cũ'])
    sheet.append(['Dòng trùng', 'different.test', '+84912345678', None, None, None, None])
    sheet.append(['Sửa hồ sơ cũ', '@EXISTING.TEST', None, None, None, 'Địa chỉ khác', 'Không ghi đè'])
    sheet.append(['Khách Chỉ Có Tên'])
    sheet.append(['Khách Chỉ Có Tên'])
    sheet.append(['Thiếu số 0', None, 912345679])
    sheet.append(['=1+1'])
    sheet.append(['Khách thêm đồng thời', 'race.test'])
    with BytesIO() as buffer:
        book.save(buffer)
        content = buffer.getvalue()
    endpoint = '/api/import/customers'
    assert client.post(f'{endpoint}/preview', content=content, headers=headers).status_code == 401
    set_admin_password(client.app.state.engine, PASSWORD)
    assert client.post(SESSION, json={'password': PASSWORD}).status_code == 200
    existing = client.post('/api/customers', json={'name': 'Khách đã có', 'instagram': 'existing.test'}).json()
    response = client.post(f'{endpoint}/preview', content=content, headers=headers)
    assert response.status_code == 200
    preview = response.json()
    assert preview['counts'] == {'ready': 3, 'duplicate': 3, 'invalid': 2}
    assert [issue['row'] for issue in preview['errors']] == [7, 8]
    assert len(client.get('/api/customers').json()['items']) == 1

    assert client.post('/api/customers', json={'instagram': 'race.test'}).status_code == 201
    reviewed = headers | {'X-June-Review-Hash': preview['review_hash']}
    assert client.post(f'{endpoint}/apply', content=content, headers=reviewed).status_code == 409
    preview = client.post(f'{endpoint}/preview', content=content, headers=headers).json()
    reviewed['X-June-Review-Hash'] = preview['review_hash']
    changed = reviewed | {'X-June-Mapping': json.dumps(mapping | {'notes': None})}
    assert client.post(f'{endpoint}/apply', content=content, headers=changed).status_code == 409
    assert client.post(f'{endpoint}/apply', content=content, headers=reviewed).json()['imported'] == 2
    assert client.post(f'{endpoint}/apply', content=content, headers=reviewed).status_code == 409
    assert client.post(f'{endpoint}/preview', content=content, headers=headers).json()['counts']['ready'] == 0
    found = client.get('/api/customers', params={'q': '0912345678'}).json()['items']
    assert len(found) == 1
    detail = client.get(f"/api/customers/{found[0]['id']}").json()
    assert (detail['name'], detail['instagram'], detail['notes']) == ('Khách Mới', 'new.test', 'Từ sổ cũ')
    assert detail['addresses'][0]['recipient_phone'] == '+84901234567'
    assert detail['addresses'][0]['address'] == 'Địa chỉ thử'
    creation = next(event for event in detail['history'] if event['event'] == 'profile_created')
    assert creation['snapshot']['source_sheet'] == 'Khách thử' and creation['snapshot']['source_row'] == 2
    unchanged = client.get(f"/api/customers/{existing['id']}").json()
    assert unchanged['name'] == 'Khách đã có' and unchanged['addresses'] == []
