import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { vnd } from './catalogClient'
import type { Amounts, Shipment } from './ShippingPanel'

type Part = { position: number; sku: string; name: string; color: string | null; size: string | null;
  style: string | null; ready: number; unallocated: number }
type OrderSet = { order_item_id: number; order_id: number; customer_id: number; customer_name: string;
  set_name: string; parts: Part[]; remaining_value: number }
type Address = { id: number; recipient_name: string; recipient_phone: string | null; address: string }
type Quote = Amounts & { remaining_set_value: number }
const endpoint = '/api/shipments/set-components'

export default function SetShipmentsPanel({ request, post, refresh, renderQuote, onSaved }: {
  request: <T>(path: string, init?: RequestInit) => Promise<T>;
  post: (payload: object) => RequestInit; refresh: number;
  renderQuote: (amounts: Amounts) => ReactNode; onSaved: (shipment: Shipment) => void;
}) {
  const [visible, setVisible] = useState(false)
  const [sets, setSets] = useState<OrderSet[] | null>(null)
  const [lineId, setLineId] = useState(0)
  const [position, setPosition] = useState(-1)
  const [quantity, setQuantity] = useState(1)
  const [quote, setQuote] = useState<Quote | null>(null)
  const [recipient, setRecipient] = useState({ name: '', phone: '', address: '' })
  const [addresses, setAddresses] = useState<Address[]>([])
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [previous, setPrevious] = useState<{ data: string; key: string } | null>(null)
  const line = sets?.find((item) => item.order_item_id === lineId)
  const part = line?.parts.find((item) => item.position === position)
  const customerId = line?.customer_id
  const last = part && line?.parts.reduce((sum, value) => sum + value.unallocated, 0) === quantity

  useEffect(() => {
    if (!visible) return
    const controller = new AbortController()
    request<OrderSet[]>(`${endpoint}/ready`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setSets(data)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [request, refresh, visible])

  useEffect(() => {
    if (!customerId) return
    const controller = new AbortController()
    request<{ addresses: Address[] }>(`/api/customers/${customerId}`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setAddresses(data.addresses) })
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [customerId, request])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!line || !part) return
    const form = event.currentTarget
    const values = new FormData(form)
    const payload = { order_item_id: lineId, component_position: position, quantity,
      goods_value: last || values.get('goods') === '' ? null : Number(values.get('goods')),
      shipping_fee: values.get('ship') === '' ? null : Number(values.get('ship')),
      service_fee: Number(values.get('service')), deposit_applied: Number(values.get('deposit')),
      customer_requested_split: values.has('split') }
    const prepare = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'prepare'
    setPending(true)
    setMessage('')
    try {
      if (!prepare) {
        setQuote(await request<Quote>(`${endpoint}/quote`, post(payload)))
        return
      }
      if (!quote || !window.confirm(`Soạn thành phần đã chọn với COD ${vnd.format(quote.cod)}?`)) return
      const data = { ...payload, expected_goods: quote.goods, expected_cod: quote.cod, recipient_name: recipient.name,
        recipient_phone: recipient.phone, address: recipient.address, service_pending: values.has('service_pending') }
      const fingerprint = JSON.stringify(data)
      const key = previous?.data === fingerprint ? previous.key : crypto.randomUUID()
      setPrevious({ data: fingerprint, key })
      const saved = await request<Shipment>(endpoint, post({ ...data, request_id: key }))
      setPrevious(null)
      setLineId(0)
      setPosition(-1)
      setQuantity(1)
      setQuote(null)
      setAddresses([])
      setRecipient({ name: '', phone: '', address: '' })
      form.reset()
      setMessage(`Đã tạo lần giao thành phần set #${saved.id}.`)
      onSaved(saved)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể soạn thành phần set.')
    } finally {
      setPending(false)
    }
  }

  return <details className="workspace-detail" onToggle={(event) => setVisible(event.currentTarget.open)}>
    <summary>Giao trước thành phần của set</summary>
    {message && <p role="status">{message}</p>}
    {sets?.length === 0 && <p>Chưa có thành phần set đủ điều kiện kiểm hàng.</p>}
    {sets && sets.length > 0 && <form className="stacked-form" onSubmit={submit} onChange={() => setQuote(null)}>
      <div className="form-grid">
        <label>Set trong đơn<select value={lineId} disabled={pending} onChange={(event) => {
          setLineId(Number(event.target.value)); setPosition(-1); setQuantity(1); setAddresses([])
          setRecipient({ name: '', phone: '', address: '' })
        }}><option value={0}>Chọn set</option>
          {sets.map((item) => <option key={item.order_item_id} value={item.order_item_id}>
            Đơn #{item.order_id} · {item.customer_name} · {item.set_name}
          </option>)}
        </select></label>
        {line && <label>Thành phần<select value={position} disabled={pending} onChange={(event) => {
          setPosition(Number(event.target.value)); setQuantity(1)
        }}><option value={-1}>Chọn thành phần</option>
          {line.parts.filter((item) => item.ready > 0).map((item) => <option key={item.position} value={item.position}>
            {[item.sku, item.name, item.color, item.size, item.style].filter(Boolean).join(' · ')} · Có {item.ready}
          </option>)}
        </select></label>}
        {part && line && <>
          <label>Số lượng giao<input type="number" min={1} max={part.ready} value={quantity} required
            onChange={(event) => setQuantity(Number(event.target.value))} /></label>
          {!last && <label>Giá trị giao lần này (VND)<input key={position} type="number" name="goods" min={0}
            max={line.remaining_value} required /></label>}
        </>}
      </div>
      {part && line && <>
        <p>Giá trị set chưa phân bổ {vnd.format(line.remaining_value)}{last && ' · Thành phần cuối dùng phần còn lại'}</p>
        {addresses.length > 0 && <label>Địa chỉ đã lưu<select defaultValue="" onChange={(event) => {
          const value = addresses.find((item) => item.id === Number(event.target.value))
          if (value) setRecipient({ name: value.recipient_name, phone: value.recipient_phone ?? '', address: value.address })
        }}><option value="">Chọn địa chỉ</option>{addresses.map((item) => <option key={item.id} value={item.id}>{item.address}</option>)}</select></label>}
        <div className="form-grid">
          <label>Người nhận<input value={recipient.name} required maxLength={200} onChange={(event) => setRecipient({ ...recipient, name: event.target.value })} /></label>
          <label>Điện thoại người nhận<input value={recipient.phone} type="tel" required maxLength={32} onChange={(event) => setRecipient({ ...recipient, phone: event.target.value })} /></label>
          <label>Địa chỉ<textarea value={recipient.address} required maxLength={1000} onChange={(event) => setRecipient({ ...recipient, address: event.target.value })} /></label>
          <label>Phí ship (VND)<input name="ship" type="number" min={0} placeholder="18.000 mặc định" /></label>
          <label>Phí dịch vụ ngoài (VND)<input name="service" type="number" min={0} defaultValue={0} /></label>
          <label>Trừ cọc (VND)<input name="deposit" type="number" min={0} defaultValue={0} /></label>
        </div>
        <label className="check-label"><input type="checkbox" name="split" /> Khách yêu cầu giao trước</label>
        <label className="check-label"><input type="checkbox" name="service_pending" /> Còn dịch vụ ngoài chưa hoàn thành</label>
        {quote && <>{renderQuote(quote)}<p>Giá trị set còn lại {vnd.format(quote.remaining_set_value)}</p></>}
        <div className="actions">
          <button type="submit" disabled={pending} value="quote" formNoValidate>Tính COD thành phần</button>
          <button type="submit" disabled={pending || !quote} value="prepare">Tạo phiếu soạn</button>
        </div>
      </>}
    </form>}
  </details>
}
