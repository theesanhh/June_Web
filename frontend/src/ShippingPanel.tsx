import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import SetShipmentsPanel from './SetShipmentsPanel'
import TrackingImport from './TrackingImport'
import { vnd } from './catalogClient'

type Snapshot = { sku: string; name: string; attributes: string[] }
type Ready = { id: number; order_id: number; primary_customer_id: number; customer_name: string;
  customer_instagram: string | null; ready: number; product_snapshot: Snapshot }
export type Amounts = { goods: number; line_discount: number; order_discount: number; shipping_fee: number; service_fee: number;
  deposit_applied: number; cod: number; excess_deposit: number; deposit_exceeds_recorded: boolean;
  deposit_previously_applied: boolean; freeship_eligible: boolean; freeship_units: number; split: boolean }
type ShipmentList = { id: number; status: string; recipient_name: string; cod: number }
export type Shipment = Omit<ShipmentList, 'cod'> & { recipient_phone: string; address: string; service_pending: boolean; amounts: Amounts;
  carrier: string | null; tracking_code: string | null; failure_source: 'customer' | 'carrier' | 'other' | null;
  failure_notes: string | null;
  buyers: { id: number; name: string; instagram: string | null }[];
  bom: { customer_id: number; counted: boolean; notes: string } | null;
  items: { order_item_id: number; order_id: number; quantity: number; product_snapshot: Snapshot; notes: string; parent_set?: string }[] }
type Address = { id: number; recipient_name: string; recipient_phone: string | null; address: string }

const statusLabels: Record<string, string> = { picking: 'Soạn hàng', packed: 'Đã đóng gói', dispatched: 'Đang giao',
  delivered: 'Đã giao', failed: 'Giao thất bại', returned: 'Đã hoàn' }
const failureLabels = { customer: 'Khách hàng', carrier: 'Hãng vận chuyển', other: 'Nguyên nhân khác' }

async function read<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { cache: 'no-store', ...init })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  const data = await response.json()
  if (!response.ok) throw new Error((typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg) || 'Không thể xử lý lần giao.')
  return data
}

function post(body: object): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    signal: AbortSignal.timeout(10000) }
}

const productLabel = (item: Snapshot) => [item.sku, item.name, ...item.attributes].join(' · ')

function ShipmentAmounts({ values }: { values: Amounts }) {
  return (
    <div>
      <dl>
        <div><dt>Tiền hàng trước giảm</dt><dd>{vnd.format(values.goods)}</dd></div>
        <div><dt>Giảm giá</dt><dd>{vnd.format(values.line_discount + values.order_discount)}</dd></div>
        <div><dt>Phí dịch vụ ngoài</dt><dd>{vnd.format(values.service_fee)}</dd></div>
        <div><dt>Phí vận chuyển</dt><dd>{vnd.format(values.shipping_fee)}{values.freeship_eligible && ' · Đủ điều kiện freeship'}</dd></div>
        <div><dt>Trừ cọc</dt><dd>{vnd.format(values.deposit_applied)}</dd></div>
        <div><dt>COD</dt><dd>{vnd.format(values.cod)}</dd></div>
      </dl>
      {values.deposit_exceeds_recorded && <p className="form-error">Cọc trừ vượt tiền đã ghi nhận của các đơn được chọn.</p>}
      {values.deposit_previously_applied && <p className="form-error">Đã trừ cọc ở một lần giao trước.</p>}
      {values.excess_deposit > 0 && <p className="form-error">Cọc trừ vượt số phải thu {vnd.format(values.excess_deposit)}.</p>}
    </div>
  )
}

function TransportControls({ shipment, pending, update }: {
  shipment: Shipment; pending: boolean; update: (action: string, payload?: object) => Promise<void>
}) {
  return (
    <div className="workspace-detail">
      <h4>Vận chuyển</h4>
      <p>{statusLabels[shipment.status]}{shipment.carrier && ` · ${shipment.carrier} · ${shipment.tracking_code}`}</p>
      {shipment.failure_source && <p>{failureLabels[shipment.failure_source]}{shipment.failure_notes && ` · ${shipment.failure_notes}`}</p>}
      {shipment.service_pending && <button type="button" disabled={pending} onClick={() => void update('service-completed')}>Xác nhận xong dịch vụ ngoài</button>}
      {shipment.status === 'packed' && !shipment.service_pending && <form className="stacked-form workspace-detail" onSubmit={(event) => {
        event.preventDefault()
        void update('dispatch', Object.fromEntries(new FormData(event.currentTarget)))
      }}>
        <div className="form-grid">
          <label>Hãng vận chuyển<input name="carrier" defaultValue={shipment.carrier ?? ''} maxLength={120} required disabled={pending} readOnly={Boolean(shipment.tracking_code)} /></label>
          <label>Mã vận đơn<input name="tracking_code" defaultValue={shipment.tracking_code ?? ''} maxLength={120} required disabled={pending} readOnly={Boolean(shipment.tracking_code)} /></label>
        </div>
        <button type="submit" disabled={pending}>Xác nhận bàn giao</button>
      </form>}
      {shipment.status === 'dispatched' && <>
        <button type="button" disabled={pending} onClick={() => {
          if (window.confirm('Xác nhận khách đã nhận hàng?')) void update('delivered')
        }}>Khách đã nhận</button>
        <details className="workspace-detail">
          <summary>Ghi nhận giao thất bại</summary>
          <form className="stacked-form" onSubmit={(event) => {
            event.preventDefault()
            void update('failed', Object.fromEntries(new FormData(event.currentTarget)))
          }}>
            <label>Nguyên nhân<select name="source" disabled={pending}>
              <option value="carrier">Hãng vận chuyển</option><option value="customer">Khách hàng</option>
              <option value="other">Nguyên nhân khác</option>
            </select></label>
            <label>Ghi chú<textarea name="notes" maxLength={4000} rows={2} disabled={pending} /></label>
            <button type="submit" disabled={pending}>Lưu kết quả giao thất bại</button>
          </form>
        </details>
      </>}
      {shipment.status === 'failed' && <button type="button" disabled={pending} onClick={() => {
        if (window.confirm('Xác nhận kiện hàng đã thực tế hoàn về?')) void update('returned')
      }}>Xác nhận hàng đã hoàn về</button>}
      {(shipment.status === 'failed' || shipment.status === 'returned') && <details className="workspace-detail">
        <summary>{shipment.bom ? (shipment.bom.counted ? 'Đã xác nhận tính bom' : 'Đã xác nhận không tính bom') : 'Xác nhận có tính bom hay không'}</summary>
        <form className="stacked-form" key={`${shipment.bom?.customer_id}:${shipment.bom?.counted}`} onSubmit={(event) => {
          event.preventDefault()
          const values = new FormData(event.currentTarget)
          void update('bom', { customer_id: Number(values.get('customer')), counted: values.get('counted') === 'yes', notes: values.get('notes') })
        }}>
          <label>Khách hàng<select name="customer" defaultValue={shipment.bom?.customer_id ?? shipment.buyers[0]?.id} required disabled={pending}>
            {shipment.buyers.map((buyer) => <option value={buyer.id} key={buyer.id}>{buyer.name || buyer.instagram || `Khách #${buyer.id}`}</option>)}
          </select></label>
          <label>Kết quả<select name="counted" defaultValue={shipment.bom?.counted ? 'yes' : 'no'} disabled={pending}>
            <option value="no">Không tính bom</option>
            <option value="yes" disabled={shipment.failure_source === 'carrier'}>Tính vào số lần bom</option>
          </select></label>
          <label>Ghi chú<textarea name="notes" defaultValue={shipment.bom?.notes} rows={2} maxLength={4000} disabled={pending} /></label>
          <button type="submit" disabled={pending}>Lưu quyết định</button>
        </form>
      </details>}
    </div>
  )
}

export default function ShippingPanel() {
  const [ready, setReady] = useState<Ready[] | null>(null)
  const [shipments, setShipments] = useState<{ items: ShipmentList[]; has_more: boolean } | null>(null)
  const [offset, setOffset] = useState(0)
  const [selection, setSelection] = useState<Record<number, number>>({})
  const [addresses, setAddresses] = useState<Address[]>([])
  const [recipient, setRecipient] = useState({ name: '', phone: '', address: '' })
  const [quote, setQuote] = useState<Amounts | null>(null)
  const [detail, setDetail] = useState<Shipment | null>(null)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [reload, setReload] = useState(0)
  const [previous, setPrevious] = useState<{ payload: string; key: string } | null>(null)
  const [exportIds, setExportIds] = useState<number[]>([])
  const [exportRetry, setExportRetry] = useState<{ ids: string; key: string } | null>(null)
  const chosen = (ready ?? []).filter((item) => selection[item.id] > 0)
  const buyers = new Set(chosen.map((item) => item.primary_customer_id))
  const buyerId = buyers.size === 1 ? chosen[0].primary_customer_id : null

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([read<Ready[]>('/api/shipments/ready', { signal: controller.signal }),
      read<{ items: ShipmentList[]; has_more: boolean }>(`/api/shipments?offset=${offset}`, { signal: controller.signal })])
      .then(([available, list]) => {
        if (!controller.signal.aborted) { setReady(available); setShipments(list) }
      }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [offset, reload])

  useEffect(() => {
    const controller = new AbortController()
    if (buyerId === null) { setAddresses([]); return }
    read<{ addresses: Address[] }>(`/api/customers/${buyerId}`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setAddresses(data.addresses) })
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [buyerId])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value')
    const form = event.currentTarget
    const fields = new FormData(form)
    const values = { items: chosen.map((item) => ({ order_item_id: item.id, quantity: selection[item.id] })),
      customer_requested_split: fields.has('split'), shipping_fee: fields.get('shipping_fee') === '' ? null : Number(fields.get('shipping_fee')),
      service_fee: Number(fields.get('service_fee')), deposit_applied: Number(fields.get('deposit')) }
    setPending(true)
    setMessage('')
    try {
      if (action !== 'prepare') {
        setQuote(await read<Amounts>('/api/shipments/quote', post(values)))
        return
      }
      if (!quote || !window.confirm(`Tạo lần giao với COD ${vnd.format(quote.cod)}?`)) return
      const payload = { ...values, expected_cod: quote.cod, recipient_name: recipient.name, recipient_phone: recipient.phone,
        address: recipient.address, service_pending: fields.has('service_pending') }
      const fingerprint = JSON.stringify(payload)
      const key = previous?.payload === fingerprint ? previous.key : crypto.randomUUID()
      setPrevious({ payload: fingerprint, key })
      const saved = await read<Shipment>('/api/shipments', post({ ...payload, request_id: key }))
      setDetail(saved)
      setPrevious(null)
      setSelection({})
      setQuote(null)
      setRecipient({ name: '', phone: '', address: '' })
      setOffset(0)
      setReload((value) => value + 1)
      form.reset()
      setMessage(`Đã tạo lần giao #${saved.id}.`)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể tính hoặc tạo lần giao.')
    } finally {
      setPending(false)
    }
  }

  async function open(id: number, action?: string, payload: object = {}) {
    setMessage('')
    setPending(true)
    try {
      setDetail(await read<Shipment>(`/api/shipments/${id}${action ? `/${action}` : ''}`,
        action ? { ...post(payload), method: action === 'bom' ? 'PUT' : 'POST' } : undefined))
      if (action) setReload((value) => value + 1)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể cập nhật lần giao.')
    } finally {
      setPending(false)
    }
  }

  async function exportExcel() {
    const ids = JSON.stringify([...exportIds].sort((left, right) => left - right))
    const key = exportRetry?.ids === ids ? exportRetry.key : crypto.randomUUID()
    setExportRetry({ ids, key })
    setPending(true)
    setMessage('')
    const send = (confirm: boolean) => fetch('/api/reports/shipments.xlsx', post({ request_id: key,
      shipment_ids: exportIds, confirm_reexport: confirm }))
    try {
      let response = await send(false)
      if (response.status === 409) {
        const body = await response.json()
        if (body.detail?.code !== 'reexport_required') throw new Error(body.detail || 'Không thể xuất Excel.')
        if (!window.confirm(`Lần giao ${body.detail.shipment_ids.map((id: number) => `#${id}`).join(', ')} đã xuất Excel. Xác nhận xuất lại?`)) return
        response = await send(true)
      }
      if (!response.ok) {
        const body = await response.json()
        throw new Error(typeof body.detail === 'string' ? body.detail : 'Không thể xuất Excel lần giao.')
      }
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = 'june-lan-giao-noi-bo.xlsx'
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 5000)
      setExportIds([])
      setExportRetry(null)
      setMessage('Đã xuất Excel lần giao nội bộ.')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể xuất Excel.')
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="panel workspace-panel" aria-labelledby="shipping-title">
      <h2 id="shipping-title">Soạn hàng và đóng gói</h2>
      {message && <p role="status">{message}</p>}
      <SetShipmentsPanel request={read} post={post} refresh={reload} renderQuote={(values) => <ShipmentAmounts values={values} />}
        onSaved={(shipment) => { setDetail(shipment); setOffset(0); setReload((value) => value + 1) }} />
      {ready?.length === 0 && <p>Chưa có hàng đã kiểm tốt để soạn.</p>}
      {ready && ready.length > 0 && <form className="stacked-form" onSubmit={save} onChange={() => setQuote(null)}>
        <div className="table-scroll"><table>
          <thead><tr><th>Đơn</th><th>Khách</th><th>Sản phẩm</th><th>Có thể soạn</th><th>Số lượng giao</th></tr></thead>
          <tbody>{ready.map((item) => <tr key={item.id}>
            <td>#{item.order_id}</td><td>{item.customer_name || item.customer_instagram}</td><td>{productLabel(item.product_snapshot)}</td><td>{item.ready}</td>
            <td><input type="number" min={0} max={item.ready} value={selection[item.id] ?? ''} disabled={pending}
              aria-label={`Số lượng giao đơn ${item.order_id}, ${item.product_snapshot.name}`}
              onChange={(event) => setSelection({ ...selection, [item.id]: Number(event.target.value) })} /></td>
          </tr>)}</tbody>
        </table></div>
        {addresses.length > 0 && <label>Địa chỉ đã lưu<select defaultValue="" onChange={(event) => {
          const address = addresses.find((item) => item.id === Number(event.target.value))
          if (address) setRecipient({ name: address.recipient_name, phone: address.recipient_phone ?? '', address: address.address })
        }}><option value="">Chọn hoặc nhập địa chỉ bên dưới</option>
          {addresses.map((item) => <option key={item.id} value={item.id}>{item.recipient_name} · {item.address}</option>)}
        </select></label>}
        <div className="form-grid">
          <label>Người nhận<input value={recipient.name} required maxLength={200} onChange={(event) => setRecipient({ ...recipient, name: event.target.value })} /></label>
          <label>Điện thoại người nhận<input value={recipient.phone} type="tel" required maxLength={32} onChange={(event) => setRecipient({ ...recipient, phone: event.target.value })} /></label>
          <label>Địa chỉ<textarea value={recipient.address} required maxLength={1000} onChange={(event) => setRecipient({ ...recipient, address: event.target.value })} /></label>
          <label>Phí ship khách trả (VND)<input type="number" min={0} name="shipping_fee" placeholder="Theo chính sách nếu có" /></label>
          <label>Phí dịch vụ ngoài (VND)<input type="number" min={0} name="service_fee" defaultValue={0} /></label>
          <label>Trừ cọc (VND)<input type="number" min={0} name="deposit" defaultValue={0} /></label>
        </div>
        <label className="check-label"><input type="checkbox" name="split" /> Khách yêu cầu giao trước một phần</label>
        <label className="check-label"><input type="checkbox" name="service_pending" /> Còn dịch vụ ngoài chưa hoàn thành</label>
        {quote && <ShipmentAmounts values={quote} />}
        <div className="actions">
          <button type="submit" value="quote" disabled={!chosen.length || pending} formNoValidate>Tính COD</button>
          <button type="submit" value="prepare" disabled={!quote || pending}>Tạo phiếu soạn hàng</button>
        </div>
      </form>}
      <div className="workspace-detail">
        <h3>Lần giao</h3>
        {shipments && shipments.items.length > 0 && <button type="button" disabled={!exportIds.length || pending}
          onClick={() => void exportExcel()}>Xuất Excel nội bộ{exportIds.length > 0 && ` (${exportIds.length})`}</button>}
        <TrackingImport onSaved={() => { setReload((value) => value + 1); if (detail) void open(detail.id) }} />
        {shipments?.items.length === 0 && <p>Chưa tạo lần giao.</p>}
        {shipments && shipments.items.length > 0 && <div className="table-scroll"><table>
          <thead><tr><th>Chọn xuất</th><th>Lần giao</th><th>Người nhận</th><th>Trạng thái</th><th>COD</th></tr></thead>
          <tbody>{shipments.items.map((item) => <tr key={item.id}>
            <td><input type="checkbox" aria-label={`Xuất lần giao ${item.id}`} checked={exportIds.includes(item.id)}
              disabled={pending || item.status === 'picking'} onChange={(event) => setExportIds(event.target.checked
                ? [...exportIds, item.id] : exportIds.filter((id) => id !== item.id))} /></td>
            <td><button type="button" className="text-button" disabled={pending} onClick={() => void open(item.id)}>#{item.id}</button></td>
            <td>{item.recipient_name}</td><td>{statusLabels[item.status]}</td><td>{vnd.format(item.cod)}</td>
          </tr>)}</tbody>
        </table></div>}
        {Boolean(offset || shipments?.has_more) && <div className="actions">
          <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>Trang trước</button>
          <button type="button" disabled={!shipments?.has_more} onClick={() => setOffset(offset + 50)}>Trang sau</button>
        </div>}
        {detail && <div className="workspace-detail">
          <div className="picking-slip">
            <h4>Phiếu soạn hàng #{detail.id}</h4>
            <p>{detail.recipient_name} · {detail.recipient_phone}</p><p className="preserve-lines">{detail.address}</p>
            <ul>{detail.items.map((item) => <li key={item.order_item_id}>
              #{item.order_id} · {productLabel(item.product_snapshot)} × {item.quantity}
              {item.parent_set && ` · Thành phần của ${item.parent_set}`}{item.notes && ` · ${item.notes}`}
            </li>)}</ul>
          </div>
          <ShipmentAmounts values={detail.amounts} />
          {detail.service_pending && <p className="form-error">Dịch vụ ngoài chưa hoàn thành.</p>}
          <div className="actions">
            <button type="button" onClick={() => window.print()}>In phiếu soạn</button>
            {detail.status === 'picking' && <button type="button" disabled={pending} onClick={() => void open(detail.id, 'pack')}>Đã đóng gói</button>}
          </div>
          <TransportControls key={`${detail.id}:${detail.tracking_code || ''}`} shipment={detail} pending={pending} update={(action, payload) => open(detail.id, action, payload)} />
        </div>}
      </div>
    </section>
  )
}
