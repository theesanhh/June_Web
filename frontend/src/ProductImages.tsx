import { useEffect, useState } from 'react'
import type { ClipboardEvent, FormEvent } from 'react'
import { productsRequest } from './catalogClient'

type Photo = { id: number; width: number; height: number }

export default function ProductImages({ productId, name }: { productId: number; name: string }) {
  const path = `/${productId}/images`
  const [photos, setPhotos] = useState<Photo[]>([])
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    productsRequest<Photo[]>(path, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) setPhotos(result)
    }).catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message) })
    return () => controller.abort()
  }, [path])

  async function upload(file: File) {
    if (file.size > 12 * 1024 * 1024) { setMessage('Chọn ảnh dưới 12 MB.'); return }
    setPending(true)
    setMessage('')
    try {
      const photo = await productsRequest<Photo>(path, {
        method: 'POST', body: file, signal: AbortSignal.timeout(20000),
      })
      setPhotos((items) => items.some((item) => item.id === photo.id) ? items : [...items, photo])
      setMessage('Ảnh đã được lưu.')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Không thể lưu ảnh sản phẩm.')
    } finally {
      setPending(false)
    }
  }

  function paste(event: ClipboardEvent<HTMLFormElement>) {
    const file = [...event.clipboardData.files].find((item) => item.type.startsWith('image/'))
    if (!file || pending) return
    event.preventDefault()
    void upload(file)
  }

  async function pick(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const file = new FormData(form).get('photo')
    if (file instanceof File && file.size) await upload(file)
    form.reset()
  }

  return (
    <div className="workspace-detail">
      <h4>Ảnh sản phẩm</h4>
      {photos.length > 0 && <div className="product-gallery">
        {photos.map((photo, index) => <a key={photo.id} href={`/api/products${path}/${photo.id}`} target="_blank" rel="noreferrer">
          <img src={`/api/products${path}/${photo.id}?thumbnail=true`} alt={`${name}, ảnh ${index + 1}`} loading="lazy" />
        </a>)}
      </div>}
      <form className="inline-form" onSubmit={pick} onPaste={paste}>
        <label>Chọn hoặc dán ảnh <input type="file" name="photo" accept="image/jpeg,image/png,image/webp" required disabled={pending} /></label>
        <button type="submit" disabled={pending}>{pending ? 'Đang lưu ảnh…' : 'Thêm ảnh'}</button>
      </form>
      {message && <p role="status">{message}</p>}
    </div>
  )
}
