import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { productsRequest } from './catalogClient'
import { procurementRequest } from './procurementClient'

type Product = { id: number; sku: string; name: string }
type Variant = { id: number; color: string; size: string; style: string; active: boolean }
type Retry = { content: string; key: string }
export type Surplus = { id: number; product_id: number; variant_id: number | null; quantity: number; inspected: number;
  remaining: number; product_snapshot: { sku: string; name: string; attributes: string[] } }

function details(data: object, retry: Retry | null, onRetry: (next: Retry | null) => void): RequestInit {
  const content = JSON.stringify(data)
  const key = retry?.content === content ? retry.key : crypto.randomUUID()
  onRetry({ content, key })
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
    body: JSON.stringify({ ...data, request_id: key }) }
}

export function PlaceSurplus({ onSaved }: { onSaved: (id: number) => void }) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [products, setProducts] = useState<Product[]>([])
  const [productId, setProductId] = useState(0)
  const [variants, setVariants] = useState<Variant[] | null>([])
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const [retry, setRetry] = useState<Retry | null>(null)

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const filters = new URLSearchParams({ q: query, state: 'active' })
    productsRequest<{ items: Product[] }>(`?${filters}`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setProducts(data.items)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [open, query])

  useEffect(() => {
    if (!productId) return
    const controller = new AbortController()
    productsRequest<Variant[]>(`/${productId}/variants`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setVariants(data.filter((item) => item.active))
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [productId])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const payload = { supplier_ref: fields.get('supplier'), notes: fields.get('notes'), items: [{ product_id: productId,
      variant_id: Number(fields.get('variant')) || null, quantity: Number(fields.get('quantity')) }] }
    setPending(true)
    setMessage('')
    try {
      const result = await procurementRequest<{ id: number }>('/batches/surplus', details(payload, retry, setRetry))
      setRetry(null)
      setProductId(0)
      setVariants([])
      form.reset()
      setMessage(`Đã ghi nhận đợt đặt dư #${result.id}.`)
      onSaved(result.id)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể ghi nhận đợt đặt dư.')
    } finally {
      setPending(false)
    }
  }

  return <details className="workspace-detail" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>Đặt dư cho kho</summary>
    <form className="stacked-form" onSubmit={save}>
      <div className="form-grid">
        <label>Tìm sản phẩm<input value={query} maxLength={200} onChange={(event) => {
          setQuery(event.target.value); setProductId(0); setVariants([])
        }} disabled={pending} /></label>
        <label>Sản phẩm<select value={productId} onChange={(event) => {
          const next = Number(event.target.value); setProductId(next); setVariants(next ? null : [])
        }} disabled={pending}>
          <option value={0}>Chọn sản phẩm</option>
          {products.map((item) => <option key={item.id} value={item.id}>{item.sku} · {item.name}</option>)}
        </select></label>
        <label>Biến thể<select key={productId} name="variant" disabled={variants === null || pending}>
          <option value={0}>Sản phẩm gốc</option>
          {variants?.map((item) => <option key={item.id} value={item.id}>{[item.color, item.size, item.style].filter(Boolean).join(' · ')}</option>)}
        </select></label>
        <label>Số lượng đặt thêm<input type="number" name="quantity" min={1} max={99999} required disabled={pending} /></label>
        <label>Mã đơn nhà cung cấp<input name="supplier" maxLength={200} disabled={pending} /></label>
      </div>
      <label>Ghi chú<textarea rows={2} name="notes" maxLength={4000} disabled={pending} /></label>
      <button type="submit" disabled={!productId || variants === null || pending}>Ghi đợt đặt dư</button>
    </form>
    {message && <p role="status">{message}</p>}
  </details>
}

export function InspectSurplus({ item, onSaved }: { item: Surplus; onSaved: () => void }) {
  const [condition, setCondition] = useState('normal')
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [retry, setRetry] = useState<Retry | null>(null)
  const snapshot = item.product_snapshot

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const payload = { source: 'surplus', surplus_purchase_id: item.id, product_id: item.product_id, variant_id: item.variant_id,
      condition, quantity: Number(fields.get('quantity')), resale_price: condition === 'damaged' ? null : Number(fields.get('price')),
      notes: fields.get('notes'), inspected: fields.has('inspected') }
    setPending(true)
    setMessage('')
    try {
      const response = await fetch('/api/inventory', details(payload, retry, setRetry))
      const data = await response.json()
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Không thể lưu số lượng nhập kho.')
      setRetry(null)
      form.reset()
      setMessage(`Đã nhập lô kho #${data.id}.`)
      onSaved()
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể nhập kho hàng dư.')
    } finally {
      setPending(false)
    }
  }

  return <div className="workspace-detail">
    <h4>{[snapshot.sku, snapshot.name, ...snapshot.attributes].join(' · ')}</h4>
    <p>Dòng đặt dư #{item.id} · Đặt {item.quantity} · Đã nhập kho {item.inspected} · Còn chờ {item.remaining}</p>
    {message && <p role="status">{message}</p>}
    {item.remaining > 0 && <form className="stacked-form" onSubmit={save}>
      <div className="form-grid">
        <label>Số lượng đã nhận<input type="number" name="quantity" min={1} max={item.remaining} required disabled={pending} /></label>
        <label>Tình trạng<select value={condition} onChange={(event) => setCondition(event.target.value)} disabled={pending}>
          <option value="normal">Bán thường</option><option value="sale">Sale hoặc thanh lý</option><option value="damaged">Hỏng</option>
        </select></label>
        {condition !== 'damaged' && <label>Giá bán lại (VND)<input name="price" type="number" min={0}
          max={Number.MAX_SAFE_INTEGER} required disabled={pending} /></label>}
      </div>
      <label>Mã kiện hoặc ghi chú<input name="notes" maxLength={4000} disabled={pending} /></label>
      <label className="check-label"><input type="checkbox" name="inspected" required disabled={pending} /> Đã kiểm hàng thực nhận</label>
      <button type="submit" disabled={pending}>Nhập kho hàng dư</button>
    </form>}
  </div>
}
