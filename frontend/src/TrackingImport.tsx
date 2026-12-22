import { useState } from 'react'
import type { FormEvent } from 'react'

type Row = { row: number; shipment_id: number | null; carrier: string | null;
  tracking_code: string | null; message: string; state: 'error' | 'ready' | 'same' }
type Preview = { file_hash: string; rows: Row[]; ready: number; errors: number; updated: number }

export default function TrackingImport({ onSaved }: { onSaved: () => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file) return
    const apply = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'apply'
    if (apply && (!preview || !window.confirm(`Lưu mã vận đơn cho ${preview.ready} lần giao?`))) return
    setPending(true)
    setMessage('')
    try {
      const response = await fetch(`/api/import/tracking/${apply ? 'apply' : 'preview'}`, { method: 'POST', body: file,
        headers: apply && preview ? { 'X-June-File-Hash': preview.file_hash } : undefined, signal: AbortSignal.timeout(600_000) })
      const result = await response.json()
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Không thể đọc file mã vận đơn.')
      setPreview(result)
      if (apply) {
        setMessage(`Đã lưu ${result.updated} mã vận đơn. Các lần giao chờ bàn giao.`)
        setPreview(null)
        onSaved()
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể lưu mã vận đơn.')
      if (apply) setPreview(null)
    } finally {
      setPending(false)
    }
  }

  return <details className="workspace-detail">
    <summary>Nhập mã vận đơn từ Excel nội bộ</summary>
    <p>Điền cột Hãng và Mã vận đơn trong bản đã xuất. Dùng định dạng văn bản cho mã vận đơn để giữ số 0 ở đầu.</p>
    <form className="inline-form" onSubmit={submit}>
      <label>File đã điền mã <input type="file" accept=".xlsx" required disabled={pending} onChange={(event) => {
        setFile(event.target.files?.[0] ?? null); setPreview(null); setMessage('')
      }} /></label>
      <button type="submit" value="preview" disabled={pending || !file}>Xem trước</button>
      {preview && <button type="submit" value="apply" disabled={pending || preview.errors > 0 || preview.ready === 0}>Lưu mã vận đơn</button>}
    </form>
    {message && <p role="status">{message}</p>}
    {preview && <div className="table-scroll"><table>
      <thead><tr><th>Dòng Excel</th><th>Lần giao</th><th>Hãng</th><th>Mã vận đơn</th><th>Kết quả</th></tr></thead>
      <tbody>{preview.rows.map((item) => <tr key={item.row}>
        <td>{item.row}</td><td>{item.shipment_id ? `#${item.shipment_id}` : '—'}</td><td>{item.carrier}</td>
        <td>{item.tracking_code}</td><td className={item.state === 'error' ? 'form-error' : undefined}>{item.message}</td>
      </tr>)}</tbody>
    </table></div>}
  </details>
}
