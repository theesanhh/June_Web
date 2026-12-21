import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { procurementRequest } from './procurementClient'

type Line = { order_id: number; order_item_id: number; component_position: number; sku: string; name: string;
  quantity: number; shortage: number }
type Event = { id: number; order_id: number; quantity: number; reason: string; recorded_at: number }
const keyOf = (item: Line) => `${item.order_item_id}:${item.component_position}`

export default function SupplierShortagesPanel({ batchId, allocations, onSaved }: {
  batchId: number; allocations: Line[]; onSaved: () => void
}) {
  const path = `/batches/${batchId}/shortages`
  const [open, setOpen] = useState(false)
  const [selection, setSelection] = useState('')
  const [events, setEvents] = useState<Event[]>([])
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const [last, setLast] = useState<{ content: string; key: string } | null>(null)
  const line = allocations.find((item) => keyOf(item) === selection)

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    procurementRequest<Event[]>(path, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setEvents(data)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [open, path])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!line || !window.confirm('Xác nhận nhà cung cấp không giao số hàng này?')) return
    const form = event.currentTarget
    const values = new FormData(form)
    const payload = { order_item_id: line.order_item_id, component_position: line.component_position,
      quantity: Number(values.get('quantity')), reason: values.get('reason') }
    const content = JSON.stringify(payload)
    const key = last?.content === content ? last.key : crypto.randomUUID()
    setLast({ content, key })
    setPending(true)
    setMessage('')
    try {
      setEvents(await procurementRequest<Event[]>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...payload, request_id: key }), signal: AbortSignal.timeout(10000) }))
      setLast(null)
      setSelection('')
      form.reset()
      setMessage('Đã ghi nhận nhà cung cấp không giao phần hàng đã chọn.')
      onSaved()
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể cập nhật thiếu hàng.')
    } finally {
      setPending(false)
    }
  }

  return <details className="workspace-detail" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>Nhà cung cấp xác nhận thiếu hoặc hết hàng</summary>
    <form className="stacked-form" onSubmit={save}>
      <label>Dòng hàng đã đặt<select value={selection} onChange={(event) => setSelection(event.target.value)} disabled={pending}>
        <option value="">Chọn dòng hàng</option>
        {allocations.filter((item) => item.quantity > item.shortage).map((item) => <option key={keyOf(item)} value={keyOf(item)}>
          Đơn #{item.order_id} · {item.sku} · {item.name}
        </option>)}
      </select></label>
      <label>Số lượng nhà cung cấp không giao<input type="number" name="quantity" min={1} required
        max={line ? line.quantity - line.shortage : undefined} disabled={!line || pending} /></label>
      <label>Ghi chú xác nhận<textarea name="reason" rows={2} maxLength={4000} required disabled={pending} /></label>
      <button type="submit" disabled={!line || pending}>Lưu hàng không giao</button>
    </form>
    {message && <p role="status">{message}</p>}
    {events.length > 0 && <ul>{events.map((item) => <li key={item.id}>
      {new Date(item.recorded_at * 1000).toLocaleString('vi-VN')} · Đơn #{item.order_id} · {item.quantity} thiếu · {item.reason}
    </li>)}</ul>}
  </details>
}
