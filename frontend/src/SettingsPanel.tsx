import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { readTheme, saveTheme } from './theme'

type Settings = { shop_name: string; high_value_set_threshold: number | null }

export default function SettingsPanel({ onSaved }: { onSaved: () => void }) {
  const [theme, setTheme] = useState(readTheme)
  const [shop, setShop] = useState('')
  const [threshold, setThreshold] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')

  useEffect(() => {
    const controller = new AbortController()

    async function load() {
      try {
        const response = await fetch('/api/settings', { signal: controller.signal, cache: 'no-store' })
        if (!response.ok) throw new Error('Could not load settings')
        const settings: Settings = await response.json()
        if (controller.signal.aborted) return
        setShop(settings.shop_name)
        setThreshold(String(settings.high_value_set_threshold ?? ''))
        setLoaded(true)
      } catch {
        if (!controller.signal.aborted) setMessage('Không thể tải cài đặt cửa hàng.')
      }
    }

    void load()
    return () => controller.abort()
  }, [attempt])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const amount = threshold ? Number(threshold) : null
    if (!shop.trim() || (amount !== null && (!/^\d+$/.test(threshold) || !Number.isSafeInteger(amount) || amount < 1))) {
      setMessage('Nhập tên cửa hàng và ngưỡng bằng số nguyên dương VND, hoặc để trống ngưỡng.')
      return
    }
    setPending(true)
    setMessage('')
    try {
      const response = await fetch('/api/settings', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ shop_name: shop, high_value_set_threshold: amount }),
        signal: AbortSignal.timeout(10000),
      })
      if (!response.ok) throw new Error('Could not save settings')
      const settings: Settings = await response.json()
      setShop(settings.shop_name)
      setThreshold(String(settings.high_value_set_threshold ?? ''))
      setMessage('Đã lưu cài đặt.')
      onSaved()
    } catch {
      setMessage('Không thể lưu cài đặt. Hãy kiểm tra phiên Admin và thử lại.')
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="panel" aria-labelledby="settings-title">
      <h2 id="settings-title">Cài đặt cửa hàng</h2>
      {loaded ? (
        <form className="stacked-form" onSubmit={save}>
          <label>Tên cửa hàng
            <input value={shop} onChange={(event) => setShop(event.target.value)} required maxLength={200} disabled={pending} />
          </label>
          <label>Ngưỡng set giá trị cao (VND)
            <input value={threshold} inputMode="numeric" onChange={(event) => setThreshold(event.target.value)}
              placeholder="Chưa đặt" disabled={pending} />
          </label>
          <button type="submit" disabled={pending}>{pending ? 'Đang lưu…' : 'Lưu cài đặt'}</button>
        </form>
      ) : message ? (
        <button type="button" onClick={() => { setMessage(''); setAttempt((value) => value + 1) }}>Tải lại</button>
      ) : <p role="status">Đang tải cài đặt…</p>}
      {message && <p role="status">{message}</p>}
      <p><a href="/api/backup">Tải bản sao lưu dữ liệu và ảnh</a></p>
      <div className="workspace-detail">
        <h3>Giao diện</h3>
        <label className="inline-form">Chế độ hiển thị <select value={theme} onChange={(event) => {
          const value = event.target.value
          if (value === 'system' || value === 'light' || value === 'dark') { setTheme(value); saveTheme(value) }
        }}>
          <option value="system">Theo hệ thống</option><option value="light">Sáng</option><option value="dark">Tối</option>
        </select></label>
      </div>
    </section>
  )
}
