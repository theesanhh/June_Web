import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import type { Order } from './OrdersPanel'
import { productsRequest, vnd } from './catalogClient'

type Product = { id: number; sku: string; name: string; sale_price: number }
type Variant = { id: number; color: string; size: string; style: string; active: boolean; effective_price: number }
type Snapshot = { items: Order['items']; discount: number }
type Revision = { id: number; reason: string; created_at: number; previous: Snapshot; result: Snapshot }
type Amendments = { can_edit: boolean; locked: Record<number, number>; history: Revision[] }

const label = (item: Order['items'][number]) => [item.product_snapshot.sku, item.product_snapshot.name, ...item.product_snapshot.attributes].join(' · ')

async function read<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { cache: 'no-store', ...init })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  const data = await response.json()
  if (!response.ok) throw new Error((typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg) || 'Không thể sửa đơn hàng.')
  return data
}

export default function OrderAmendments({ order, onSaved }: { order: Order; onSaved: (order: Order) => void }) {
  const path = `/api/orders/${order.id}/amendments`
  const [visible, setVisible] = useState(false)
  const [status, setStatus] = useState<Amendments | null>(null)
  const [lineId, setLineId] = useState(0)
  const [remove, setRemove] = useState(false)
  const [query, setQuery] = useState('')
  const [products, setProducts] = useState<Product[]>([])
  const [productId, setProductId] = useState(0)
  const [variants, setVariants] = useState<Variant[] | null>([])
  const [price, setPrice] = useState(0)
  const [quantity, setQuantity] = useState(1)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)

  useEffect(() => {
    if (!visible) return
    const controller = new AbortController()
    read<Amendments>(path, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) setStatus(result)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [path, order.version, visible])

  useEffect(() => {
    if (!visible || !status?.can_edit) return
    const controller = new AbortController()
    productsRequest<{ items: Product[] }>(`?${new URLSearchParams({ q: query, state: 'active' })}`, { signal: controller.signal })
      .then(({ items }) => { if (!controller.signal.aborted) setProducts(items) })
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [query, visible, status?.can_edit])

  useEffect(() => {
    if (!productId) return
    const controller = new AbortController()
    productsRequest<Variant[]>(`/${productId}/variants`, { signal: controller.signal })
      .then((items) => { if (!controller.signal.aborted) setVariants(items.filter((variant) => variant.active)) })
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [productId])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const replacement = remove ? null : { product_id: productId, variant_id: Number(fields.get('variant')) || null,
      quantity, unit_price: price, line_discount: Number(fields.get('discount')), sale_class: fields.get('sale_class'), notes: fields.get('notes') }
    setMessage('')
    setPending(true)
    try {
      const result = await read<Order>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        signal: AbortSignal.timeout(10000), body: JSON.stringify({ version: order.version, line_id: lineId || null,
          replacement, order_discount: Number(fields.get('order_discount')), reason: fields.get('reason') }) })
      setLineId(0)
      setRemove(false)
      setProductId(0)
      setQuantity(1)
      setPrice(0)
      form.reset()
      setMessage('Đã lưu thay đổi đơn hàng.')
      onSaved(result)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể cập nhật đơn.')
    } finally {
      setPending(false)
    }
  }

  function editLine(id: number) {
    setLineId(id)
    setRemove(false)
    const line = order.items.find((item) => item.id === id)
    setQuantity(line ? Math.max(1, line.quantity - (status?.locked[id] ?? 0)) : 1)
  }

  return <details className="workspace-detail" onToggle={(event) => setVisible(event.currentTarget.open)}>
    <summary>Thay đổi sản phẩm và lịch sử đơn</summary>
    {message && <p role="status">{message}</p>}
    {status && !status.can_edit && <p>Các dòng còn có thể sửa sẽ xuất hiện khi đơn đang chờ hàng và chưa có lần giao.</p>}
    {status?.can_edit && <form className="stacked-form" key={order.version} onSubmit={save}>
      <label>Dòng đơn<select value={lineId} onChange={(event) => editLine(Number(event.target.value))}>
        <option value={0}>Thêm sản phẩm</option>
        {order.items.filter((item) => (status.locked[item.id] ?? 0) < item.quantity).map((item) => (
          <option key={item.id} value={item.id}>{label(item)} · Còn sửa {item.quantity - (status.locked[item.id] ?? 0)}</option>
        ))}
      </select></label>
      {lineId !== 0 && <label className="check-label"><input type="checkbox" checked={remove}
        onChange={(event) => setRemove(event.target.checked)} /> Bỏ phần chưa đặt hoặc giữ hàng</label>}
      {!remove && <div className="form-grid">
        <label>Tìm sản phẩm thay thế<input value={query} onChange={(event) => {
          setQuery(event.target.value); setProductId(0); setVariants([])
        }} maxLength={200} /></label>
        <label>Sản phẩm<select value={productId} onChange={(event) => {
          const next = Number(event.target.value); setProductId(next); setVariants(next ? null : [])
          setPrice(products.find((item) => item.id === next)?.sale_price ?? 0)
        }}><option value={0}>Chọn sản phẩm</option>
          {products.map((item) => <option key={item.id} value={item.id}>{item.sku} · {item.name}</option>)}
        </select></label>
        <label>Biến thể<select key={productId} name="variant" disabled={variants === null} onChange={(event) => {
          setPrice(variants?.find((item) => item.id === Number(event.target.value))?.effective_price
            ?? products.find((item) => item.id === productId)?.sale_price ?? 0)
        }}><option value={0}>Sản phẩm gốc</option>
          {variants?.map((item) => <option key={item.id} value={item.id}>{[item.color, item.size, item.style].filter(Boolean).join(' · ')}</option>)}
        </select></label>
        <label>Số lượng<input type="number" min={1} max={999} value={quantity} required
          onChange={(event) => setQuantity(Number(event.target.value))} /></label>
        <label>Giá bán (VND)<input type="number" min={0} max={Number.MAX_SAFE_INTEGER} required value={price}
          onChange={(event) => setPrice(Number(event.target.value))} /></label>
        <label>Giảm giá dòng (VND)<input type="number" name="discount" min={0} max={Number.MAX_SAFE_INTEGER} defaultValue={0} required /></label>
        <label>Phân loại<select key={`sale-${lineId}`} name="sale_class" defaultValue={order.items.find((line) => line.id === lineId)?.sale_class ?? 'normal'}>
          <option value="normal">Hàng thường</option><option value="sale">Hàng sale</option>
        </select></label>
        <label>Ghi chú dòng<input name="notes" maxLength={4000} /></label>
      </div>}
      <label>Giảm giá toàn đơn (VND)<input type="number" name="order_discount" min={0} max={Number.MAX_SAFE_INTEGER}
        defaultValue={order.order_discount} required /></label>
      <label>Lý do thay đổi<textarea name="reason" maxLength={4000} rows={2} required /></label>
      <button type="submit" disabled={pending || (!remove && (!productId || variants === null))}>Lưu thay đổi</button>
    </form>}
    {status && status.history.length > 0 && <ul>{status.history.map((entry) => <li key={entry.id}>
      <details><summary>{new Date(entry.created_at * 1000).toLocaleString('vi-VN')} · {entry.reason}</summary>
        {([['Trước khi sửa', entry.previous], ['Sau khi sửa', entry.result]] as const).map(([name, snapshot]) => <div key={name}>
          <h4>{name}</h4><ul>{snapshot.items.map((item) => <li key={item.id}>{label(item)} · {item.quantity} × {vnd.format(item.unit_price)}</li>)}</ul>
          <p>Giảm giá toàn đơn {vnd.format(snapshot.discount)}</p>
        </div>)}
      </details>
    </li>)}</ul>}
  </details>
}
