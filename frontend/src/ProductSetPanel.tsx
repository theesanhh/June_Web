import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { productsRequest } from './catalogClient'

type ProductOption = { id: number; sku: string; name: string }
type VariantOption = { id: number; color: string; size: string; style: string; active: boolean }
type Part = { product_id: number; variant_id: number | null; quantity: number; sku: string; name: string;
  color?: string | null; size?: string | null; style?: string | null }
type ProductSet = { supplier_mode: 'whole' | 'components'; freeship_units: number; version: number; components: Part[] }

export default function ProductSetPanel({ productId }: { productId: number }) {
  const base = `/${productId}/set`
  const [loaded, setLoaded] = useState(false)
  const [parts, setParts] = useState<Part[]>([])
  const [mode, setMode] = useState<ProductSet['supplier_mode']>('whole')
  const [units, setUnits] = useState(1)
  const [version, setVersion] = useState<number | null>(null)
  const [query, setQuery] = useState('')
  const [options, setOptions] = useState<ProductOption[]>([])
  const [selected, setSelected] = useState(0)
  const [variants, setVariants] = useState<VariantOption[] | null>([])
  const [variantId, setVariantId] = useState(0)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    productsRequest<ProductSet | null>(base, { signal: controller.signal }).then((data) => {
      if (controller.signal.aborted) return
      setParts(data?.components ?? [])
      setMode(data?.supplier_mode ?? 'whole')
      setUnits(data?.freeship_units ?? 1)
      setVersion(data?.version ?? null)
      setLoaded(true)
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setMessage(error.message)
    })
    return () => controller.abort()
  }, [base])

  useEffect(() => {
    const controller = new AbortController()
    const filter = new URLSearchParams({ q: query, state: 'active' })
    productsRequest<{ items: ProductOption[] }>(`?${filter}`, { signal: controller.signal }).then(({ items }) => {
      if (!controller.signal.aborted) setOptions(items.filter((item) => item.id !== productId))
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setMessage(error.message)
    })
    return () => controller.abort()
  }, [productId, query])

  useEffect(() => {
    if (!selected) return
    const controller = new AbortController()
    productsRequest<VariantOption[]>(`/${selected}/variants`, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setVariants(data.filter((item) => item.active))
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setMessage(error.message)
    })
    return () => controller.abort()
  }, [selected])

  function addPart() {
    const product = options.find(({ id }) => id === selected)
    if (!product) return
    const variant = variants?.find(({ id }) => id === variantId)
    const part: Part = { product_id: product.id, name: product.name, sku: product.sku,
      variant_id: variant?.id ?? null, quantity: 1, color: variant?.color, size: variant?.size, style: variant?.style }
    if (parts.some((item) => item.product_id === part.product_id && item.variant_id === part.variant_id)) {
      setMessage('Thành phần đã có. Bạn có thể tăng số lượng trên dòng tương ứng.')
      return
    }
    setParts([...parts, part])
    setMessage('')
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setMessage('')
    try {
      const result = await productsRequest<ProductSet>(base, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify({ supplier_mode: mode, freeship_units: units, version,
          components: parts.map(({ product_id, variant_id, quantity }) => ({ product_id, variant_id, quantity })) }),
      })
      setParts(result.components)
      setVersion(result.version)
      setMessage('Đã lưu cấu hình set.')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể lưu set.')
    } finally {
      setPending(false)
    }
  }

  return (
    <details className="workspace-detail">
      <summary>{version === null ? 'Thiết lập set sản phẩm' : 'Thành phần set'}</summary>
      {message && <p role="status">{message}</p>}
      {loaded && (
        <form className="stacked-form workspace-detail" onSubmit={save}>
          <div className="form-grid">
            <label>Cách đặt nhà cung cấp<select value={mode} onChange={(event) => setMode(event.target.value === 'whole' ? 'whole' : 'components')}>
              <option value="whole">Đặt nguyên set</option><option value="components">Đặt theo từng thành phần</option>
            </select></label>
            <label>Số món quy đổi tính freeship<input type="number" min={1} step={1} value={units}
              onChange={(event) => setUnits(Number(event.target.value))} required /></label>
            <label>Tìm sản phẩm thành phần<input value={query} onChange={(event) => {
              setQuery(event.target.value); setSelected(0); setVariantId(0); setVariants([])
            }} placeholder="Tên hoặc SKU" maxLength={200} /></label>
            <label>Sản phẩm<select value={selected} onChange={(event) => {
              const next = Number(event.target.value); setSelected(next); setVariantId(0); setVariants(next ? null : [])
            }}>
              <option value={0}>Chọn sản phẩm</option>
              {options.map((item) => <option key={item.id} value={item.id}>{item.sku} · {item.name}</option>)}
            </select></label>
            {selected !== 0 && <label>Biến thể<select value={variantId} disabled={variants === null}
              onChange={(event) => setVariantId(Number(event.target.value))}>
              <option value={0}>Sản phẩm gốc</option>
              {variants?.map((item) => <option key={item.id} value={item.id}>{[item.color, item.size, item.style].filter(Boolean).join(' · ')}</option>)}
            </select></label>}
          </div>
          <button type="button" disabled={!selected || variants === null || pending} onClick={addPart}>Thêm thành phần</button>
          {parts.length > 0 && <div className="table-scroll"><table>
            <thead><tr><th>Thành phần</th><th>Số lượng</th><th>Thao tác</th></tr></thead>
            <tbody>{parts.map((item, index) => (
              <tr key={`${item.product_id}:${item.variant_id}`}>
                <td>{[item.sku, item.name, item.color, item.size, item.style].filter(Boolean).join(' · ')}</td>
                <td><input aria-label={`Số lượng ${item.name}`} type="number" min={1} max={999} value={item.quantity}
                  onChange={(event) => setParts(parts.map((part, row) => row === index ? { ...part, quantity: Number(event.target.value) } : part))} required /></td>
                <td><button className="text-button" type="button" disabled={pending}
                  onClick={() => setParts(parts.filter((_, row) => row !== index))}>Bỏ</button></td>
              </tr>
            ))}</tbody>
          </table></div>}
          <button type="submit" disabled={pending || parts.length === 0}>Lưu cấu hình set</button>
        </form>
      )}
    </details>
  )
}
