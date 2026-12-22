import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import ExcelImportPreview from './ExcelImportPreview'
import OrderAmendments from './OrderAmendments'
import ProductImageSearch from './ProductImageSearch'
import { productsRequest, vnd } from './catalogClient'

type CustomerOption = { id: number; name: string; instagram: string | null }
type ProductOption = { id: number; sku: string; name: string; sale_price: number }
type VariantOption = { id: number; color: string; size: string; style: string; active: boolean; effective_price: number }
type Line = { id: number; product_id: number; variant_id: number | null; quantity: number; unit_price: number;
  line_discount: number; notes: string; purchased_remaining?: number;
  sale_class: 'normal' | 'sale' | null;
  product_snapshot: { sku: string; name: string; attributes: string[]; set?: object | null } }
type Summary = { id: number; status: 'draft' | 'confirmed' | 'completed' | 'cancelled'; customer_name: string;
  customer_instagram: string | null; total_amount: number; confirmed_at: number | null }
export type Order = Summary & { customer_id: number; notes: string; order_discount: number; required_deposit: number | null;
  received_deposit: number; items: Line[]; version: number; gross_amount: number; line_discount_total: number;
  cancellation: { reason: string; disposition: 'refund' | 'held_outside' | 'forfeit'; amount: number; refund_at: number | null } | null;
  forfeited_deposit: number;
  partial_cancellations: { id: number; product_name: string; quantity: number; forfeited_deposit: number; reason: string }[];
  payments: { id: number; amount: number; recorded_at: number }[] }
type OrderPage = { items: Summary[]; has_more: boolean }
type TrashItem = Pick<Summary, 'id' | 'customer_name' | 'customer_instagram'> & { trashed_at: number; expires_at: number }

const statusLabels = { draft: 'Bản nháp', confirmed: 'Chờ hàng', completed: 'Hoàn thành', cancelled: 'Đã hủy' }

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, { cache: 'no-store', ...options })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  const data = await response.json()
  if (!response.ok) {
    throw new Error((typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg) || 'Không thể xử lý yêu cầu đơn hàng.')
  }
  return data
}

function write(method: 'PUT' | 'POST', payload: object): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    signal: AbortSignal.timeout(10000) }
}

function customerName(item: Pick<Summary, 'customer_name' | 'customer_instagram'>) {
  return item.customer_name || (item.customer_instagram ? `@${item.customer_instagram}` : 'Khách hàng')
}

function lineName(line: Line) {
  const { sku, name, attributes } = line.product_snapshot
  return [sku, name, ...attributes].join(' · ')
}

const moneyDate = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short' })
const inputDate = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short' })
const depositDisposition = { refund: 'Đã hoàn tiền', held_outside: 'Khách giữ lại cho lần sau', forfeit: 'Shop giữ cọc sau khi đã đặt hàng' }

function OrderCancellation({ order, onSaved }: { order: Order; onSaved: (order: Order) => void }) {
  const [disposition, setDisposition] = useState<keyof typeof depositDisposition>('refund')
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const cancellation = order.cancellation

  async function cancel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!window.confirm(`Xác nhận hủy toàn bộ đơn #${order.id}?`)) return
    const fields = new FormData(event.currentTarget)
    setPending(true)
    setMessage('')
    try {
      onSaved(await request<Order>(`/api/orders/${order.id}/cancel`, write('POST', {
        version: order.version, reason: fields.get('reason'), disposition,
        refunded_on: disposition === 'refund' ? fields.get('refunded_on') : null,
      })))
    } catch (failure) {
      setMessage(failure instanceof Error ? failure.message : 'Không thể hủy đơn.')
    } finally {
      setPending(false)
    }
  }

  if (cancellation) return <div className="workspace-detail">
    <h4>Thông tin hủy đơn</h4>
    <p>{depositDisposition[cancellation.disposition]} · {vnd.format(cancellation.amount)}</p>
    {cancellation.refund_at !== null && <p>Ngày hoàn {moneyDate.format(cancellation.refund_at * 1000)}</p>}
    <p className="preserve-lines">{cancellation.reason}</p>
  </div>
  if (order.status !== 'confirmed') return null

  return <details className="workspace-detail">
    <summary>Hủy toàn bộ đơn</summary>
    <form className="stacked-form" onSubmit={cancel}>
      <label>Lý do hủy<textarea name="reason" rows={2} maxLength={4000} required disabled={pending} /></label>
      <label>Xử lý cọc còn lại ({vnd.format(order.received_deposit - order.forfeited_deposit)})<select value={disposition}
        onChange={(event) => setDisposition(event.target.value as keyof typeof depositDisposition)} disabled={pending}>
        {Object.entries(depositDisposition).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      {disposition === 'refund' && <label>Ngày đã hoàn tiền<input name="refunded_on" type="date" required
        defaultValue={inputDate.format(Date.now())} max={inputDate.format(Date.now())} disabled={pending} /></label>}
      {message && <p className="form-error" role="alert">{message}</p>}
      <button type="submit" disabled={pending}>Xác nhận hủy đơn</button>
    </form>
  </details>
}

function PartialCancellations({ order, onSaved }: { order: Order; onSaved: (order: Order) => void }) {
  const [lineId, setLineId] = useState(0)
  const [count, setCount] = useState(1)
  const [held, setHeld] = useState(0)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const [retry, setRetry] = useState<{ fingerprint: string; key: string } | null>(null)
  const choices = order.items.filter((line) => !line.product_snapshot.set && (line.purchased_remaining ?? 0) > 0)
  const line = choices.find((row) => row.id === lineId)
  const remainingDeposit = order.received_deposit - order.forfeited_deposit

  async function cancel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!line || !window.confirm(`Hủy ${count} món đã đặt và ghi nhận giữ ${vnd.format(held)} tiền cọc?`)) return
    const form = event.currentTarget
    const values = new FormData(form)
    const payload = { version: order.version, order_item_id: line.id, quantity: count, forfeited_deposit: held,
      remaining_line_discount: Number(values.get('line_discount')), remaining_order_discount: Number(values.get('order_discount')),
      reason: values.get('reason') }
    const fingerprint = JSON.stringify(payload)
    const requestId = retry?.fingerprint === fingerprint ? retry.key : crypto.randomUUID()
    setRetry({ fingerprint, key: requestId })
    setPending(true)
    setMessage('')
    try {
      const result = await request<Order>(`/api/orders/${order.id}/partial-cancellations`, write('POST', { ...payload, request_id: requestId }))
      setLineId(0)
      setHeld(0)
      setRetry(null)
      setMessage('Đã hủy phần hàng đã chọn.')
      onSaved(result)
    } catch (failure) {
      setMessage(failure instanceof Error ? failure.message : 'Không thể hủy phần hàng đã chọn.')
    } finally {
      setPending(false)
    }
  }

  if (!order.partial_cancellations.length && (order.status !== 'confirmed' || !choices.length)) return null
  return <details className="workspace-detail">
    <summary>Hủy một phần hàng đã đặt</summary>
    {message && <p role="status">{message}</p>}
    {order.partial_cancellations.length > 0 && <ul>{order.partial_cancellations.map((item) => <li key={item.id}>
      {item.product_name} · {item.quantity} đã hủy · Giữ cọc {vnd.format(item.forfeited_deposit)} · {item.reason}
    </li>)}</ul>}
    {order.status === 'confirmed' && choices.length > 0 && <form className="stacked-form" onSubmit={cancel} key={order.version}>
      <label>Sản phẩm đã đặt<select value={lineId} onChange={(event) => {
        setLineId(Number(event.target.value)); setCount(1); setHeld(Math.min(50_000, remainingDeposit))
      }} disabled={pending}>
        <option value={0}>Chọn dòng đơn</option>
        {choices.map((item) => <option key={item.id} value={item.id}>{lineName(item)} · Đã đặt {item.purchased_remaining}</option>)}
      </select></label>
      {line && <div className="form-grid" key={line.id}>
        <label>Số lượng hủy<input type="number" min={1} max={Math.min(line.quantity, line.purchased_remaining ?? 0)} value={count}
          required onChange={(event) => {
            const quantity = Number(event.target.value); setCount(quantity); setHeld(Math.min(quantity * 50_000, remainingDeposit))
          }} /></label>
        <label>Cọc giữ lại (VND)<input type="number" min={0} max={remainingDeposit} value={held} required
          onChange={(event) => setHeld(Number(event.target.value))} /></label>
        <label>Giảm giá còn lại của dòng<input type="number" name="line_discount" min={0} defaultValue={0} required /></label>
        <label>Giảm giá còn lại toàn đơn<input type="number" name="order_discount" min={0} defaultValue={order.order_discount} required /></label>
      </div>}
      <label>Lý do hủy<textarea name="reason" rows={2} maxLength={4000} disabled={pending} required /></label>
      <button type="submit" disabled={pending || !line}>Xác nhận hủy một phần</button>
    </form>}
  </details>
}

function OrderPayments({ order, onSaved }: { order: Order; onSaved: (order: Order) => void }) {
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [previous, setPrevious] = useState<{ payload: string; key: string } | null>(null)

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const amount = Number(fields.get('amount'))
    if (!Number.isSafeInteger(amount) || amount < 1) { setMessage('Nhập số tiền thực nhận bằng số nguyên VND.'); return }
    const values = { amount, received_on: fields.get('received_on') }
    const fingerprint = JSON.stringify(values)
    const key = previous?.payload === fingerprint ? previous.key : crypto.randomUUID()
    setPrevious({ payload: fingerprint, key })
    setPending(true)
    setMessage('')
    try {
      onSaved(await request<Order>(`/api/orders/${order.id}/payments`, write('POST', { ...values, request_id: key })))
      setPrevious(null)
      setMessage('Đã ghi nhận tiền vào.')
      form.reset()
    } catch (failure) {
      setMessage(failure instanceof Error ? failure.message : 'Không thể ghi nhận tiền vào.')
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="workspace-detail">
      <h4>Các lần nhận tiền</h4>
      {order.payments.length ? <ul>{order.payments.map((payment) => <li key={payment.id}>
        {moneyDate.format(payment.recorded_at * 1000)} · {vnd.format(payment.amount)}
      </li>)}</ul> : <p>Chưa có giao dịch thu tiền.</p>}
      {message && <p role="status">{message}</p>}
      {(order.status === 'confirmed' || order.status === 'completed') && <form className="stacked-form" onSubmit={save}>
        <div className="form-grid">
          <label>Số tiền thực nhận (VND)<input type="number" name="amount" min={1} max={Number.MAX_SAFE_INTEGER} required disabled={pending} /></label>
          <label>Ngày nhận<input type="date" name="received_on" defaultValue={inputDate.format(Date.now())}
            max={inputDate.format(Date.now())} required disabled={pending} /></label>
        </div>
        <button type="submit" disabled={pending}>Ghi thêm tiền thực nhận</button>
      </form>}
    </div>
  )
}

function DraftEditor({ draft, onSaved, onClose, onDiscarded }: {
  draft: Order | null; onSaved: (order: Order) => void; onClose: () => void; onDiscarded: () => void
}) {
  const [customers, setCustomers] = useState<CustomerOption[]>([])
  const [customerQuery, setCustomerQuery] = useState('')
  const [customerId, setCustomerId] = useState(draft?.customer_id ?? 0)
  const [products, setProducts] = useState<ProductOption[]>([])
  const [productQuery, setProductQuery] = useState('')
  const [productId, setProductId] = useState(0)
  const [variants, setVariants] = useState<VariantOption[] | null>([])
  const [variantId, setVariantId] = useState(0)
  const [lines, setLines] = useState<Line[]>(draft?.items ?? [])
  const [orderDiscount, setOrderDiscount] = useState(draft?.order_discount ?? 0)
  const [notes, setNotes] = useState(draft?.notes ?? '')
  const [dirty, setDirty] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const gross = lines.reduce((sum, line) => sum + line.quantity * line.unit_price, 0)
  const total = gross - orderDiscount - lines.reduce((sum, line) => sum + line.line_discount, 0)

  useEffect(() => {
    const controller = new AbortController()
    request<{ items: CustomerOption[] }>(`/api/customers?${new URLSearchParams({ q: customerQuery })}`, { signal: controller.signal })
      .then(({ items }) => { if (!controller.signal.aborted) setCustomers(items) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [customerQuery])

  useEffect(() => {
    const controller = new AbortController()
    const filters = new URLSearchParams({ q: productQuery, state: 'active' })
    productsRequest<{ items: ProductOption[] }>(`?${filters}`, { signal: controller.signal })
      .then(({ items }) => { if (!controller.signal.aborted) setProducts(items) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [productQuery])

  useEffect(() => {
    if (!productId) return
    const controller = new AbortController()
    productsRequest<VariantOption[]>(`/${productId}/variants`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setVariants(data.filter((item) => item.active)) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [productId])

  function addLine() {
    const product = products.find((item) => item.id === productId)
    if (!product) return
    const variant = variants?.find((item) => item.id === variantId)
    setLines([...lines, { id: Math.min(0, ...lines.map((item) => item.id)) - 1,
      product_id: product.id, variant_id: variant?.id ?? null, quantity: 1, unit_price: variant?.effective_price ?? product.sale_price,
      line_discount: 0, sale_class: 'normal', notes: '', product_snapshot: { sku: product.sku, name: product.name,
        attributes: variant ? [variant.color, variant.size, variant.style].filter(Boolean) : [] } }])
    setDirty(true)
  }

  function editLine(id: number, changes: Partial<Line>) {
    setLines(lines.map((line) => line.id === id ? { ...line, ...changes } : line))
    setDirty(true)
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setPending(true)
    try {
      const payload = { customer_id: customerId, order_discount: orderDiscount, notes, version: draft?.version ?? null,
        items: lines.map(({ product_id, variant_id, quantity, unit_price, line_discount, sale_class, notes: lineNotes }) => ({
          product_id, variant_id, quantity, unit_price, line_discount, sale_class, notes: lineNotes,
        })) }
      onSaved(await request<Order>('/api/orders/draft', write('PUT', payload)))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể lưu bản nháp.')
    } finally {
      setPending(false)
    }
  }

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!draft || dirty) return
    const amount = Number(new FormData(event.currentTarget).get('deposit'))
    if (!Number.isSafeInteger(amount) || amount < 0) { setError('Nhập tiền cọc bằng số nguyên VND.'); return }
    if (!window.confirm('Xác nhận chốt đơn và ghi nhận tiền cọc thực nhận?')) return
    setPending(true)
    setError('')
    try {
      onSaved(await request<Order>(`/api/orders/${draft.id}/confirm`, write('POST', { version: draft.version, received_deposit: amount })))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể chốt đơn.')
    } finally {
      setPending(false)
    }
  }

  async function discard() {
    if (!draft || !window.confirm(`Đưa bản nháp #${draft.id} vào thùng rác trong 30 ngày?`)) return
    setPending(true)
    setError('')
    try {
      await request(`/api/orders/${draft.id}/draft?version=${draft.version}`, { method: 'DELETE', signal: AbortSignal.timeout(10000) })
      onDiscarded()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể bỏ bản nháp.')
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="workspace-detail">
      <h3>{draft ? `Đơn nháp #${draft.id}` : 'Thêm đơn hàng mới'}</h3>
      {error && <p className="form-error" role="alert">{error}</p>}
      <ProductImageSearch activeOnly onSelect={(product) => {
        setProducts((items) => [product, ...items.filter((item) => item.id !== product.id)])
        setProductQuery(product.sku)
        if (product.id !== productId) { setProductId(product.id); setVariantId(0); setVariants(null) }
      }} />
      <form className="stacked-form" onSubmit={save}>
        <div className="form-grid">
          <label>Tìm khách hàng<input value={customerQuery} maxLength={200} onChange={(event) => setCustomerQuery(event.target.value)} /></label>
          <label>Khách hàng<select value={customerId} onChange={(event) => { setCustomerId(Number(event.target.value)); setDirty(true) }} required>
            <option value="">Chọn khách hàng</option>
            {customerId !== 0 && !customers.some((item) => item.id === customerId) && (
              <option value={customerId}>{draft?.customer_id === customerId ? customerName(draft) : `Khách #${customerId}`}</option>
            )}
            {customers.map((item) => <option value={item.id} key={item.id}>{item.name || `Khách #${item.id}`}{item.instagram && ` · @${item.instagram}`}</option>)}
          </select></label>
          <label>Tìm sản phẩm<input value={productQuery} maxLength={200} onChange={(event) => {
            setProductQuery(event.target.value); setProductId(0); setVariantId(0); setVariants([])
          }} /></label>
          <label>Sản phẩm<select value={productId} onChange={(event) => {
            const next = Number(event.target.value); setProductId(next); setVariantId(0); setVariants(next ? null : [])
          }}>
            <option value={0}>Chọn sản phẩm</option>
            {products.map((item) => <option value={item.id} key={item.id}>{item.sku} · {item.name}</option>)}
          </select></label>
          {Boolean(productId) && <label>Biến thể<select value={variantId} disabled={variants === null}
            onChange={(event) => setVariantId(Number(event.target.value))}>
            <option value={0}>Sản phẩm gốc</option>
            {variants?.map((variant) => <option key={variant.id} value={variant.id}>{[variant.color, variant.size, variant.style].filter(Boolean).join(' · ')}</option>)}
          </select></label>}
        </div>
        <button type="button" disabled={!productId || variants === null || pending} onClick={addLine}>Thêm dòng sản phẩm</button>
        {lines.length > 0 && <div className="table-scroll"><table>
          <thead><tr><th>Sản phẩm</th><th>Số lượng</th><th>Đơn giá (VND)</th><th>Giảm dòng (VND)</th><th>Phân loại</th><th>Ghi chú</th><th>Thao tác</th></tr></thead>
          <tbody>{lines.map((line) => (
            <tr key={line.id}>
              <td>{lineName(line)}</td>
              <td><input aria-label={`Số lượng ${lineName(line)}`} type="number" min={1} max={999} required value={line.quantity}
                onChange={(event) => editLine(line.id, { quantity: Number(event.target.value) })} /></td>
              <td><input aria-label={`Đơn giá ${lineName(line)}`} type="number" min={0} max={Number.MAX_SAFE_INTEGER} required value={line.unit_price}
                onChange={(event) => editLine(line.id, { unit_price: Number(event.target.value) })} /></td>
              <td><input aria-label={`Giảm giá ${lineName(line)}`} type="number" min={0} max={Number.MAX_SAFE_INTEGER} required value={line.line_discount}
                onChange={(event) => editLine(line.id, { line_discount: Number(event.target.value) })} /></td>
              <td><select value={line.sale_class ?? ''} aria-label={`Phân loại ${lineName(line)}`} onChange={(event) =>
                editLine(line.id, { sale_class: event.target.value === 'sale' ? 'sale' : 'normal' })}>
                {line.sale_class === null && <option value="" disabled>Chưa phân loại</option>}
                <option value="normal">Hàng thường</option><option value="sale">Hàng sale</option>
              </select></td>
              <td><input aria-label={`Ghi chú ${lineName(line)}`} value={line.notes} maxLength={4000}
                onChange={(event) => editLine(line.id, { notes: event.target.value })} /></td>
              <td><button type="button" className="text-button" disabled={pending} onClick={() => {
                setLines(lines.filter((item) => item.id !== line.id)); setDirty(true)
              }}>Bỏ</button></td>
            </tr>
          ))}</tbody>
        </table></div>}
        <label>Giảm giá toàn đơn (VND)<input type="number" min={0} max={Number.MAX_SAFE_INTEGER} required value={orderDiscount}
          onChange={(event) => { setOrderDiscount(Number(event.target.value)); setDirty(true) }} /></label>
        <label>Ghi chú đơn hàng<textarea rows={3} maxLength={4000} value={notes}
          onChange={(event) => { setNotes(event.target.value); setDirty(true) }} /></label>
        <p>Tổng tiền hàng sau giảm {vnd.format(total)}</p>
        <div className="actions">
          <button type="submit" disabled={pending || !customerId}>Lưu nháp</button>
          <button type="button" disabled={pending} onClick={onClose}>Đóng</button>
          {draft && <button type="button" disabled={pending} onClick={() => void discard()}>Chuyển vào thùng rác</button>}
        </div>
      </form>
      {draft && !dirty && draft.items.length > 0 && (
        <form className="stacked-form workspace-detail" onSubmit={confirm}>
          <p>{draft.required_deposit === null ? 'Chưa đặt ngưỡng set giá trị cao. Admin xác nhận mức cọc thực nhận.'
            : `Cọc theo chính sách ${vnd.format(draft.required_deposit)}`}</p>
          <label>Tiền cọc thực nhận (VND)<input name="deposit" type="number" min={0} max={Number.MAX_SAFE_INTEGER} required
            placeholder="Nhập 0 nếu chưa nhận cọc" /></label>
          <button type="submit" disabled={pending}>Chốt đơn</button>
        </form>
      )}
    </div>
  )
}

export default function OrdersPanel({ openDraft = false, focusOrder = null }: { openDraft?: boolean; focusOrder?: number | null }) {
  const [page, setPage] = useState<OrderPage | null>(null)
  const [offset, setOffset] = useState(0)
  const [view, setView] = useState<{ mode: 'closed' | 'loading' } | { mode: 'open'; order: Order | null }>({ mode: 'closed' })
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [trashOpen, setTrashOpen] = useState(false)
  const [trash, setTrash] = useState<TrashItem[] | null>(null)
  const [restoring, setRestoring] = useState(false)
  const [exportStatus, setExportStatus] = useState('all')

  useEffect(() => {
    const target = focusOrder !== null ? String(focusOrder) : openDraft ? 'draft' : null
    if (target === null) return
    const controller = new AbortController()
    setView({ mode: 'loading' })
    request<Order | null>(`/api/orders/${target}`, { signal: controller.signal }).then((order) => {
      if (!controller.signal.aborted) setView({ mode: 'open', order })
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) { setError(failure.message); setView({ mode: 'closed' }) }
    })
    return () => controller.abort()
  }, [openDraft, focusOrder])

  useEffect(() => {
    const controller = new AbortController()
    request<OrderPage>(`/api/orders?offset=${offset}`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setPage(data)
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [offset, refresh])

  useEffect(() => {
    if (!trashOpen) return
    const controller = new AbortController()
    request<TrashItem[]>('/api/orders/trash', { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setTrash(data)
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [trashOpen, refresh])

  async function open(path: string) {
    setView({ mode: 'loading' })
    setError('')
    try {
      setView({ mode: 'open', order: await request<Order | null>(`/api/orders/${path}`, { signal: AbortSignal.timeout(10000) }) })
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể mở đơn.')
      setView({ mode: 'closed' })
    }
  }

  function saved(order: Order) {
    setView({ mode: 'open', order })
    setRefresh((value) => value + 1)
  }

  async function restore(id: number) {
    setRestoring(true)
    setError('')
    try {
      saved(await request<Order>(`/api/orders/trash/${id}/restore`, write('POST', {})))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể khôi phục bản nháp.')
    } finally {
      setRestoring(false)
    }
  }

  const order = view.mode === 'open' ? view.order : null
  return (
    <section className="panel workspace-panel" aria-labelledby="orders-title">
      <h2 id="orders-title">Đơn hàng</h2>
      <button type="button" disabled={view.mode === 'loading'} onClick={() => void open('draft')}>
        {page?.items.some((item) => item.status === 'draft') ? 'Mở bản nháp' : 'Thêm đơn hàng mới'}
      </button>
      <details className="workspace-detail">
        <summary>Xuất Excel đơn hàng</summary>
        <div className="inline-form">
          <label>Trạng thái trong file <select value={exportStatus} onChange={(event) => setExportStatus(event.target.value)}>
            <option value="all">Tất cả</option>
            {Object.entries(statusLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <a href={`/api/reports/orders.xlsx?${new URLSearchParams({ status: exportStatus })}`}>Tải Excel</a>
        </div>
      </details>
      <ExcelImportPreview />
      {error && <p className="form-error" role="alert">{error}</p>}
      {page && page.items.length === 0 && <p>Chưa có đơn hàng.</p>}
      {page && page.items.length > 0 && <div className="table-scroll"><table>
        <thead><tr><th>Mã đơn</th><th>Khách</th><th>Trạng thái</th><th>Tiền hàng sau giảm</th></tr></thead>
        <tbody>{page.items.map((item) => <tr key={item.id}>
          <td><button type="button" className="text-button" disabled={view.mode === 'loading'} onClick={() => void open(String(item.id))}>#{item.id}</button></td>
          <td>{customerName(item)}</td><td>{statusLabels[item.status]}</td><td>{vnd.format(item.total_amount)}</td>
        </tr>)}</tbody>
      </table></div>}
      {Boolean(offset || page?.has_more) && <div className="actions">
        <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
        <button type="button" disabled={!page?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
      </div>}
      {view.mode === 'open' && (!order || order.status === 'draft') && (
        <DraftEditor key={order ? `${order.id}:${order.version}` : 'new'} draft={order} onSaved={saved}
          onClose={() => setView({ mode: 'closed' })} onDiscarded={() => {
            setView({ mode: 'closed' }); setRefresh((value) => value + 1)
          }} />
      )}
      {order && order.status !== 'draft' && <div className="workspace-detail">
        <h3>Đơn #{order.id} · {customerName(order)}</h3>
        {order.confirmed_at && <p>Chốt lúc {new Date(order.confirmed_at * 1000).toLocaleString('vi-VN')}</p>}
        <dl>
          <div><dt>Tiền hàng trước giảm</dt><dd>{vnd.format(order.gross_amount)}</dd></div>
          <div><dt>Tổng tiền hàng sau giảm</dt><dd>{vnd.format(order.total_amount)}</dd></div>
          <div><dt>Cọc theo chính sách</dt><dd>{order.required_deposit === null ? 'Admin xác nhận' : vnd.format(order.required_deposit)}</dd></div>
          <div><dt>Cọc thực nhận</dt><dd>{vnd.format(order.received_deposit)}</dd></div>
          {order.forfeited_deposit > 0 && <div><dt>Cọc giữ lại do hủy một phần</dt><dd>{vnd.format(order.forfeited_deposit)}</dd></div>}
        </dl>
        <ul>{order.items.map((line) => <li key={line.id}>{lineName(line)} · {line.quantity} × {vnd.format(line.unit_price)}
          {line.sale_class === 'sale' && ' · Hàng sale'}
          {line.line_discount > 0 && ` · Giảm ${vnd.format(line.line_discount)}`}{line.notes && ` · ${line.notes}`}</li>)}</ul>
        {order.notes && <p className="preserve-lines">{order.notes}</p>}
        <OrderPayments key={order.id} order={order} onSaved={saved} />
        <OrderAmendments key={`amend-${order.id}`} order={order} onSaved={saved} />
        <PartialCancellations key={`partial-${order.id}`} order={order} onSaved={saved} />
        <OrderCancellation key={`cancel-${order.id}`} order={order} onSaved={saved} />
      </div>}
      <details className="workspace-detail" onToggle={(event) => setTrashOpen(event.currentTarget.open)}>
        <summary>Thùng rác đơn nháp</summary>
        {trash?.length === 0 && <p>Không có bản nháp còn thời hạn khôi phục.</p>}
        {trash && trash.length > 0 && <ul>{trash.map((item) => <li key={item.id} className="actions">
          <span>#{item.id} · {customerName(item)} · Khôi phục đến {moneyDate.format(item.expires_at * 1000)}</span>
          <button type="button" disabled={restoring} onClick={() => void restore(item.id)}>Khôi phục</button>
        </li>)}</ul>}
      </details>
    </section>
  )
}
