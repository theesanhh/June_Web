import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import CustomerPurchases from './CustomerPurchases'
import ExcelImportPreview from './ExcelImportPreview'

type Customer = { id: number; name: string; instagram: string | null; buyer_phone: string | null; notes: string; version: number }
type Address = { id: number; customer_id: number; recipient_name: string; recipient_phone: string | null; address: string; version: number }
type History = { id: number; event: string; created_at: number;
  snapshot: Partial<Customer & Address & { related_customer_id: number; shipment_id: number; counted: boolean;
    source_sheet: string; source_row: number }> }
type ProfileSummary = Pick<Customer, 'id' | 'name' | 'instagram'>
type Exemption = { enabled: boolean; active: boolean; high_value_sets: boolean; expires_on: string | null; primary_customer_id: number }
type CustomerDetail = Customer & {
  addresses: Address[]
  phone_matches: ProfileSummary[]
  linked_profiles: ProfileSummary[]
  primary_customer_id: number | null
  bom_count: number
  deposit_exemption: Exemption
  history: History[]
}
type CustomerList = { items: Customer[]; has_more: boolean }

async function customersRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/customers${path}`, { cache: 'no-store', ...options })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  if (response.status === 204) return undefined as T
  const data = await response.json()
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg
    throw new Error(detail || 'Không thể xử lý yêu cầu khách hàng.')
  }
  return data
}

function formValues(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return Object.fromEntries(new FormData(event.currentTarget))
}

function saveOptions(method: 'POST' | 'PUT', body: object): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    signal: AbortSignal.timeout(10000) }
}

function customerLabel(customer: Pick<Customer, 'id' | 'name' | 'instagram'>) {
  return customer.name || (customer.instagram ? `@${customer.instagram}` : `Khách #${customer.id}`)
}

function DepositExemption({ id, status, onSaved }: { id: number; status: Exemption; onSaved: () => void }) {
  const [enabled, setEnabled] = useState(status.enabled)
  const [sets, setSets] = useState(status.high_value_sets)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setMessage('')
    try {
      await customersRequest<Exemption>(`/${id}/deposit-exemption`, saveOptions('PUT', { enabled, high_value_sets: sets }))
      setMessage('Đã lưu quyền miễn cọc.')
      onSaved()
    } catch (failure) {
      setMessage(failure instanceof Error ? failure.message : 'Không thể thay đổi quyền miễn cọc.')
    } finally {
      setPending(false)
    }
  }

  return <details className="workspace-detail">
    <summary>{status.active ? `Miễn cọc đến ${status.expires_on?.split('-').reverse().join('/')}`
      : status.enabled ? 'Quyền miễn cọc đã hết hạn' : 'Miễn cọc'}</summary>
    <form className="stacked-form" onSubmit={save}>
      {id !== status.primary_customer_id && <p>Áp dụng theo hồ sơ chính #{status.primary_customer_id}.</p>}
      <label className="check-label"><input type="checkbox" checked={enabled} disabled={pending}
        onChange={(event) => setEnabled(event.target.checked)} /> Cấp quyền miễn cọc</label>
      <label className="check-label"><input type="checkbox" checked={enabled && sets} disabled={pending || !enabled}
        onChange={(event) => setSets(event.target.checked)} /> Miễn cọc cả set giá trị cao</label>
      {message && <p role="status">{message}</p>}
      <button type="submit" disabled={pending}>Lưu quyền miễn cọc</button>
    </form>
  </details>
}

function CustomerForm({ customer, onSaved, onCancel }: {
  customer?: Customer; onSaved: (id: number) => void; onCancel: () => void
}) {
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)

  async function save(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event)
    setPending(true)
    setError('')
    try {
      const saved = await customersRequest<Customer>(customer ? `/${customer.id}` : '',
        customer ? saveOptions('PUT', { ...values, version: customer.version }) : saveOptions('POST', values))
      onSaved(saved.id)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể lưu hồ sơ.')
    } finally {
      setPending(false)
    }
  }

  return (
    <form className="stacked-form" onSubmit={save}>
      <label>Tên khách<input name="name" defaultValue={customer?.name} maxLength={200} /></label>
      <label>Instagram<input name="instagram" defaultValue={customer?.instagram ?? ''} maxLength={31} /></label>
      <label>Điện thoại người mua<input name="buyer_phone" type="tel" defaultValue={customer?.buyer_phone ?? ''} maxLength={32} /></label>
      <label>Ghi chú<textarea name="notes" defaultValue={customer?.notes} maxLength={4000} rows={3} /></label>
      {error && <p role="alert" className="form-error">{error}</p>}
      <div className="actions">
        <button type="submit" disabled={pending}>Lưu hồ sơ</button>
        <button type="button" onClick={onCancel} disabled={pending}>Hủy</button>
      </div>
    </form>
  )
}

function AddressForm({ customerId, address, onSaved, onCancel }: {
  customerId: number; address?: Address; onSaved: () => void; onCancel: () => void
}) {
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [recipient, setRecipient] = useState({ name: address?.recipient_name ?? '', phone: address?.recipient_phone ?? '',
    address: address?.address ?? '' })
  const [source, setSource] = useState('')
  const [suggestions, setSuggestions] = useState<string[]>([])
  const [extracting, setExtracting] = useState(false)
  const [notice, setNotice] = useState('')

  async function extract(photo?: File) {
    setExtracting(true)
    setError('')
    setNotice('')
    try {
      const found = await customersRequest<{ recipient_name: string; recipient_phone: string | null;
        phone_candidates: string[]; address: string; text?: string }>(photo ? '/recipient-image' : '/recipient-text',
          photo ? { method: 'POST', body: photo, signal: AbortSignal.timeout(35000) } : saveOptions('POST', { text: source }))
      if (found.text) setSource(found.text)
      setRecipient((values) => ({ name: found.recipient_name || values.name,
        phone: found.recipient_phone ?? values.phone, address: found.address || values.address }))
      setSuggestions(found.phone_candidates.length > 1 ? found.phone_candidates : [])
      setNotice(found.recipient_name || found.recipient_phone || found.address || found.phone_candidates.length
        ? 'Hãy kiểm tra thông tin trước khi lưu.' : 'Chưa tách được thông tin. Hãy nhập các trường còn thiếu.')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể tách thông tin người nhận.')
    } finally {
      setExtracting(false)
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    const values = formValues(event)
    setError('')
    setPending(true)
    try {
      const base = `/${customerId}/addresses`
      await customersRequest<Address>(address ? `${base}/${address.id}` : base,
        address ? saveOptions('PUT', { ...values, version: address.version }) : saveOptions('POST', values))
      onSaved()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể lưu địa chỉ.')
    } finally {
      setPending(false)
    }
  }

  return (
    <form className="stacked-form" onSubmit={save}>
      <details className="workspace-detail">
        <summary>Dán thông tin người nhận</summary>
        <label>Nội dung đã sao chép<textarea value={source} onChange={(event) => setSource(event.target.value)}
          maxLength={4000} rows={4} placeholder={'Người nhận: …\nSĐT: …\nĐịa chỉ: …'} disabled={extracting} /></label>
        <button type="button" disabled={!source.trim() || extracting || pending} onClick={() => void extract()}>Tách thông tin</button>
        <label>Ảnh chụp thông tin người nhận<input type="file" accept="image/png,image/jpeg,image/webp" disabled={extracting || pending}
          onChange={(event) => {
            const photo = event.target.files?.[0]
            if (photo) void extract(photo)
            event.target.value = ''
          }} /></label>
      </details>
      {notice && <p role="status">{notice}</p>}
      <label>Người nhận<input name="recipient_name" value={recipient.name} maxLength={200}
        onChange={(event) => setRecipient({ ...recipient, name: event.target.value })} /></label>
      <label>Điện thoại người nhận<input name="recipient_phone" type="tel" value={recipient.phone} maxLength={32}
        onChange={(event) => setRecipient({ ...recipient, phone: event.target.value })} /></label>
      {suggestions.length > 0 && <label>Số điện thoại tìm thấy<select defaultValue="" onChange={(event) => {
        if (event.target.value) setRecipient({ ...recipient, phone: event.target.value })
      }}><option value="">Chọn số người nhận</option>
        {suggestions.map((phone) => <option key={phone} value={phone}>{phone}</option>)}
      </select></label>}
      <label>Địa chỉ<textarea name="address" value={recipient.address} maxLength={1000} required rows={3}
        onChange={(event) => setRecipient({ ...recipient, address: event.target.value })} /></label>
      {error && <p role="alert" className="form-error">{error}</p>}
      <div className="actions">
        <button type="submit" disabled={pending || extracting}>Lưu địa chỉ</button>
        <button type="button" onClick={onCancel} disabled={pending}>Hủy</button>
      </div>
    </form>
  )
}

const historyLabels: Record<string, string> = {
  profile_created: 'Tạo hồ sơ', profile_updated: 'Cập nhật hồ sơ', address_added: 'Thêm địa chỉ', address_updated: 'Sửa địa chỉ',
  profile_linked: 'Liên kết hồ sơ', profile_unlinked: 'Tách hồ sơ',
  bom_changed: 'Cập nhật quyết định bom hàng',
  deposit_exemption: 'Cập nhật quyền miễn cọc',
}

export default function CustomersPanel({ onOpenOrder }: { onOpenOrder: (id: number) => void }) {
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [list, setList] = useState<CustomerList | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<CustomerDetail | null>(null)
  const [editing, setEditing] = useState(false)
  const [addressEdit, setAddressEdit] = useState<number | 'new' | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [listError, setListError] = useState('')
  const [detailError, setDetailError] = useState('')
  const [linkPending, setLinkPending] = useState(false)
  const activeAddress = detail?.addresses.find((item) => item.id === addressEdit)

  useEffect(() => {
    const controller = new AbortController()
    const query = new URLSearchParams({ q: search, offset: String(offset) })
    customersRequest<CustomerList>(`?${query}`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) { setList(data); setListError('') }
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setListError(failure.message)
    })
    return () => controller.abort()
  }, [search, offset, refresh])

  useEffect(() => {
    if (selected === null) return
    const controller = new AbortController()
    customersRequest<CustomerDetail>(`/${selected}`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) { setDetail(data); setDetailError('') }
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setDetailError(failure.message)
    })
    return () => controller.abort()
  }, [selected, refresh])

  function selectCustomer(id: number | null) {
    if (id !== selected) setDetail(null)
    setSelected(id)
    setDetailError('')
    setEditing(false)
    setAddressEdit(null)
    setRefresh((value) => value + 1)
  }

  async function changeLink(primary: number, linked: ProfileSummary, action: 'link' | 'unlink') {
    const label = customerLabel(linked)
    const prompt = action === 'link'
      ? `Xác nhận ${label} và hồ sơ #${primary} là cùng một người mua?`
      : `Tách hồ sơ ${label} khỏi hồ sơ #${primary}?`
    if (!window.confirm(prompt)) return
    setLinkPending(true)
    setDetailError('')
    try {
      const base = `/${primary}/links`
      await customersRequest<void>(action === 'link' ? base : `${base}/${linked.id}`,
        action === 'link' ? saveOptions('POST', { linked_id: linked.id }) : { method: 'DELETE' })
      setRefresh((value) => value + 1)
    } catch (failure) {
      setDetailError(failure instanceof Error ? failure.message : 'Không thể cập nhật liên kết.')
    } finally {
      setLinkPending(false)
    }
  }

  return (
    <section className="panel workspace-panel" aria-labelledby="customers-title">
      <h2 id="customers-title">Khách hàng</h2>
      <div className="actions">
        <form className="inline-form" onSubmit={(event) => {
          const values = formValues(event)
          setSearch(String(values.query).trim())
          setOffset(0)
          setRefresh((value) => value + 1)
        }}>
          <input aria-label="Tìm khách theo tên, Instagram hoặc điện thoại" placeholder="Tên, Instagram hoặc điện thoại" name="query" maxLength={200} />
          <button type="submit">Tìm</button>
        </form>
        <button type="button" onClick={() => { selectCustomer(null); setEditing(true) }}>Thêm khách hàng</button>
      </div>
      <ExcelImportPreview onCustomersSaved={() => { setOffset(0); setRefresh((value) => value + 1) }} />
      {listError && <p role="alert" className="form-error">{listError}</p>}
      {list && list.items.length === 0 && <p>Không tìm thấy khách hàng.</p>}
      {list && list.items.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr><th>Tên khách</th><th>Instagram</th><th>Điện thoại người mua</th></tr></thead>
            <tbody>{list.items.map((item) => (
              <tr key={item.id}>
                <td><button className="text-button" type="button" onClick={() => selectCustomer(item.id)}>{customerLabel(item)}</button></td>
                <td>{item.instagram ? `@${item.instagram}` : '—'}</td><td>{item.buyer_phone ?? '—'}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {(offset > 0 || list?.has_more) && (
        <div className="actions">
          <button type="button" disabled={offset === 0} onClick={() => setOffset((value) => value - 50)}>Trang trước</button>
          <button type="button" disabled={!list?.has_more} onClick={() => setOffset((value) => value + 50)}>Trang sau</button>
        </div>
      )}
      {detailError && <p role="alert" className="form-error">{detailError}</p>}
      {editing && (selected === null || detail) && (
        <div className="workspace-detail">
          <h3>{detail ? 'Sửa hồ sơ' : 'Thêm khách hàng'}</h3>
          <CustomerForm key={detail?.id ?? 'new'} customer={detail ?? undefined}
            onSaved={selectCustomer} onCancel={() => setEditing(false)} />
        </div>
      )}
      {detail && !editing && (
        <div className="workspace-detail">
          <h3>{customerLabel(detail)}</h3>
          <p>Mã khách #{detail.id}{detail.buyer_phone && ` · ${detail.buyer_phone}`}</p>
          {detail.instagram && <p><a href={`https://www.instagram.com/${detail.instagram}/`} target="_blank" rel="noreferrer">@{detail.instagram}</a></p>}
          {detail.notes && <p className="preserve-lines">{detail.notes}</p>}
          <p>Số lần bom đã xác nhận {detail.bom_count}</p>
          <CustomerPurchases key={`purchases-${detail.id}`} customerId={detail.id} onOpenOrder={onOpenOrder} />
          <DepositExemption key={`exemption-${detail.id}`} id={detail.id} status={detail.deposit_exemption}
            onSaved={() => setRefresh((value) => value + 1)} />
          <button type="button" onClick={() => setEditing(true)}>Sửa hồ sơ</button>
          {detail.primary_customer_id && (
            <p>Đã liên kết với <button className="text-button" type="button"
              onClick={() => selectCustomer(detail.primary_customer_id)}>hồ sơ #{detail.primary_customer_id}</button>.</p>
          )}
          {detail.linked_profiles.length > 0 && (
            <div className="workspace-detail">
              <h4>Hồ sơ đã liên kết</h4>
              <ul>{detail.linked_profiles.map((linked) => (
                <li className="actions" key={linked.id}>
                  <button className="text-button" type="button" onClick={() => selectCustomer(linked.id)}>{customerLabel(linked)}</button>
                  <button type="button" disabled={linkPending} onClick={() => void changeLink(detail.id, linked, 'unlink')}>Tách hồ sơ</button>
                </li>
              ))}</ul>
            </div>
          )}
          {detail.phone_matches.length > 0 && (
            <div className="workspace-detail">
              <h4>Cùng số điện thoại người mua</h4>
              <ul>{detail.phone_matches.map((match) => (
                <li className="actions" key={match.id}>
                  <button className="text-button" type="button" onClick={() => selectCustomer(match.id)}>{customerLabel(match)}</button>
                  <button type="button" disabled={linkPending} onClick={() => void changeLink(detail.id, match, 'link')}>Liên kết hồ sơ</button>
                </li>
              ))}</ul>
            </div>
          )}
          <div className="workspace-detail">
            <h4>Địa chỉ giao hàng</h4>
            {detail.addresses.length === 0 && <p>Chưa có địa chỉ.</p>}
            {detail.addresses.map((address) => (
              <div key={address.id} className="address-row">
                <p className="preserve-lines">{[address.recipient_name, address.recipient_phone, address.address].filter(Boolean).join(' · ')}</p>
                <button type="button" onClick={() => setAddressEdit(address.id)}>Sửa địa chỉ</button>
              </div>
            ))}
            {addressEdit === null ? <button type="button" onClick={() => setAddressEdit('new')}>Thêm địa chỉ</button> : (
              <AddressForm key={addressEdit} customerId={activeAddress?.customer_id ?? detail.id} address={activeAddress}
                onCancel={() => setAddressEdit(null)} onSaved={() => { setAddressEdit(null); setRefresh((value) => value + 1) }} />
            )}
          </div>
          <details className="workspace-detail">
            <summary>Lịch sử thay đổi</summary>
            <ul>{detail.history.map(({ id, event, created_at, snapshot }) => (
              <li key={id}>
                <time dateTime={new Date(created_at * 1000).toISOString()}>{new Date(created_at * 1000).toLocaleString('vi-VN')}</time>
                {' · '}{historyLabels[event] ?? event}
                <p className="preserve-lines">{[snapshot.name, snapshot.instagram && `@${snapshot.instagram}`, snapshot.buyer_phone,
                  snapshot.notes, snapshot.recipient_name, snapshot.recipient_phone, snapshot.address,
                  snapshot.source_sheet && `Excel ${snapshot.source_sheet}, dòng ${snapshot.source_row}`,
                  snapshot.related_customer_id && `Hồ sơ #${snapshot.related_customer_id}`,
                  snapshot.shipment_id && `Lần giao #${snapshot.shipment_id} · ${snapshot.counted ? 'Tính bom' : 'Không tính bom'}`].filter(Boolean).join(' · ')}</p>
              </li>
            ))}</ul>
          </details>
        </div>
      )}
    </section>
  )
}
