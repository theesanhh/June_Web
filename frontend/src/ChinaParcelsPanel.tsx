import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { procurementRequest } from './procurementClient'

type Parcel = { id: number; code: string; first_received_at: number; weight_grams: number | null; batches: number }
type Receipt = { id: number; batch_id: number; received_at: number; good: number; damaged: number; notes: string }
type Detail = Omit<Parcel, 'batches'> & { notes: string; version: number; receipts: Receipt[] }
const weight = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 3, style: 'unit', unit: 'kilogram' })

export default function ChinaParcelsPanel({ refresh, onOpenBatch }: { refresh: number; onOpenBatch: (id: number) => void }) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [reload, setReload] = useState(0)
  const [page, setPage] = useState<{ items: Parcel[]; has_more: boolean } | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const search = new URLSearchParams({ q: query, offset: String(offset) })
    procurementRequest<{ items: Parcel[]; has_more: boolean }>(`/parcels?${search}`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setPage(data)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [open, query, offset, refresh, reload])

  async function inspect(id: number) {
    setPending(true)
    setMessage('')
    try {
      setDetail(await procurementRequest<Detail>(`/parcels/${id}`, { signal: AbortSignal.timeout(10000) }))
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể mở kiện Trung Quốc.')
    } finally {
      setPending(false)
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!detail) return
    const fields = new FormData(event.currentTarget)
    const kg = fields.get('weight_kg')
    setPending(true)
    setMessage('')
    try {
      setDetail(await procurementRequest<Detail>(`/parcels/${detail.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ version: detail.version, weight_grams: kg === '' ? null : Math.round(Number(kg) * 1000), notes: fields.get('notes') }),
      }))
      setReload((value) => value + 1)
      setMessage('Đã lưu thông tin kiện.')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể lưu thông tin kiện.')
    } finally {
      setPending(false)
    }
  }

  return <details className="workspace-detail" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>Kiện hàng Trung Quốc</summary>
    <div className="inline-form workspace-detail"><label>Tìm mã kiện <input value={query} maxLength={200}
      onChange={(event) => { setQuery(event.target.value); setOffset(0) }} /></label></div>
    {message && <p role="status">{message}</p>}
    {page?.items.length === 0 && <p>Chưa tìm thấy kiện hàng.</p>}
    {page && page.items.length > 0 && <div className="table-scroll"><table>
      <thead><tr><th>Mã kiện</th><th>Đợt đặt đã kiểm</th><th>Khối lượng kiện</th></tr></thead>
      <tbody>{page.items.map((item) => <tr key={item.id}>
        <td><button type="button" className="text-button" disabled={pending} onClick={() => void inspect(item.id)}>{item.code}</button></td>
        <td>{item.batches}</td><td>{item.weight_grams === null ? 'Chưa nhập' : weight.format(item.weight_grams / 1000)}</td>
      </tr>)}</tbody>
    </table></div>}
    {Boolean(offset || page?.has_more) && <div className="actions">
      <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
      <button type="button" disabled={!page?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
    </div>}
    {detail && <div className="workspace-detail">
      <h4>Kiện {detail.code}</h4>
      <form className="stacked-form" key={`${detail.id}:${detail.version}`} onSubmit={save}>
        <label>Khối lượng kiện (kg)<input type="number" min={0.001} step={0.001} max={100_000}
          name="weight_kg" defaultValue={detail.weight_grams === null ? '' : detail.weight_grams / 1000} disabled={pending} /></label>
        <label>Ghi chú kiện<textarea name="notes" defaultValue={detail.notes} rows={2} maxLength={4000} disabled={pending} /></label>
        <button type="submit" disabled={pending}>Lưu thông tin kiện</button>
      </form>
      <ul>{detail.receipts.map((receipt) => <li className="actions" key={receipt.id}>
        <button type="button" className="text-button" onClick={() => onOpenBatch(receipt.batch_id)}>Đợt đặt #{receipt.batch_id}</button>
        <span>Phiếu #{receipt.id} · {receipt.good} tốt, {receipt.damaged} lỗi</span>
      </li>)}</ul>
    </div>}
  </details>
}
