import { useEffect, useState } from 'react'
import { vnd } from './catalogClient'

type Current = { id: number; status: string; confirmed_at: number; customer_id: number; total_amount: number }
type Archived = { id: number; product_name: string; quantity: number; unit_price: number; deposit: number | null;
  ordered_on: string | null; source_status: string; source_sheet: string; source_row: number }
const labels: Record<string, string> = { confirmed: 'Đang xử lý', completed: 'Hoàn thành', cancelled: 'Đã hủy' }
const displayDate = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short' })

export default function CustomerPurchases({ customerId, onOpenOrder }: { customerId: number; onOpenOrder: (id: number) => void }) {
  const [open, setOpen] = useState(false)
  const [kind, setKind] = useState<'current' | 'archived'>('current')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{ items: (Current | Archived)[]; has_more: boolean } | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const params = new URLSearchParams({ kind, offset: String(offset) })
    async function load() {
      try {
        const response = await fetch(`/api/customers/${customerId}/purchases?${params}`, { signal: controller.signal, cache: 'no-store' })
        if (!response.ok) throw new Error('Không thể tải lịch sử mua hàng.')
        const result = await response.json()
        if (!controller.signal.aborted) { setPage(result); setError('') }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Không thể tải lịch sử mua hàng.')
      }
    }
    void load()
    return () => controller.abort()
  }, [customerId, kind, open, offset])

  function pick(next: 'current' | 'archived') {
    if (next === kind) return
    setPage(null)
    setKind(next)
    setOffset(0)
  }

  return <details className="workspace-detail" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>Lịch sử mua hàng</summary>
    <div className="actions workspace-detail">
      <button type="button" aria-pressed={kind === 'current'} onClick={() => pick('current')}>Đơn June OMS</button>
      <button type="button" aria-pressed={kind === 'archived'} onClick={() => pick('archived')}>Đơn đã nhập từ Excel</button>
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    {page?.items.length === 0 && <p>Chưa có đơn trong nhóm này.</p>}
    {page && page.items.length > 0 && <div className="table-scroll"><table>
      <thead><tr><th>Đơn hoặc sản phẩm</th><th>Ngày chốt</th><th>Trạng thái</th><th>Tiền hàng</th></tr></thead>
      <tbody>{page.items.map((item) => 'ordered_on' in item ? (
        <tr key={item.id}>
          <td>{item.product_name} × {item.quantity}<p>{item.source_sheet} · dòng {item.source_row}</p></td>
          <td>{item.ordered_on?.split('-').reverse().join('/') ?? '—'}</td>
          <td>{item.source_status || 'Chưa rõ'}<p>Cọc {item.deposit === null ? 'chưa rõ' : vnd.format(item.deposit)}</p></td>
          <td>{vnd.format(item.unit_price * item.quantity)}</td>
        </tr>
      ) : (
        <tr key={item.id}>
          <td><button type="button" className="text-button" onClick={() => onOpenOrder(item.id)}>#{item.id}</button></td>
          <td>{displayDate.format(item.confirmed_at * 1000)}</td><td>{labels[item.status]}</td><td>{vnd.format(item.total_amount)}</td>
        </tr>
      ))}</tbody>
    </table></div>}
    {Boolean(offset || page?.has_more) && <div className="actions">
      <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
      <button type="button" disabled={!page?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
    </div>}
  </details>
}
