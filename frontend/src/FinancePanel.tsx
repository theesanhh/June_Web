import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { vnd } from './catalogClient'

type Summary = { start: string; end: string; merchandise_revenue: number; deposited: number; paid_cod: number;
  cash_in: number; pending_cod: number; refunds: number; net_cash: number;
  revenue_by_class: { normal: number; sale: number; unclassified: number } }
type Outstanding = { id: number; carrier: string; tracking_code: string; delivered_at: number; cod: number }
type Settlement = { id: number; carrier: string; expected: number; received: number; difference: number;
  received_at: number; notes: string }

const displayDate = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short' })
const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short' }).format(Date.now())

async function financeRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/finance${path}`, { cache: 'no-store', ...init })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  const data = await response.json()
  if (!response.ok) throw new Error((typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg) || 'Không thể xử lý dữ liệu tài chính.')
  return data
}

export default function FinancePanel() {
  const [summary, setSummary] = useState<Summary | null>(null)
  const [dates, setDates] = useState({ start: '', end: '' })
  const [outstanding, setOutstanding] = useState<Outstanding[] | null>(null)
  const [history, setHistory] = useState<{ items: Settlement[]; has_more: boolean } | null>(null)
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<number[]>([])
  const [received, setReceived] = useState('')
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [reload, setReload] = useState(0)
  const [previous, setPrevious] = useState<{ fingerprint: string; key: string } | null>(null)
  const expected = (outstanding ?? []).filter((shipment) => selected.includes(shipment.id)).reduce((sum, row) => sum + row.cod, 0)

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams()
    if (dates.start) params.set('start', dates.start)
    if (dates.end) params.set('end', dates.end)
    financeRequest<Summary>(`/summary?${params}`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setSummary(data)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [dates, reload])

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([financeRequest<Outstanding[]>('/cod/outstanding', { signal: controller.signal }),
      financeRequest<{ items: Settlement[]; has_more: boolean }>(`/cod/settlements?offset=${offset}`, { signal: controller.signal })])
      .then(([open, settled]) => {
        if (!controller.signal.aborted) { setOutstanding(open); setHistory(settled) }
      }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [offset, reload])

  async function settle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const amount = Number(received)
    if (!Number.isSafeInteger(amount) || amount < 0) { setMessage('Số tiền thực nhận phải là số nguyên VND.'); return }
    const payload = { shipment_ids: selected, received: amount, received_on: fields.get('date'), notes: fields.get('notes'),
      confirm_difference: fields.has('confirm_difference') }
    const fingerprint = JSON.stringify(payload)
    const key = previous?.fingerprint === fingerprint ? previous.key : crypto.randomUUID()
    setPrevious({ fingerprint, key })
    setMessage('')
    setPending(true)
    try {
      const result = await financeRequest<Settlement>('/cod/settlements', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ ...payload, request_id: key }),
      })
      setMessage(`Đã lưu đợt đối soát #${result.id}.`)
      setPrevious(null)
      setSelected([])
      setReceived('')
      setOffset(0)
      setReload((value) => value + 1)
      form.reset()
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể lưu đợt đối soát.')
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="panel workspace-panel" aria-labelledby="finance-title">
      <h2 id="finance-title">Tài chính và đối soát COD</h2>
      {message && <p role="status">{message}</p>}
      {summary && <>
        <form className="inline-form" onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          setDates({ start: String(data.get('start')), end: String(data.get('end')) })
        }}>
          <label>Từ ngày <input type="date" name="start" defaultValue={summary.start} required /></label>
          <label>Đến ngày <input type="date" name="end" defaultValue={summary.end} required /></label>
          <button type="submit">Xem báo cáo</button>
          <a href={`/api/reports/finance.xlsx?${new URLSearchParams({ start: summary.start, end: summary.end })}`}>Tải báo cáo Excel</a>
        </form>
        <dl>
          <div><dt>Doanh thu hàng hóa đã giao</dt><dd>{vnd.format(summary.merchandise_revenue)}</dd></div>
          <div><dt>Doanh thu hàng thường</dt><dd>{vnd.format(summary.revenue_by_class.normal)}</dd></div>
          <div><dt>Doanh thu hàng sale</dt><dd>{vnd.format(summary.revenue_by_class.sale)}</dd></div>
          {summary.revenue_by_class.unclassified !== 0 &&
            <div><dt>Doanh thu dòng cũ chưa phân loại</dt><dd>{vnd.format(summary.revenue_by_class.unclassified)}</dd></div>}
          <div><dt>Cọc và thanh toán trước thực nhận</dt><dd>{vnd.format(summary.deposited)}</dd></div>
          <div><dt>COD hãng đã chuyển</dt><dd>{vnd.format(summary.paid_cod)}</dd></div>
          <div><dt>Tổng tiền vào được ghi nhận</dt><dd>{vnd.format(summary.cash_in)}</dd></div>
          <div><dt>Tiền đã hoàn cho khách</dt><dd>{vnd.format(summary.refunds)}</dd></div>
          <div><dt>Dòng tiền ròng trong phạm vi theo dõi</dt><dd>{vnd.format(summary.net_cash)}</dd></div>
          <div><dt>COD còn chờ đối soát</dt><dd>{vnd.format(summary.pending_cod)}</dd></div>
        </dl>
      </>}
      <div className="workspace-detail">
        <h3>COD chờ đối soát</h3>
        {outstanding?.length === 0 && <p>Không có vận đơn chờ đối soát.</p>}
        {outstanding && outstanding.length > 0 && <form className="stacked-form" onSubmit={settle}>
          <div className="table-scroll"><table>
            <thead><tr><th>Chọn</th><th>Lần giao</th><th>Hãng</th><th>Mã vận đơn</th><th>Ngày giao</th><th>COD</th></tr></thead>
            <tbody>{outstanding.map((item) => <tr key={item.id}>
              <td><input type="checkbox" aria-label={`Đối soát lần giao ${item.id}`} checked={selected.includes(item.id)} disabled={pending}
                onChange={(event) => setSelected(event.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id))} /></td>
              <td>#{item.id}</td><td>{item.carrier}</td><td>{item.tracking_code}</td><td>{displayDate.format(item.delivered_at * 1000)}</td>
              <td>{vnd.format(item.cod)}</td>
            </tr>)}</tbody>
          </table></div>
          <p>Tổng COD dự kiến {vnd.format(expected)}</p>
          <div className="form-grid">
            <label>Tiền hãng thực trả (VND)<input type="number" min={0} max={Number.MAX_SAFE_INTEGER} required
              value={received} onChange={(event) => setReceived(event.target.value)} disabled={pending} /></label>
            <label>Ngày nhận COD<input type="date" name="date" defaultValue={today()} max={today()} required disabled={pending} /></label>
          </div>
          <label>Ghi chú<textarea name="notes" rows={2} maxLength={4000} disabled={pending} /></label>
          {received !== '' && Number(received) !== expected && <label className="check-label">
            <input type="checkbox" name="confirm_difference" required disabled={pending} /> Xác nhận chênh lệch {vnd.format(Number(received) - expected)}
          </label>}
          <button type="submit" disabled={pending || !selected.length}>Ghi nhận đợt đối soát</button>
        </form>}
      </div>
      <div className="workspace-detail">
        <h3>Lịch sử đối soát</h3>
        {history?.items.length === 0 && <p>Chưa có đợt đối soát.</p>}
        {history && history.items.length > 0 && <div className="table-scroll"><table>
          <thead><tr><th>Ngày nhận</th><th>Hãng</th><th>COD dự kiến</th><th>Thực nhận</th><th>Chênh lệch</th><th>Ghi chú</th></tr></thead>
          <tbody>{history.items.map((item) => <tr key={item.id}>
            <td>{displayDate.format(item.received_at * 1000)}</td><td>{item.carrier}</td><td>{vnd.format(item.expected)}</td>
            <td>{vnd.format(item.received)}</td><td>{vnd.format(item.difference)}</td><td>{item.notes}</td>
          </tr>)}</tbody>
        </table></div>}
        {Boolean(offset || history?.has_more) && <div className="actions">
          <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
          <button type="button" disabled={!history?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
        </div>}
      </div>
    </section>
  )
}
