import { useState } from 'react'
import type { ClipboardEvent, FormEvent } from 'react'
import { productsRequest } from './catalogClient'

type Match = { id: number; image_id: number; sku: string; name: string; sale_price: number; exact: boolean }

export default function ProductImageSearch({ activeOnly = false, onSelect }: {
  activeOnly?: boolean; onSelect: (product: Match) => void
}) {
  const [results, setResults] = useState<Match[] | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function search(file: File) {
    setPending(true)
    setError('')
    setResults(null)
    try {
      setResults(await productsRequest<Match[]>(`/image-search?active_only=${activeOnly}`, {
        method: 'POST', body: file, signal: AbortSignal.timeout(30000),
      }))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể tìm sản phẩm theo ảnh.')
    } finally {
      setPending(false)
    }
  }

  function paste(event: ClipboardEvent<HTMLFormElement>) {
    const image = [...event.clipboardData.files].find((file) => file.type.startsWith('image/'))
    if (image && !pending) { event.preventDefault(); void search(image) }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const file = new FormData(event.currentTarget).get('image_query')
    if (file instanceof File && file.size) void search(file)
  }

  return (
    <details className="workspace-detail">
      <summary>Tìm sản phẩm bằng ảnh</summary>
      <form className="inline-form" onSubmit={submit} onPaste={paste}>
        <label>Chọn hoặc dán ảnh <input name="image_query" type="file" required disabled={pending} accept="image/jpeg,image/png,image/webp" /></label>
        <button type="submit" disabled={pending}>{pending ? 'Đang tìm…' : 'Tìm ảnh'}</button>
      </form>
      {error && <p className="form-error" role="alert">{error}</p>}
      {results?.length === 0 && <p role="status">Chưa tìm thấy ảnh phù hợp trong catalog.</p>}
      {results && results.length > 0 && <ul className="image-results">{results.map((item) => <li key={item.id}>
        <img src={`/api/products/${item.id}/images/${item.image_id}?thumbnail=true`} alt="" loading="lazy" />
        <button type="button" className="text-button" onClick={() => onSelect(item)}>{item.sku} · {item.name}</button>
        <span>{item.exact ? 'Ảnh khớp' : 'Gần giống'}</span>
      </li>)}</ul>}
    </details>
  )
}
