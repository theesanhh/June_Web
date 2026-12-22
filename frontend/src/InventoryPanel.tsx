import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { productsRequest, vnd } from './catalogClient'

type Product = { id: number; sku: string; name: string }
type Variant = { id: number; color: string; size: string; style: string }
const sources = { surplus: 'Đặt dư', cancelled: 'Khách hủy', returned: 'Hàng hoàn', other: 'Nguồn khác' }
const conditions = { normal: 'Bán thường', sale: 'Sale hoặc thanh lý', damaged: 'Hỏng' }
type Lot = { id: number; sku: string; name: string; color: string | null; size: string | null; style: string | null;
  source: keyof typeof sources; condition: keyof typeof conditions; quantity: number; remaining: number; available: number;
  resale_price: number | null; notes: string; returned_shipment_id: number | null; cancelled_order_id: number | null }
type Candidate = { id: number; order_id: number; name: string; instagram: string | null; remaining: number }
type Retry = { fingerprint: string; key: string }

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/inventory${path}`, { cache: 'no-store', ...init })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  const data = await response.json()
  if (!response.ok) throw new Error((typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg) || 'Không thể xử lý dữ liệu kho.')
  return data
}

function post(data: object, previous: Retry | null, setPrevious: (retry: Retry | null) => void): RequestInit {
  const fingerprint = JSON.stringify(data)
  const key = previous?.fingerprint === fingerprint ? previous.key : crypto.randomUUID()
  setPrevious({ fingerprint, key })
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
    body: JSON.stringify({ ...data, request_id: key }) }
}

const lotLabel = (lot: Lot) => [lot.sku, lot.name, lot.color, lot.size, lot.style].filter(Boolean).join(' · ')

export default function InventoryPanel() {
  const [page, setPage] = useState<{ items: Lot[]; has_more: boolean } | null>(null)
  const [offset, setOffset] = useState(0)
  const [editing, setEditing] = useState(false)
  const [source, setSource] = useState<keyof typeof sources>('surplus')
  const [condition, setCondition] = useState<keyof typeof conditions>('normal')
  const [query, setQuery] = useState('')
  const [products, setProducts] = useState<Product[]>([])
  const [productId, setProductId] = useState(0)
  const [variants, setVariants] = useState<Variant[] | null>([])
  const [lot, setLot] = useState<Lot | null>(null)
  const [candidates, setCandidates] = useState<Candidate[]>([])
  const [lineId, setLineId] = useState(0)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const [reload, setReload] = useState(0)
  const [receiptRetry, setReceiptRetry] = useState<Retry | null>(null)
  const [reserveRetry, setReserveRetry] = useState<Retry | null>(null)
  const maximum = Math.min(lot?.available ?? 0, candidates.find((candidate) => candidate.id === lineId)?.remaining ?? 0)

  useEffect(() => {
    const controller = new AbortController()
    request<{ items: Lot[]; has_more: boolean }>(`?offset=${offset}`, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) setPage(result)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [offset, reload])

  useEffect(() => {
    if (!editing) return
    const controller = new AbortController()
    productsRequest<{ items: Product[] }>(`?${new URLSearchParams({ q: query })}`, { signal: controller.signal })
      .then(({ items }) => { if (!controller.signal.aborted) setProducts(items) })
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [query, editing])

  useEffect(() => {
    if (!productId) return
    const controller = new AbortController()
    productsRequest<Variant[]>(`/${productId}/variants`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setVariants(data) })
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [productId])

  useEffect(() => {
    if (!lot) return
    const controller = new AbortController()
    request<Candidate[]>(`/${lot.id}/candidates`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setCandidates(data) })
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [lot])

  async function intake(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const data = { source, condition, product_id: productId, variant_id: Number(fields.get('variant')) || null,
      quantity: Number(fields.get('quantity')), resale_price: condition === 'damaged' ? null : Number(fields.get('price')),
      returned_shipment_id: source === 'returned' ? Number(fields.get('shipment')) : null,
      cancelled_order_id: source === 'cancelled' ? Number(fields.get('cancelled_order')) : null,
      inspected: fields.has('inspected'), notes: fields.get('notes') }
    setPending(true)
    setMessage('')
    try {
      const saved = await request<Lot>('', post(data, receiptRetry, setReceiptRetry))
      setLot(saved)
      setCandidates([])
      setLineId(0)
      setReserveRetry(null)
      setReceiptRetry(null)
      setEditing(false)
      setOffset(0)
      setReload((value) => value + 1)
      setMessage(`Đã nhập lô #${saved.id}.`)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể nhập kho.')
    } finally {
      setPending(false)
    }
  }

  async function reserve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!lot) return
    const data = new FormData(event.currentTarget)
    setPending(true)
    setMessage('')
    try {
      const saved = await request<Lot>(`/${lot.id}/reserve`, post({ order_item_id: lineId, quantity: Number(data.get('quantity')) }, reserveRetry, setReserveRetry))
      setLot(saved)
      setLineId(0)
      setReserveRetry(null)
      setReload((value) => value + 1)
      setMessage('Đã giữ hàng cho đơn.')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể giữ hàng.')
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="panel workspace-panel" aria-labelledby="inventory-title">
      <h2 id="inventory-title">Kho hàng có sẵn</h2>
      {message && <p role="status">{message}</p>}
      <div className="actions">
        <button type="button" disabled={pending} onClick={() => setEditing(!editing)}>{editing ? 'Đóng phiếu nhập' : 'Nhập hàng đã kiểm'}</button>
        <a href="/api/reports/inventory.xlsx">Tải sổ lô hàng Excel</a>
      </div>
      {editing && <form className="stacked-form workspace-detail" onSubmit={intake}>
        <div className="form-grid">
          <label>Tìm sản phẩm<input value={query} placeholder="Tên hoặc SKU" maxLength={200} onChange={(event) => {
            setQuery(event.target.value); setProductId(0); setVariants([])
          }} /></label>
          <label>Sản phẩm<select value={productId} onChange={(event) => {
            const next = Number(event.target.value); setProductId(next); setVariants(next ? null : [])
          }}><option value={0}>Chọn sản phẩm</option>
            {products.map((item) => <option key={item.id} value={item.id}>{item.sku} · {item.name}</option>)}
          </select></label>
          <label>Biến thể<select key={productId} name="variant" disabled={variants === null}>
            <option value={0}>Sản phẩm gốc</option>
            {variants?.map((item) => <option key={item.id} value={item.id}>{[item.color, item.size, item.style].filter(Boolean).join(' · ')}</option>)}
          </select></label>
          <label>Nguồn hàng<select value={source} onChange={(event) => setSource(event.target.value as keyof typeof sources)}>
            {Object.entries(sources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          {source === 'returned' && <label>Mã lần giao đã hoàn<input name="shipment" type="number" min={1} required /></label>}
          {source === 'cancelled' && <label>Mã đơn chứa hàng hủy<input name="cancelled_order" type="number" min={1} required /></label>}
          <label>Tình trạng<select value={condition} onChange={(event) => setCondition(event.target.value as keyof typeof conditions)}>
            {Object.entries(conditions).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Số lượng thực nhận<input type="number" name="quantity" min={1} max={99999} required /></label>
          {condition !== 'damaged' && <label>Giá bán lại (VND)<input name="price" type="number" min={0} max={Number.MAX_SAFE_INTEGER} required /></label>}
        </div>
        <label>Ghi chú<textarea name="notes" maxLength={4000} rows={2} /></label>
        <label className="check-label"><input type="checkbox" name="inspected" required /> Đã thực nhận và kiểm tra tình trạng</label>
        <button type="submit" disabled={!productId || variants === null || pending}>Lưu lô kho</button>
      </form>}
      {page?.items.length === 0 && <p>Chưa có lô hàng trong kho.</p>}
      {page && page.items.length > 0 && <div className="table-scroll"><table>
        <thead><tr><th>Sản phẩm</th><th>Nguồn</th><th>Tình trạng</th><th>Nhập</th><th>Có thể bán</th><th>Giá bán lại</th></tr></thead>
        <tbody>{page.items.map((item) => <tr key={item.id}>
          <td><button className="text-button" type="button" disabled={pending} onClick={() => {
            if (item !== lot) { setCandidates([]); setLineId(0); setReserveRetry(null); setLot(item) }
          }}>{lotLabel(item)}</button></td><td>{sources[item.source]}</td><td>{conditions[item.condition]}</td>
          <td>{item.quantity}</td><td>{item.available}</td><td>{item.resale_price === null ? '—' : vnd.format(item.resale_price)}</td>
        </tr>)}</tbody>
      </table></div>}
      {Boolean(offset || page?.has_more) && <div className="actions">
        <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
        <button type="button" disabled={!page?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
      </div>}
      {lot && <div className="workspace-detail">
        <h3>Lô #{lot.id} · {lotLabel(lot)}</h3>
        <p>{conditions[lot.condition]} · Có thể bán {lot.available}</p>
        {lot.returned_shipment_id && <p>Hàng hoàn từ lần giao #{lot.returned_shipment_id}</p>}
        {lot.cancelled_order_id && <p>Hàng hủy đã kiểm từ đơn #{lot.cancelled_order_id}</p>}
        {lot.notes && <p className="preserve-lines">{lot.notes}</p>}
        {candidates.length > 0 && <form className="stacked-form" onSubmit={reserve}>
          <label>Giữ cho đơn chờ hàng<select value={lineId} onChange={(event) => setLineId(Number(event.target.value))}>
            <option value={0}>Chọn dòng đơn</option>
            {candidates.map((item) => <option key={item.id} value={item.id}>#{item.order_id} · {item.name || item.instagram} · Cần {item.remaining}</option>)}
          </select></label>
          <label>Số lượng giữ<input key={lineId} type="number" name="quantity" min={1} max={maximum} disabled={!lineId} required /></label>
          <button type="submit" disabled={!lineId || !maximum || pending}>Giữ hàng cho đơn</button>
        </form>}
      </div>}
    </section>
  )
}
