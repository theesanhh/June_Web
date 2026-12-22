import { useState } from 'react'
import type { FormEvent } from 'react'
import CustomerExcelMapping from './CustomerExcelMapping'
import { HistoricalMapping, HistoricalOrders } from './HistoricalOrdersPanel'

type Preview = { sheet_count: number; embedded_media_count: number;
  sheets: { name: string; rows_declared: number | null; columns_declared: number | null;
    preview: (string | number | boolean | null)[][]; hidden: boolean }[] }

export default function ExcelImportPreview({ onCustomersSaved }: { onCustomersSaved?: () => void } = {}) {
  const [preview, setPreview] = useState<Preview | null>(null)
  const [sheetIndex, setSheetIndex] = useState(0)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [source, setSource] = useState<File | null>(null)
  const [refresh, setRefresh] = useState(0)
  const sheet = preview?.sheets[sheetIndex]

  async function inspect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const file = new FormData(event.currentTarget).get('workbook')
    if (!(file instanceof File) || !file.size) return
    if (file.size > 500 * 1024 * 1024) {
      setError('Dung lượng file Excel tối đa 500 MB.')
      return
    }
    setPending(true)
    setPreview(null)
    setSource(null)
    setError('')
    try {
      const response = await fetch('/api/import/preview', { method: 'POST', body: file, signal: AbortSignal.timeout(600_000) })
      if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
      const data = await response.json()
      if (!response.ok) throw new Error(data.detail || 'Không thể đọc file Excel.')
      setSheetIndex(0)
      setPreview(data)
      setSource(file)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Không thể xem trước file Excel.')
    } finally {
      setPending(false)
    }
  }

  return (<>
    <details className="workspace-detail">
      <summary>{onCustomersSaved ? 'Nhập khách hàng từ Excel' : 'Xem trước Excel lịch sử'}</summary>
      <form className="inline-form" onSubmit={inspect}>
        <label>Tệp Excel (.xlsx, tối đa 500 MB) <input type="file" accept=".xlsx" name="workbook" required disabled={pending}
          onChange={() => { setSource(null); setPreview(null); setError('') }} /></label>
        <button type="submit" disabled={pending}>{pending ? 'Đang đọc…' : 'Xem trước'}</button>
      </form>
      {error && <p className="form-error" role="alert">{error}</p>}
      {preview && <>
        <p>{preview.sheet_count} sheet · {preview.embedded_media_count} tệp đa phương tiện nhúng</p>
        <label>Sheet <select value={sheetIndex} onChange={(event) => setSheetIndex(Number(event.target.value))}>
          {preview.sheets.map((item, index) => <option key={item.name} value={index}>{item.name}{item.hidden && ' (ẩn)'}</option>)}
        </select></label>
      </>}
      {sheet && <>
        <p>Xem tối đa 15 dòng và 15 cột đầu của sheet {sheet.name}.</p>
        <div className="table-scroll"><table><tbody>{sheet.preview.map((row, index) => <tr key={index}>
          <th scope="row">{index + 1}</th>{row.map((value, column) => <td key={column}>{value === null ? '' : String(value)}</td>)}
        </tr>)}</tbody></table></div>
      </>}
      {source && sheet && (onCustomersSaved
        ? <CustomerExcelMapping key={sheetIndex} file={source} sheet={sheetIndex} headers={sheet.preview[0] ?? []} onSaved={onCustomersSaved} />
        : <HistoricalMapping key={sheetIndex} file={source} sheet={sheetIndex} headers={sheet.preview[0] ?? []}
          onSaved={() => setRefresh((value) => value + 1)} />)}
    </details>
    {!onCustomersSaved && <HistoricalOrders refresh={refresh} />}
    </>
  )
}
