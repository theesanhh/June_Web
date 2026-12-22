import { useEffect, useState } from 'react'
import { vnd } from './catalogClient'

type Dashboard = {
  money: { start: string; end: string; merchandise_revenue: number; cash_in: number; pending_cod: number;
    revenue_by_class: { normal: number; sale: number; unclassified: number } }
  products: { id: number; sku: string; name: string; units: number }[]
  customers: { id: number; name: string; instagram: string | null; units: number }[]
  work: { awaiting_completion: number; picking: number; packed: number; dispatched: number;
    failed: number; confirmed_bom: number; delivered: number }
}

const labels = { work: 'Công việc cần xử lý', products: 'Sản phẩm giao nhiều nhất', customers: 'Khách nhận nhiều món nhất' }
type Module = keyof typeof labels
type Preference = { module: Module; visible: boolean }
const defaults: Preference[] = [{ module: 'work', visible: true }, { module: 'products', visible: true }, { module: 'customers', visible: true }]
const preferenceKey = 'june-dashboard-layout'

function loadPreferences(): Preference[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(preferenceKey) ?? 'null')
    if (!Array.isArray(parsed)) return defaults
    const valid = parsed.filter((item): item is Preference => item && Object.hasOwn(labels, item.module) && typeof item.visible === 'boolean')
    if (new Set(valid.map((item) => item.module)).size !== defaults.length || valid.length !== defaults.length) return defaults
    return valid
  } catch {
    return defaults
  }
}

const showDate = (value: string) => value.split('-').reverse().join('/')

export default function DashboardPanel({ onNewOrder }: { onNewOrder: () => void }) {
  const [data, setData] = useState<Dashboard | null>(null)
  const [layout, setLayout] = useState(loadPreferences)
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      try {
        const response = await fetch('/api/dashboard', { signal: controller.signal, cache: 'no-store' })
        if (!response.ok) throw new Error(response.status === 401 ? 'Phiên đã hết hạn. Hãy đăng nhập lại.' : 'Không thể tải tổng quan.')
        const result: Dashboard = await response.json()
        if (!controller.signal.aborted) setData(result)
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Không thể tải tổng quan.')
      }
    }
    void load()
    return () => controller.abort()
  }, [reload])

  function saveLayout(next: Preference[]) {
    setLayout(next)
    try { localStorage.setItem(preferenceKey, JSON.stringify(next)) } catch { /* Keep the layout for this tab. */ }
  }

  function move(index: number, direction: number) {
    const next = [...layout]
    const [item] = next.splice(index, 1)
    next.splice(index + direction, 0, item)
    saveLayout(next)
  }

  return (
    <section className="panel workspace-panel" aria-labelledby="dashboard-title">
      <div className="actions dashboard-header">
        <h2 id="dashboard-title">Tổng quan</h2>
        <button type="button" className="primary-button" onClick={onNewOrder}>Thêm đơn hàng mới</button>
      </div>
      {error && <><p className="form-error" role="alert">{error}</p><button type="button" onClick={() => {
        setError(''); setReload((value) => value + 1)
      }}>Tải lại tổng quan</button></>}
      {!data && !error && <p role="status">Đang tải tổng quan…</p>}
      {data && <>
        <p>{showDate(data.money.start)} – {showDate(data.money.end)}</p>
        <dl className="dashboard-metrics">
          <div><dt>Doanh thu hàng hóa đã giao</dt><dd>{vnd.format(data.money.merchandise_revenue)}</dd></div>
          <div><dt>Doanh thu hàng thường</dt><dd>{vnd.format(data.money.revenue_by_class.normal)}</dd></div>
          <div><dt>Doanh thu hàng sale</dt><dd>{vnd.format(data.money.revenue_by_class.sale)}</dd></div>
          {data.money.revenue_by_class.unclassified !== 0 &&
            <div><dt>Doanh thu chưa phân loại</dt><dd>{vnd.format(data.money.revenue_by_class.unclassified)}</dd></div>}
          <div><dt>Tiền vào đã ghi nhận</dt><dd>{vnd.format(data.money.cash_in)}</dd></div>
          <div><dt>Lần giao thành công</dt><dd>{data.work.delivered}</dd></div>
          <div><dt>Lần bom đã xác nhận</dt><dd>{data.work.confirmed_bom}</dd></div>
        </dl>
        <details className="workspace-detail">
          <summary>Tùy chỉnh tổng quan</summary>
          <ul>{layout.map((item, index) => <li className="actions" key={item.module}>
            <label><input type="checkbox" checked={item.visible} onChange={(event) => saveLayout(layout.map((pref) =>
              pref.module === item.module ? { ...pref, visible: event.target.checked } : pref))} /> {labels[item.module]}</label>
            <button type="button" onClick={() => move(index, -1)} disabled={index === 0}>Lên</button>
            <button type="button" onClick={() => move(index, 1)} disabled={index === layout.length - 1}>Xuống</button>
          </li>)}</ul>
        </details>
        <div className="dashboard-grid">{layout.filter((item) => item.visible).map(({ module }) => (
          <section className="dashboard-card" key={module} aria-labelledby={`dashboard-${module}`}>
            <h3 id={`dashboard-${module}`}>{labels[module]}</h3>
            {module === 'work' && <dl>
              <div><dt>Đơn đang xử lý</dt><dd>{data.work.awaiting_completion}</dd></div>
              <div><dt>Lần giao đang soạn</dt><dd>{data.work.picking}</dd></div>
              <div><dt>Đã đóng gói, chờ bàn giao</dt><dd>{data.work.packed}</dd></div>
              <div><dt>Đang giao</dt><dd>{data.work.dispatched}</dd></div>
              <div><dt>Chờ hàng hoàn</dt><dd>{data.work.failed}</dd></div>
              <div><dt>COD chờ đối soát</dt><dd>{vnd.format(data.money.pending_cod)}</dd></div>
            </dl>}
            {module === 'products' && (data.products.length ? <dl>{data.products.map((item) => (
              <div key={item.id}><dt>{item.sku} · {item.name}</dt><dd>{item.units} món</dd></div>
            ))}</dl> : <p>Chưa có sản phẩm đã giao trong kỳ.</p>)}
            {module === 'customers' && (data.customers.length ? <dl>{data.customers.map((item) => (
              <div key={item.id}><dt>{item.name || item.instagram || `Khách #${item.id}`}</dt><dd>{item.units} món</dd></div>
            ))}</dl> : <p>Chưa có khách nhận hàng trong kỳ.</p>)}
          </section>
        ))}</div>
      </>}
    </section>
  )
}
