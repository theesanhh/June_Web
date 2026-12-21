import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import ProductImages from './ProductImages'
import ProductImageSearch from './ProductImageSearch'
import ProductSetPanel from './ProductSetPanel'
import VariantsPanel from './VariantsPanel'
import { productsRequest, vnd } from './catalogClient'

type Product = {
  id: number; sku: string; name: string; category: string; sale_price: number; purchase_estimate: number | null;
  shipping_estimate: number | null; estimated_profit: number | null; source_url: string | null;
  notes: string; active: boolean; version: number
}
type Price = { id: number; sale_price: number; created_at: number }
type ProductPage = { items: Product[]; has_more: boolean }
type ProductDetail = Product & { price_history: Price[] }

function ProductForm({ product, onSaved, onCancel }: {
  product?: Product; onSaved: (id: number) => void; onCancel: () => void
}) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const money = (key: string) => form.get(key) === '' ? null : Number(form.get(key))
    const data = {
      sku: form.get('sku'), name: form.get('name'), category: form.get('category'), notes: form.get('notes'),
      sale_price: money('sale_price'), purchase_estimate: money('purchase_estimate'), shipping_estimate: money('shipping_estimate'),
      source_url: String(form.get('source_url')).trim() || null, active: form.get('active') === 'active',
      ...(product ? { version: product.version } : {}),
    }
    if ([data.sale_price, data.purchase_estimate, data.shipping_estimate]
      .some((value) => value !== null && (!Number.isSafeInteger(value) || value < 0))) {
      setError('Nhập các khoản tiền bằng số nguyên VND từ 0 trở lên.')
      return
    }
    setPending(true)
    setError('')
    try {
      const saved = await productsRequest<Product>(product ? `/${product.id}` : '', {
        method: product ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data), signal: AbortSignal.timeout(10000),
      })
      onSaved(saved.id)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể lưu sản phẩm.')
    } finally {
      setPending(false)
    }
  }

  return (
    <form className="stacked-form" onSubmit={save}>
      <div className="form-grid">
        <label>SKU<input name="sku" defaultValue={product?.sku} required maxLength={64} /></label>
        <label>Tên sản phẩm<input name="name" defaultValue={product?.name} required maxLength={200} /></label>
        <label>Danh mục<input name="category" defaultValue={product?.category} maxLength={100} /></label>
        <label>Giá bán (VND)<input name="sale_price" inputMode="numeric" pattern="[0-9]+" defaultValue={product?.sale_price} required /></label>
        <label>Giá nhập ước tính (VND)<input name="purchase_estimate" inputMode="numeric" pattern="[0-9]+" defaultValue={product?.purchase_estimate ?? ''} /></label>
        <label>Phí về Việt Nam ước tính (VND)<input name="shipping_estimate" inputMode="numeric" pattern="[0-9]+" defaultValue={product?.shipping_estimate ?? ''} /></label>
        <label>Link nguồn hàng<input name="source_url" type="url" defaultValue={product?.source_url ?? ''} maxLength={2048} /></label>
        <label>Trạng thái<select name="active" defaultValue={product?.active === false ? 'inactive' : 'active'}>
          <option value="active">Đang bán</option><option value="inactive">Ngừng bán</option>
        </select></label>
      </div>
      <label>Ghi chú<textarea name="notes" defaultValue={product?.notes} rows={3} maxLength={4000} /></label>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="actions">
        <button type="submit" disabled={pending}>Lưu sản phẩm</button>
        <button type="button" disabled={pending} onClick={onCancel}>Hủy</button>
      </div>
    </form>
  )
}

export default function CatalogPanel() {
  const [criteria, setCriteria] = useState({ q: '', state: 'all', offset: 0 })
  const [page, setPage] = useState<ProductPage | null>(null)
  const [selected, setSelected] = useState<number | 'new' | null>(null)
  const [detail, setDetail] = useState<ProductDetail | null>(null)
  const [editing, setEditing] = useState(false)
  const [reload, setReload] = useState(0)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const query = new URLSearchParams({ ...criteria, offset: String(criteria.offset) })
    productsRequest<ProductPage>(`?${query}`, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) setPage(result)
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [criteria, reload])

  useEffect(() => {
    if (typeof selected !== 'number') return
    const controller = new AbortController()
    productsRequest<ProductDetail>(`/${selected}`, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) setDetail(result)
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [selected, reload])

  function show(id: number | 'new') {
    setError('')
    setDetail(null)
    setSelected(id)
    setEditing(id === 'new')
    setReload((value) => value + 1)
  }

  return (
    <section className="panel workspace-panel" aria-labelledby="catalog-title">
      <h2 id="catalog-title">Sản phẩm</h2>
      <div className="actions">
        <form className="inline-form" onSubmit={(event) => {
          event.preventDefault()
          const form = new FormData(event.currentTarget)
          setError('')
          setCriteria({ q: String(form.get('q')).trim(), state: String(form.get('state')), offset: 0 })
        }}>
          <input name="q" aria-label="Tìm sản phẩm theo tên hoặc SKU" placeholder="Tên sản phẩm hoặc SKU" maxLength={200} />
          <select name="state" aria-label="Trạng thái kinh doanh"><option value="all">Tất cả</option>
            <option value="active">Đang bán</option><option value="inactive">Ngừng bán</option></select>
          <button type="submit">Tìm</button>
        </form>
        <button type="button" onClick={() => show('new')}>Thêm sản phẩm</button>
        <a href="/api/reports/catalog.xlsx">Xuất toàn bộ catalog Excel</a>
      </div>
      <ProductImageSearch onSelect={(product) => show(product.id)} />
      {error && <p className="form-error" role="alert">{error}</p>}
      {page && !page.items.length && <p>Không tìm thấy sản phẩm.</p>}
      {page && page.items.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead><tr><th>SKU</th><th>Sản phẩm</th><th>Danh mục</th><th>Giá bán</th><th>Trạng thái</th></tr></thead>
            <tbody>{page.items.map((product) => (
              <tr key={product.id}>
                <td>{product.sku}</td><td><button type="button" className="text-button" onClick={() => show(product.id)}>{product.name}</button></td>
                <td>{product.category || '—'}</td><td>{vnd.format(product.sale_price)}</td><td>{product.active ? 'Đang bán' : 'Ngừng bán'}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {Boolean(criteria.offset || page?.has_more) && (
        <div className="actions">
          <button type="button" disabled={!criteria.offset} onClick={() => setCriteria({ ...criteria, offset: criteria.offset - 50 })}>Trang trước</button>
          <button type="button" disabled={!page?.has_more} onClick={() => setCriteria({ ...criteria, offset: criteria.offset + 50 })}>Trang sau</button>
        </div>
      )}
      {editing && (selected === 'new' || detail) && (
        <div className="workspace-detail">
          <h3>{detail ? 'Sửa sản phẩm' : 'Thêm sản phẩm'}</h3>
          <ProductForm key={selected} product={detail ?? undefined} onSaved={show} onCancel={() => setEditing(false)} />
        </div>
      )}
      {!editing && detail && (
        <div className="workspace-detail">
          <h3>{detail.name}</h3>
          <dl>
            <div><dt>SKU</dt><dd>{detail.sku}</dd></div>
            <div><dt>Giá bán</dt><dd>{vnd.format(detail.sale_price)}</dd></div>
            <div><dt>Giá nhập ước tính</dt><dd>{detail.purchase_estimate === null ? 'Chưa nhập' : vnd.format(detail.purchase_estimate)}</dd></div>
            <div><dt>Phí về Việt Nam ước tính</dt><dd>{detail.shipping_estimate === null ? 'Chưa nhập' : vnd.format(detail.shipping_estimate)}</dd></div>
            <div><dt>Lợi nhuận ước tính</dt><dd>{detail.estimated_profit === null ? 'Chưa đủ chi phí' : vnd.format(detail.estimated_profit)}</dd></div>
          </dl>
          {detail.source_url && <p><a href={detail.source_url} target="_blank" rel="noreferrer">Mở link nguồn hàng</a></p>}
          {detail.notes && <p className="preserve-lines">{detail.notes}</p>}
          <button type="button" onClick={() => setEditing(true)}>Sửa sản phẩm</button>
          <ProductImages key={`photos-${detail.id}`} productId={detail.id} name={detail.name} />
          <VariantsPanel key={detail.id} productId={detail.id} />
          <ProductSetPanel key={`set-${detail.id}`} productId={detail.id} />
          <details className="workspace-detail">
            <summary>Lịch sử giá bán</summary>
            <ul>{detail.price_history.map((entry) => (
              <li key={entry.id}>{new Date(entry.created_at * 1000).toLocaleString('vi-VN')} · {vnd.format(entry.sale_price)}</li>
            ))}</ul>
          </details>
        </div>
      )}
    </section>
  )
}
