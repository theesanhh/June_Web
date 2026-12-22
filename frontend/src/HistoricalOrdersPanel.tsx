import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { vnd } from './catalogClient'

const fields = [
  ['product_name', 'Tên sản phẩm', true], ['unit_price', 'Đơn giá', true],
  ['customer_name', 'Tên khách', false], ['instagram', 'Instagram', false], ['sku', 'SKU', false],
  ['quantity', 'Số lượng', false], ['date', 'Ngày chốt', false], ['deposit', 'Tiền cọc', false],
  ['source_status', 'Trạng thái gốc', false], ['recipient_phone', 'Điện thoại người nhận', false],
  ['address', 'Địa chỉ', false], ['notes', 'Ghi chú', false],
] as const
const states = { ready: 'Có thể nhập', existing: 'Dòng này đã nhập', possible_duplicate: 'Có thể trùng với tệp khác' }
const columnName = (number: number) => number <= 26 ? String.fromCharCode(64 + number) : `A${String.fromCharCode(38 + number)}`

type PreviewRow = { source_row: number; product_name: string; instagram: string; customer_name: string;
  unit_price: number; quantity: number; deposit: number | null; state: keyof typeof states }
type Result = { review_hash: string; counts: Record<'ready' | 'existing' | 'possible_duplicate' | 'invalid', number>;
  imported: number; rows: PreviewRow[]; errors: { row: number; message: string }[] }
type Archived = Omit<PreviewRow, 'state'> & { id: number; source_sheet: string; ordered_on: string | null;
  source_status: string; sale_class: 'normal' | 'sale' | null; sku: string; address: string; recipient_phone: string; notes: string }

export function HistoricalMapping({ file, sheet, headers, onSaved }: {
  file: File; sheet: number; headers: (string | number | boolean | null)[]; onSaved: () => void
}) {
  const [result, setResult] = useState<Result | null>(null)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const mapping: Record<string, number | string> = { sheet, first_row: Number(form.get('first_row')) }
    for (const [field] of fields) {
      const value = form.get(field)
      if (value) mapping[field] = Number(value)
    }
    const saleClass = form.get('sale_class')
    if (saleClass) mapping.sale_class = String(saleClass)
    const apply = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'apply'
    if (apply && (!result || !window.confirm(`Nhập ${result.counts.ready} dòng vào lịch sử?`))) return
    setMessage('')
    setPending(true)
    try {
      const headers: Record<string, string> = { 'X-June-Mapping': JSON.stringify(mapping) }
      if (apply && result) headers['X-June-Review-Hash'] = result.review_hash
      const response = await fetch(`/api/import/history/${apply ? 'apply' : 'preview'}`, {
        method: 'POST', body: file, headers, signal: AbortSignal.timeout(600_000),
      })
      const data: Result & { detail?: string } = await response.json()
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Không thể xử lý lịch sử Excel.')
      if (apply) {
        setResult(null)
        setMessage(`Đã nhập ${data.imported} dòng vào lịch sử.`)
        onSaved()
      } else {
        setResult(data)
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể xử lý lịch sử Excel.')
    } finally {
      setPending(false)
    }
  }

  return <div className="workspace-detail">
    <h4>Ánh xạ cột vào lịch sử</h4>
    <p>Mỗi dòng hợp lệ được lưu như một bản ghi lịch sử. Bỏ trống cột số lượng để dùng 1 món trên mỗi dòng.</p>
    <form className="stacked-form" onSubmit={submit} onChange={() => setResult(null)}>
      <div className="form-grid">
        <label>Dòng dữ liệu đầu<input name="first_row" type="number" min={1} max={1000} defaultValue={2} required disabled={pending} /></label>
        <label>Phân loại sheet<select name="sale_class" disabled={pending}>
          <option value="">Chưa phân loại</option><option value="normal">Hàng thường</option><option value="sale">Hàng sale</option>
        </select></label>
        {fields.map(([field, label, required]) => <label key={field}>{label}<select name={field} required={required} disabled={pending}>
          <option value="">{required ? 'Chọn cột' : 'Bỏ qua'}</option>
          {Array.from({ length: 50 }, (_, index) => <option key={index} value={index + 1}>
            {columnName(index + 1)}{headers[index] != null && ` · ${String(headers[index]).slice(0, 80)}`}
          </option>)}
        </select></label>)}
      </div>
      <div className="actions">
        <button type="submit" value="preview" disabled={pending}>Kiểm tra dòng nhập</button>
        {result && <button type="submit" value="apply" disabled={!result.counts.ready || pending}>Nhập các dòng hợp lệ</button>}
      </div>
    </form>
    {message && <p role="status">{message}</p>}
    {result && <>
      <p>Có thể nhập {result.counts.ready} · Đã có {result.counts.existing} · Có thể trùng {result.counts.possible_duplicate} · Cần sửa {result.counts.invalid}</p>
      {result.errors.length > 0 && <ul>{result.errors.map((error) => <li key={error.row}>Dòng {error.row} · {error.message}</li>)}</ul>}
      {result.rows.length > 0 && <div className="table-scroll"><table>
        <thead><tr><th>Dòng Excel</th><th>Khách</th><th>Sản phẩm</th><th>Tiền hàng</th><th>Cọc gốc</th><th>Kết quả</th></tr></thead>
        <tbody>{result.rows.map((row) => <tr key={row.source_row}>
          <td>{row.source_row}</td><td>{row.customer_name || row.instagram || '—'}</td><td>{row.product_name}</td>
          <td>{vnd.format(row.unit_price * row.quantity)}</td><td>{row.deposit === null ? 'Chưa rõ' : vnd.format(row.deposit)}</td>
          <td>{states[row.state]}</td>
        </tr>)}</tbody>
      </table></div>}
    </>}
  </div>
}

export function HistoricalOrders({ refresh }: { refresh: number }) {
  const [visible, setVisible] = useState(false)
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{ items: Archived[]; has_more: boolean } | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!visible) return
    const controller = new AbortController()
    const params = new URLSearchParams({ q: query, offset: String(offset) })
    async function fetchPage() {
      try {
        const response = await fetch(`/api/import/history/orders?${params}`, { signal: controller.signal, cache: 'no-store' })
        if (!response.ok) throw new Error('Không thể tải lịch sử đã nhập.')
        const data = await response.json()
        if (!controller.signal.aborted) { setPage(data); setError('') }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Không thể tải lịch sử.')
      }
    }
    void fetchPage()
    return () => controller.abort()
  }, [visible, query, offset, refresh])

  return <details className="workspace-detail" onToggle={(event) => setVisible(event.currentTarget.open)}>
    <summary>Đơn lịch sử đã nhập</summary>
    <label>Tìm theo khách hoặc sản phẩm <input value={query} maxLength={200} onChange={(event) => {
      setQuery(event.target.value); setOffset(0)
    }} /></label>
    {error && <p className="form-error" role="alert">{error}</p>}
    {page?.items.length === 0 && <p>Chưa tìm thấy đơn lịch sử.</p>}
    {page && page.items.length > 0 && <div className="table-scroll"><table>
      <thead><tr><th>Ngày chốt</th><th>Khách</th><th>Sản phẩm</th><th>Số lượng</th><th>Đơn giá</th><th>Cọc gốc</th><th>Trạng thái gốc</th><th>Nguồn</th></tr></thead>
      <tbody>{page.items.map((row) => <tr key={row.id}>
        <td>{row.ordered_on?.split('-').reverse().join('/') ?? '—'}</td><td>{row.customer_name || row.instagram || '—'}</td>
        <td>{row.product_name}</td><td>{row.quantity}</td><td>{vnd.format(row.unit_price)}</td>
        <td>{row.deposit === null ? 'Chưa rõ' : vnd.format(row.deposit)}</td><td>{row.source_status || '—'}</td>
        <td><details><summary>{row.source_sheet} · dòng {row.source_row}</summary>
          {row.address && <p>{row.address}</p>}{row.recipient_phone && <p>{row.recipient_phone}</p>}{row.notes && <p>{row.notes}</p>}
        </details></td>
      </tr>)}</tbody>
    </table></div>}
    {Boolean(offset || page?.has_more) && <div className="actions">
      <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
      <button type="button" disabled={!page?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
    </div>}
  </details>
}
