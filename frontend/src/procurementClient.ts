export async function procurementRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/procurement${path}`, { cache: 'no-store', ...init })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  const data = await response.json()
  if (!response.ok) throw new Error((typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg) || 'Không thể xử lý đợt đặt hàng.')
  return data
}
