import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { productsRequest, vnd } from './catalogClient'

type Variant = {
  id: number; color: string; size: string; style: string; sale_price: number | null;
  active: boolean; effective_price: number; version: number
}

export default function VariantsPanel({ productId }: { productId: number }) {
  const base = `/${productId}/variants`
  const [variants, setVariants] = useState<Variant[] | null>(null)
  const [editing, setEditing] = useState<Variant | 'new' | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    productsRequest<Variant[]>(base, { signal: controller.signal }).then((rows) => {
      if (!controller.signal.aborted) setVariants(rows)
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [base])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const existing = editing && editing !== 'new' ? editing : null
    const price = fields.get('sale_price') === '' ? null : Number(fields.get('sale_price'))
    if (price !== null && (!Number.isSafeInteger(price) || price < 0)) {
      setError('Nhập giá bằng số nguyên VND từ 0 trở lên.')
      return
    }
    setPending(true)
    setError('')
    try {
      const saved = await productsRequest<Variant>(existing ? `${base}/${existing.id}` : base, {
        method: existing ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ color: fields.get('color'), size: fields.get('size'), style: fields.get('style'),
          sale_price: price, active: fields.get('active') === 'active', ...(existing ? { version: existing.version } : {}) }),
        signal: AbortSignal.timeout(10000),
      })
      setVariants((rows) => existing ? (rows ?? []).map((row) => row.id === saved.id ? saved : row) : [...(rows ?? []), saved])
      setEditing(null)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể lưu biến thể.')
    } finally {
      setPending(false)
    }
  }

  const variant = editing && editing !== 'new' ? editing : null

  return (
    <div className="workspace-detail">
      <h4>Biến thể</h4>
      {variants?.length === 0 && <p>Chưa có biến thể.</p>}
      {variants && variants.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr><th>Màu</th><th>Size</th><th>Kiểu dáng</th><th>Giá bán</th><th>Trạng thái</th><th>Thao tác</th></tr></thead>
            <tbody>{variants.map((row) => (
              <tr key={row.id}>
                <td>{row.color || '—'}</td><td>{row.size || '—'}</td><td>{row.style || '—'}</td>
                <td>{vnd.format(row.effective_price)}</td><td>{row.active ? 'Đang bán' : 'Ngừng bán'}</td>
                <td><button className="text-button" type="button" disabled={pending} onClick={() => setEditing(row)}>Sửa</button></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {error && <p role="alert" className="form-error">{error}</p>}
      {editing === null ? <button type="button" disabled={!variants} onClick={() => setEditing('new')}>Thêm biến thể</button> : (
        <form className="stacked-form" key={variant?.id ?? 'new'} onSubmit={save}>
          <div className="form-grid">
            <label>Màu<input name="color" defaultValue={variant?.color} maxLength={100} /></label>
            <label>Size<input name="size" defaultValue={variant?.size} maxLength={100} /></label>
            <label>Kiểu dáng<input name="style" defaultValue={variant?.style} maxLength={100} /></label>
            <label>Giá riêng (VND)<input name="sale_price" inputMode="numeric" pattern="[0-9]+"
              defaultValue={variant?.sale_price ?? ''} placeholder="Dùng giá sản phẩm" /></label>
            <label>Trạng thái<select name="active" defaultValue={variant?.active === false ? 'inactive' : 'active'}>
              <option value="active">Đang bán</option><option value="inactive">Ngừng bán</option>
            </select></label>
          </div>
          <div className="actions">
            <button type="submit" disabled={pending}>Lưu biến thể</button>
            <button type="button" disabled={pending} onClick={() => setEditing(null)}>Hủy</button>
          </div>
        </form>
      )}
    </div>
  )
}
