import { useState } from 'react'
import type { FormEvent } from 'react'

const fields = [
  ['name', 'Tên khách'], ['instagram', 'Instagram'], ['buyer_phone', 'Điện thoại người mua'],
  ['address', 'Địa chỉ giao hàng'], ['recipient_name', 'Tên người nhận'], ['recipient_phone', 'Điện thoại người nhận'],
  ['notes', 'Ghi chú'],
] as const
const fileColumns = Array.from({ length: 50 }, (_, index) => index < 26
  ? String.fromCharCode(65 + index)
  : 'A' + String.fromCharCode(39 + index))

type Row = {
  source_row: number
  state: 'ready' | 'duplicate'
  customer: { name: string; instagram: string | null; buyer_phone: string | null }
  shipping: { address: string; recipient_name: string; recipient_phone: string | null } | null
}
type Result = { review_hash: string; counts: Record<'ready' | 'duplicate' | 'invalid', number>; imported: number;
  rows: Row[]; errors: { row: number; message: string }[]; detail?: string }

export default function CustomerExcelMapping({ file, sheet, headers, onSaved }: {
  file: File; sheet: number; headers: (string | number | boolean | null)[]; onSaved: () => void
}) {
  const [result, setResult] = useState<Result | null>(null)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const mapping: Record<string, number> = { sheet, first_row: Number(form.get('first_row')) }
    for (const [field] of fields) {
      const value = form.get(field)
      if (value) mapping[field] = Number(value)
    }
    const apply = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'apply'
    if (apply && (!result?.counts.ready || !window.confirm(`Lưu ${result.counts.ready} hồ sơ khách hàng mới?`))) return
    setPending(true)
    setError('')
    setMessage('')
    try {
      const headers: Record<string, string> = { 'X-June-Mapping': JSON.stringify(mapping) }
      if (apply && result) headers['X-June-Review-Hash'] = result.review_hash
      const response = await fetch(`/api/import/customers/${apply ? 'apply' : 'preview'}`, {
        method: 'POST', body: file, headers, signal: AbortSignal.timeout(600_000),
      })
      const data: Result = await response.json()
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Không thể xử lý danh sách khách.')
      if (apply) {
        setResult(null)
        setMessage(`Đã lưu ${data.imported} hồ sơ khách hàng.`)
        onSaved()
      } else {
        setResult(data)
      }
    } catch (failure) {
      setResult(null)
      setError(failure instanceof Error ? failure.message : 'Không thể xử lý danh sách khách.')
    } finally {
      setPending(false)
    }
  }

  return <div className="workspace-detail">
    <h4>Chọn cột thông tin khách</h4>
    <p>Chọn ít nhất một cột tên, Instagram hoặc điện thoại người mua. Định dạng số điện thoại trong Excel dưới dạng văn bản để giữ số 0 đầu.</p>
    <form className="stacked-form" onSubmit={submit} onChange={() => { setResult(null); setMessage(''); setError('') }}>
      <div className="form-grid">
        <label>Dòng dữ liệu đầu<input name="first_row" type="number" min={1} max={1000} defaultValue={2} required disabled={pending} /></label>
        {fields.map(([field, label]) => <label key={field}>{label}<select name={field} disabled={pending}>
          <option value="">Bỏ qua</option>
          {fileColumns.map((column, index) => <option key={column} value={index + 1}>
            {column}{headers[index] != null && ` · ${String(headers[index]).slice(0, 80)}`}
          </option>)}
        </select></label>)}
      </div>
      <div className="actions">
        <button type="submit" value="preview" disabled={pending}>{pending ? 'Đang xử lý…' : 'Kiểm tra danh sách'}</button>
        {result && <button type="submit" value="apply" disabled={pending || !result.counts.ready}>Lưu hồ sơ hợp lệ</button>}
      </div>
    </form>
    {message && <p role="status">{message}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {result && <>
      <p>Có thể nhập {result.counts.ready} · Bỏ qua do có thể trùng {result.counts.duplicate} · Cần sửa {result.counts.invalid}</p>
      {result.errors.length > 0 && <ul>{result.errors.map((issue) => <li key={issue.row}>Dòng {issue.row} · {issue.message}</li>)}</ul>}
      {result.counts.invalid > result.errors.length && <p>Hiển thị {result.errors.length} lỗi đầu tiên.</p>}
      {result.rows.length > 0 && <div className="table-scroll"><table>
        <thead><tr><th>Dòng Excel</th><th>Khách</th><th>Instagram</th><th>Điện thoại người mua</th><th>Địa chỉ giao hàng</th><th>Kết quả</th></tr></thead>
        <tbody>{result.rows.map((row) => <tr key={row.source_row}>
          <td>{row.source_row}</td><td>{row.customer.name}</td><td>{row.customer.instagram}</td><td>{row.customer.buyer_phone}</td>
          <td>{row.shipping?.address}</td><td>{row.state === 'ready' ? 'Có thể nhập' : 'Bỏ qua do có thể trùng'}</td>
        </tr>)}</tbody>
      </table></div>}
      {result.counts.ready + result.counts.duplicate > result.rows.length && <p>Hiển thị {result.rows.length} dòng đầu tiên.</p>}
    </>}
  </div>
}
