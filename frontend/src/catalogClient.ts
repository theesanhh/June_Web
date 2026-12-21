export const vnd = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND' })

export async function productsRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/products${path}`, { cache: 'no-store', ...options })
  if (response.status === 401) throw new Error('Phiên đã hết hạn. Hãy đăng nhập lại.')
  const data = await response.json()
  if (!response.ok) {
    throw new Error((typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg) || 'Không thể xử lý yêu cầu sản phẩm.')
  }
  return data
}
