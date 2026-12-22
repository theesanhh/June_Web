import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { procurementRequest } from './procurementClient'

type Target = { order_item_id: number; order_id: number; purchase_position: number; received_position: number;
  sku: string; name: string; attributes: string[]; expected: number; good: number; damaged: number; remaining: number }
type Receipt = { id: number; parcel_code: string; received_at: number; notes: string; good: number; damaged: number }
type Inspection = { targets: Target[]; history: Receipt[] }
type Quantities = { good: number; damaged: number }

const keyOf = (item: Target) => `${item.order_item_id}:${item.purchase_position}:${item.received_position}`

export default function ReceivingPanel({ batchId, onSaved }: { batchId: number; onSaved: () => void }) {
  const base = `/batches/${batchId}/receipts`
  const [data, setData] = useState<Inspection | null>(null)
  const [entered, setEntered] = useState<Record<string, Quantities>>({})
  const [previous, setPrevious] = useState<{ requestId: string; fingerprint: string } | null>(null)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    procurementRequest<Inspection>(base, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) setData(result)
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setMessage(failure.message)
    })
    return () => controller.abort()
  }, [base, reload])

  function edit(item: Target, field: keyof Quantities, quantity: number) {
    const key = keyOf(item)
    setEntered({ ...entered, [key]: { ...(entered[key] ?? { good: 0, damaged: 0 }), [field]: quantity } })
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const lines = (data?.targets ?? []).flatMap((item) => {
      const quantities = entered[keyOf(item)]
      return quantities && quantities.good + quantities.damaged > 0 ? [{ order_item_id: item.order_item_id,
        purchase_position: item.purchase_position, received_position: item.received_position, ...quantities }] : []
    })
    if (!lines.length) { setMessage('Nhập số lượng hàng đã kiểm.'); return }
    const payload = { lines, parcel_code: fields.get('parcel_code'), notes: fields.get('notes') }
    const fingerprint = JSON.stringify(payload)
    const requestId = previous?.fingerprint === fingerprint ? previous.requestId : crypto.randomUUID()
    setPrevious({ fingerprint, requestId })
    setPending(true)
    setMessage('')
    try {
      const result = await procurementRequest<{ id: number }>(base, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ ...payload, request_id: requestId }),
      })
      setEntered({})
      setPrevious(null)
      form.reset()
      setReload((value) => value + 1)
      setMessage(`Đã lưu phiếu kiểm hàng #${result.id}.`)
      onSaved()
    } catch (failure) {
      setMessage(failure instanceof Error ? failure.message : 'Không thể lưu phiếu kiểm hàng.')
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="workspace-detail">
      <h4>Kiểm hàng đợt #{batchId}</h4>
      {message && <p role="status">{message}</p>}
      {data && <form className="stacked-form" onSubmit={save}>
        <div className="table-scroll"><table>
          <thead><tr><th>Sản phẩm</th><th>Đơn</th><th>Dự kiến</th><th>Đã nhận tốt / lỗi</th><th>Còn chờ</th><th>Nhận tốt</th><th>Nhận lỗi</th></tr></thead>
          <tbody>{data.targets.map((item) => <tr key={keyOf(item)}>
            <td>{[item.sku, item.name, ...item.attributes].join(' · ')}</td><td>#{item.order_id}</td><td>{item.expected}</td>
            <td>{item.good} / {item.damaged}</td><td>{item.remaining}</td>
            {(['good', 'damaged'] as const).map((field) => <td key={field}><input type="number" min={0} max={item.remaining}
              aria-label={`${field === 'good' ? 'Hàng tốt' : 'Hàng lỗi'} ${item.name}, đơn ${item.order_id}`}
              value={entered[keyOf(item)]?.[field] ?? ''} disabled={pending || item.remaining === 0}
              onChange={(event) => edit(item, field, Number(event.target.value))} /></td>)}
          </tr>)}</tbody>
        </table></div>
        {data.targets.some((item) => item.remaining > 0) && <>
          <label>Mã kiện Trung Quốc<input name="parcel_code" maxLength={200} disabled={pending} /></label>
          <label>Ghi chú kiểm hàng<textarea name="notes" rows={2} maxLength={4000} disabled={pending} /></label>
          <button type="submit" disabled={pending}>Lưu phiếu kiểm hàng</button>
        </>}
      </form>}
      {data && data.history.length > 0 && <details className="workspace-detail">
        <summary>Lịch sử nhận hàng</summary>
        <ul>{data.history.map((receipt) => <li key={receipt.id}>
          #{receipt.id} · {new Date(receipt.received_at * 1000).toLocaleString('vi-VN')} · {receipt.good} tốt, {receipt.damaged} lỗi
          {receipt.parcel_code && ` · Kiện ${receipt.parcel_code}`}{receipt.notes && ` · ${receipt.notes}`}
        </li>)}</ul>
      </details>}
    </div>
  )
}
