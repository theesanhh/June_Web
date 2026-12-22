import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import ChinaParcelsPanel from './ChinaParcelsPanel'
import ReceivingPanel from './ReceivingPanel'
import SupplierShortagesPanel from './SupplierShortagesPanel'
import { InspectSurplus, PlaceSurplus, type Surplus } from './SurplusPurchasesPanel'
import { procurementRequest } from './procurementClient'

type ProductLabel = { sku: string; name: string; attributes: string[]; kind: 'item' | 'set' }
type DemandLine = ProductLabel & { order_item_id: number; order_id: number; component_position: number; remaining: number }
type Group = ProductLabel & { product_id: number; variant_id: number | null; required: number; placed: number; stock: number; remaining: number; lines: DemandLine[] }
type BatchLine = DemandLine & { quantity: number; shortage: number }
type Batch = { id: number; supplier_ref: string; notes: string; placed_at: number; quantity: number }
type BatchDetail = Omit<Batch, 'quantity'> & { allocations: BatchLine[]; surplus: Surplus[] }

const allocationKey = (line: DemandLine) => `${line.order_item_id}:${line.component_position}`
const label = (product: ProductLabel) => [product.sku, product.name, ...product.attributes].join(' · ')

export default function ProcurementPanel() {
  const [groups, setGroups] = useState<Group[] | null>(null)
  const [batches, setBatches] = useState<{ items: Batch[]; has_more: boolean } | null>(null)
  const [offset, setOffset] = useState(0)
  const [requested, setRequested] = useState<Record<string, number>>({})
  const [lastRequest, setLastRequest] = useState<{ key: string; payload: string } | null>(null)
  const [pending, setPending] = useState(false)
  const [detail, setDetail] = useState<BatchDetail | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [refresh, setRefresh] = useState(0)
  const allocatedCount = Object.values(requested).reduce((total, amount) => total + amount, 0)

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      procurementRequest<Group[]>('/demand', { signal: controller.signal }),
      procurementRequest<{ items: Batch[]; has_more: boolean }>(`/batches?offset=${offset}`, { signal: controller.signal }),
    ]).then(([demand, history]) => {
      if (!controller.signal.aborted) { setGroups(demand); setBatches(history) }
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [offset, refresh])

  async function open(id: number) {
    try {
      setDetail(await procurementRequest<BatchDetail>(`/batches/${id}`, { signal: AbortSignal.timeout(10000) }))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể mở đợt đặt.')
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const allocations = (groups ?? []).flatMap((group) => group.lines).flatMap((line) => {
      const quantity = requested[allocationKey(line)]
      return quantity > 0 ? [{ order_item_id: line.order_item_id, component_position: line.component_position, quantity }] : []
    })
    if (!allocations.length || !window.confirm(`Xác nhận đã đặt ${allocatedCount} món hoặc set với nhà cung cấp?`)) return
    const payload = { supplier_ref: fields.get('supplier_ref'), notes: fields.get('notes'), allocations }
    const fingerprint = JSON.stringify(payload)
    const key = lastRequest?.payload === fingerprint ? lastRequest.key : crypto.randomUUID()
    setLastRequest({ payload: fingerprint, key })
    setError('')
    setNotice('')
    setPending(true)
    try {
      const result = await procurementRequest<BatchDetail>('/batches', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ ...payload, request_id: key }),
      })
      setDetail(result)
      setRequested({})
      setLastRequest(null)
      setNotice(`Đã lưu đợt đặt #${result.id}.`)
      setOffset(0)
      setRefresh((value) => value + 1)
      form.reset()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể ghi nhận đợt đặt.')
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="panel workspace-panel" aria-labelledby="procurement-title">
      <h2 id="procurement-title">Hàng cần đặt</h2>
      {error && <p role="alert" className="form-error">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <PlaceSurplus onSaved={(id) => { setOffset(0); setRefresh((value) => value + 1); void open(id) }} />
      <ChinaParcelsPanel refresh={refresh} onOpenBatch={(id) => void open(id)} />
      {groups === null && !error && <p role="status">Đang tải nhu cầu…</p>}
      {groups?.length === 0 && <p>Đã đặt đủ hàng cho các đơn đã chốt.</p>}
      {groups && groups.length > 0 && <form className="stacked-form" onSubmit={save}>
        {groups.map((group) => (
          <div key={`${group.product_id}:${group.variant_id}:${group.kind}`} className="workspace-detail">
            <h3>{label(group)}{group.kind === 'set' && ' · Nguyên set'}</h3>
            <p>Nhu cầu {group.required} · Đã đặt {group.placed} · Giữ từ kho {group.stock} · Còn cần đặt {group.remaining}</p>
            <div className="table-scroll"><table>
              <thead><tr><th>Đơn</th><th>Còn cần đặt</th><th>Số lượng đặt đợt này</th></tr></thead>
              <tbody>{group.lines.map((line) => <tr key={allocationKey(line)}>
                <td>#{line.order_id}</td><td>{line.remaining}</td><td>
                  <input aria-label={`Số lượng đặt cho đơn ${line.order_id}, ${label(line)}`} type="number" min={0}
                    max={line.remaining} step={1} value={requested[allocationKey(line)] ?? ''} disabled={pending}
                    onChange={(event) => setRequested({ ...requested, [allocationKey(line)]: Number(event.target.value) })} />
                </td>
              </tr>)}</tbody>
            </table></div>
          </div>
        ))}
        <label>Mã đơn nhà cung cấp<input name="supplier_ref" maxLength={200} disabled={pending} /></label>
        <label>Ghi chú<textarea name="notes" maxLength={4000} rows={2} disabled={pending} /></label>
        <div className="actions">
          <button type="submit" disabled={pending || allocatedCount === 0}>Ghi nhận đợt đặt</button>
          <button type="button" disabled={pending} onClick={() => {
            setRequested({}); setError(''); setRefresh((value) => value + 1)
          }}>Tải lại nhu cầu</button>
        </div>
      </form>}
      <div className="workspace-detail">
        <h3>Đợt đặt hàng</h3>
        {batches?.items.length === 0 && <p>Chưa ghi nhận đợt đặt.</p>}
        {batches && batches.items.length > 0 && <div className="table-scroll"><table>
          <thead><tr><th>Đợt đặt</th><th>Ngày đặt</th><th>Mã nhà cung cấp</th><th>Số lượng</th></tr></thead>
          <tbody>{batches.items.map((batch) => <tr key={batch.id}>
            <td><button className="text-button" type="button" onClick={() => void open(batch.id)}>#{batch.id}</button></td>
            <td>{new Date(batch.placed_at * 1000).toLocaleString('vi-VN')}</td><td>{batch.supplier_ref || '—'}</td><td>{batch.quantity}</td>
          </tr>)}</tbody>
        </table></div>}
        {Boolean(offset || batches?.has_more) && <div className="actions">
          <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
          <button type="button" disabled={!batches?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
        </div>}
        {detail && <div className="workspace-detail">
          <h4>Đợt đặt #{detail.id}</h4>
          {detail.notes && <p className="preserve-lines">{detail.notes}</p>}
          <ul>{detail.allocations.map((line) => <li key={allocationKey(line)}>Đơn #{line.order_id} · {label(line)} · {line.quantity}
            {line.shortage > 0 && ` · Nhà cung cấp không giao ${line.shortage}`}</li>)}</ul>
          {detail.allocations.length > 0 && <SupplierShortagesPanel key={`shortage-${detail.id}`} batchId={detail.id} allocations={detail.allocations}
            onSaved={() => { setRefresh((value) => value + 1); void open(detail.id) }} />}
          {detail.allocations.length > 0 && <ReceivingPanel key={`${detail.id}:${detail.allocations.reduce((sum, line) => sum + line.shortage, 0)}`}
            batchId={detail.id} onSaved={() => setRefresh((value) => value + 1)} />}
          {detail.surplus.map((item) => <InspectSurplus item={item} key={item.id} onSaved={() => void open(detail.id)} />)}
        </div>}
      </div>
    </section>
  )
}
