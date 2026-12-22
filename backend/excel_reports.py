from datetime import date, datetime
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import text

from backend.auth import AuthDatabase, NO_CACHE, require_admin
from backend.finance import summary as finance_summary
from backend.inventory import lot_balances
from backend.orders import VIETNAM

router = APIRouter(prefix='/api/reports', tags=['reports'], dependencies=[Depends(require_admin)])
ORDER_STATUS = {'draft': 'Bản nháp', 'confirmed': 'Đã chốt', 'cancelled': 'Đã hủy', 'completed': 'Hoàn thành'}


def excel_time(timestamp: int | None) -> datetime | None:
    return datetime.fromtimestamp(timestamp, VIETNAM).replace(tzinfo=None) if timestamp is not None else None


def add_sheet(book: Workbook, title: str, headers: tuple, rows) -> None:
    sheet = book.create_sheet(title)
    sheet.freeze_panes = 'A2'
    header = []
    for index, label in enumerate(headers, 1):
        sheet.column_dimensions[get_column_letter(index)].width = max(15, min(len(label) + 8, 32))
        cell = WriteOnlyCell(sheet, label)
        cell.fill = PatternFill('solid', fgColor='562997')
        cell.font = Font(bold=True, color='FFFFFF')
        cell.alignment = Alignment(wrap_text=True)
        header.append(cell)
    sheet.append(header)
    for row in rows:
        cells = []
        for value in row:
            if isinstance(value, str):
                # Notes and names are data, including text beginning with '='.
                cell = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub('', value))
                cell.data_type = 's'
                cells.append(cell)
            elif isinstance(value, datetime):
                cell = WriteOnlyCell(sheet, value)
                cell.number_format = 'dd/mm/yyyy hh:mm'
                cells.append(cell)
            else:
                cells.append(value)
        sheet.append(cells)


def export_orders(book, conn, status: str):
    filters = {'status': None if status == 'all' else status}
    orders = conn.execute(text('''
        SELECT o.id, c.name, c.instagram, o.status, o.confirmed_at,
               COALESCE(SUM((i.quantity - i.cancelled_quantity) * i.unit_price - i.line_discount), 0) - o.order_discount AS total,
               (SELECT COALESCE(SUM(p.amount), 0) FROM order_payments p WHERE p.order_id = o.id) AS paid,
               o.notes
        FROM orders o JOIN customers c ON c.id = o.customer_id LEFT JOIN order_items i
            ON i.order_id = o.id AND i.removed_at IS NULL AND i.quantity > i.cancelled_quantity
        WHERE o.trashed_at IS NULL AND (:status IS NULL OR o.status = :status) GROUP BY o.id ORDER BY o.id
    '''), filters)
    add_sheet(book, 'Đơn hàng', ('Mã đơn', 'Khách hàng', 'Instagram', 'Trạng thái', 'Ngày chốt', 'Tiền hàng sau giảm', 'Cọc thực nhận', 'Ghi chú'),
              ((id_, name, ig, ORDER_STATUS[state], excel_time(confirmed), charge, paid, notes)
               for id_, name, ig, state, confirmed, charge, paid, notes in orders))
    lines = conn.execute(text('''
        SELECT i.order_id, json_extract(i.product_snapshot, '$.sku'), json_extract(i.product_snapshot, '$.name'),
               i.quantity - i.cancelled_quantity, i.unit_price, i.line_discount, i.notes,
               CASE i.sale_class WHEN 'normal' THEN 'Hàng thường' WHEN 'sale' THEN 'Hàng sale' ELSE 'Chưa phân loại' END
        FROM order_items i JOIN orders o ON o.id = i.order_id
        WHERE o.trashed_at IS NULL AND i.removed_at IS NULL AND i.quantity > i.cancelled_quantity
            AND (:status IS NULL OR o.status = :status) ORDER BY o.id, i.id
    '''), filters)
    add_sheet(book, 'Dòng hàng', ('Mã đơn', 'SKU', 'Sản phẩm lúc lưu đơn', 'Số lượng', 'Đơn giá', 'Giảm giá dòng', 'Ghi chú', 'Phân loại'), lines)


def export_catalog(book, conn):
    products = conn.execute(text('''
        SELECT sku, name, category, sale_price, purchase_estimate, shipping_estimate,
               CASE WHEN active = 1 THEN 'Đang bán' ELSE 'Ngừng bán' END, source_url, notes FROM products ORDER BY sku
    '''))
    add_sheet(book, 'Sản phẩm', ('SKU', 'Sản phẩm', 'Danh mục', 'Giá bán', 'Giá nhập ước tính', 'Phí về ước tính', 'Trạng thái', 'Link nguồn', 'Ghi chú'), products)
    variants = conn.execute(text('''
        SELECT p.sku, v.color, v.size, v.style, COALESCE(v.sale_price, p.sale_price),
               CASE WHEN v.active = 1 THEN 'Đang bán' ELSE 'Ngừng bán' END
        FROM product_variants v JOIN products p ON p.id = v.product_id ORDER BY p.sku, v.id
    '''))
    add_sheet(book, 'Biến thể', ('SKU cha', 'Màu', 'Size', 'Kiểu dáng', 'Giá bán hiện hành', 'Trạng thái'), variants)


def export_finance(book, engine, start, end):
    summary = finance_summary(engine, start, end)
    classes = summary['revenue_by_class']
    add_sheet(book, 'Kỳ báo cáo', ('Từ ngày', 'Đến ngày', 'Tiền tệ'), [
        (summary['start'].isoformat(), summary['end'].isoformat(), 'VND'),
    ])
    add_sheet(book, 'Tài chính', ('Chỉ tiêu', 'Số tiền (VND)'), [
        ('Doanh thu hàng hóa đã giao', summary['merchandise_revenue']),
        ('Doanh thu hàng thường', classes['normal']),
        ('Doanh thu hàng sale', classes['sale']),
        ('Doanh thu chưa phân loại', classes['unclassified']),
        ('Cọc và thanh toán trước thực nhận', summary['deposited']),
        ('COD hãng đã chuyển', summary['paid_cod']),
        ('Tổng tiền vào được ghi nhận', summary['cash_in']),
        ('Tiền đã hoàn cho khách', summary['refunds']),
        ('Dòng tiền ròng trong phạm vi theo dõi', summary['net_cash']),
        ('COD còn chờ đối soát tại thời điểm xuất', summary['pending_cod']),
    ])


def export_inventory(book, conn):
    sources = {'surplus': 'Đặt dư', 'cancelled': 'Khách hủy', 'returned': 'Hàng hoàn', 'other': 'Nguồn khác'}
    conditions = {'normal': 'Bán thường', 'sale': 'Sale hoặc thanh lý', 'damaged': 'Hỏng'}
    add_sheet(book, 'Lô hàng', (
        'Mã lô', 'SKU', 'Sản phẩm', 'Màu', 'Size', 'Kiểu dáng', 'Nguồn hàng', 'Tình trạng',
        'Số lượng nhập', 'Chưa phân bổ', 'Có thể bán', 'Giá bán lại', 'Ngày nhập',
        'Mã lần giao hoàn', 'Mã đơn hủy', 'Mã dòng đặt dư', 'Ghi chú',
    ), (
        (lot['id'], lot['sku'], lot['name'], lot['color'], lot['size'], lot['style'],
         sources[lot['source']], conditions[lot['condition']], lot['quantity'], lot['remaining'], lot['available'],
         lot['resale_price'], excel_time(lot['received_at']), lot['returned_shipment_id'], lot['cancelled_order_id'],
         lot['surplus_purchase_id'], lot['notes'])
        for lot in lot_balances(conn, 'all')
    ))


@router.get('/{report}.xlsx')
def export_report(report: Literal['orders', 'catalog', 'finance', 'inventory'], engine: AuthDatabase,
                  status: Literal['all', 'draft', 'confirmed', 'cancelled', 'completed'] = 'all',
                  start: date | None = None, end: date | None = None):
    book = Workbook(write_only=True)
    buffer = BytesIO()
    if report == 'finance':
        export_finance(book, engine, start, end)
    else:
        with engine.begin() as conn:
            conn.exec_driver_sql('BEGIN')
            if report == 'orders':
                export_orders(book, conn, status)
            elif report == 'inventory':
                export_inventory(book, conn)
            else:
                export_catalog(book, conn)
    book.save(buffer)
    buffer.seek(0)
    return StreamingResponse(iter(lambda: buffer.read(65536), b''),
                             media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                             headers=NO_CACHE | {'Content-Disposition': f'attachment; filename="june-{report}.xlsx"'})
