# June OMS V1

Ứng dụng web nội bộ chạy local cho cửa hàng June. Nền tảng gồm API FastAPI, SQLite, migration Alembic và một tài khoản Admin dùng chung.

## Cài đặt trên Windows

Cần Python 3.11 trở lên và Node.js 22 LTS. Chạy PowerShell tại thư mục gốc của dự án.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
Push-Location frontend
npm ci
npm run build
Pop-Location
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m pytest -q
```

## Chạy local

Sau khi chạy migration, đặt mật khẩu Admin từ PowerShell tương tác. Mật khẩu dài 12–128 ký tự và được nhập ẩn.

```powershell
.\.venv\Scripts\python.exe -m backend.set_admin_password
```

Chạy lại lệnh trên để đổi mật khẩu và thu hồi mọi phiên đang hoạt động. Phiên đăng nhập hết hạn sau 8 giờ.

Sau khi cài đặt và build giao diện, mở `Start June OMS.cmd` để chạy migration, khởi động ứng dụng nếu cần và mở trang local. Launcher tạo bản sao trước khi nâng cấp SQLite hiện có. Migration SQLite chạy trong một giao dịch để có thể hoàn tác khi gặp lỗi. Nhật ký khởi động nằm ở `data/launcher-uvicorn.log`.

Để chạy bằng terminal và xem nhật ký trực tiếp, dùng lệnh dưới đây.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

- Trang chính [June OMS](http://127.0.0.1:8000/)
- Trạng thái API [Health](http://127.0.0.1:8000/api/health)
- Tài liệu API [Swagger UI](http://127.0.0.1:8000/docs)

SQLite mặc định lưu tại `data/june.sqlite3`. Nếu dùng tệp khác, đặt cùng giá trị `JUNE_DB_PATH` cho Alembic, lệnh đặt mật khẩu và Uvicorn. Phần này không cần dịch vụ ngoài hoặc khóa API.

Khi sửa giao diện, giữ FastAPI chạy và mở PowerShell thứ hai trong `frontend`. Chạy `npm run dev` và dùng URL do Vite in ra. Vite chuyển các yêu cầu `/api` tới FastAPI trên cổng 8000.

## Tiến độ

Đã triển khai giao diện trạng thái, migration SQLite, đăng nhập Admin, cài đặt cửa hàng và sao lưu dữ liệu cùng ảnh. Admin có thể đổi tên cửa hàng, đặt ngưỡng giá trị cao cho set bằng VND và chọn giao diện sáng, tối hoặc theo hệ thống. Chế độ hiển thị được lưu trong trình duyệt.

Trang **Tổng quan** hiển thị bảy ngày gần nhất, số lần giao và bom đã xác nhận, các việc đang chờ và xếp hạng theo số món đã giao. Nút **Thêm đơn hàng mới** mở bản nháp đang có. Admin có thể đổi thứ tự và ẩn từng mục trong trình duyệt đang dùng.

Mục **Khách hàng** hỗ trợ tạo và tìm hồ sơ, cập nhật Instagram, lưu nhiều địa chỉ giao hàng và xem lịch sử. Khi hai hồ sơ có cùng số điện thoại người mua, Admin có thể xác nhận liên kết để xem chung địa chỉ và lịch sử, rồi tách lại khi cần. Trong hồ sơ có thể tra đơn đã chốt và đơn lưu trữ nhập từ Excel, hoặc mở thẳng đơn đang quản lý.

Trong **Khách hàng → Nhập khách hàng từ Excel**, chọn file `.xlsx`, sheet, dòng bắt đầu và các cột thông tin. Cần ít nhất tên, Instagram hoặc số điện thoại người mua trên mỗi dòng. Có thể lưu địa chỉ giao, người nhận và ghi chú. Hãy lưu số điện thoại dưới dạng văn bản trong Excel để giữ số 0 đầu. Bản xem trước đánh dấu dòng có thể trùng theo Instagram, số điện thoại đã chuẩn hóa hoặc tên khi hồ sơ chỉ có tên. Khi xác nhận, ứng dụng lưu hồ sơ mới và ghi lại sheet cùng số dòng trong lịch sử. Các hồ sơ hiện có được giữ nguyên.

Admin cấp hoặc thu hồi quyền miễn cọc cho khách có đơn hoàn thành trong ba tháng gần đây. Có tùy chọn riêng cho set giá trị cao. Quyền hết hạn sau ba tháng kể từ đơn hoàn thành gần nhất và hệ thống kiểm tra lại mức cọc khi chốt đơn.

Trong form địa chỉ, có thể dán văn bản chứa người nhận, số điện thoại và địa chỉ để điền gợi ý. Admin xem lại trước khi lưu. Luồng dán văn bản dùng được với nội dung sao chép từ hội thoại và các trường có nhãn.

OCR ảnh chụp chạy local qua Tesseract với dữ liệu `vie` và `eng`. Cài engine và model nếu cần dùng ảnh, rồi khởi động lại June OMS. Có thể chỉ định đường dẫn tuyệt đối của chương trình qua `JUNE_TESSERACT` và thư mục model qua `JUNE_TESSDATA`. Ảnh và kết quả OCR được xử lý tạm trong bộ nhớ trước khi Admin duyệt. [Tài liệu cài model Tesseract](https://tesseract-ocr.github.io/tessdoc/Data-Files.html)

Mục **Sản phẩm** lưu SKU, danh mục, giá bán, giá nhập và phí về Việt Nam ước tính, link nguồn tùy chọn và lịch sử giá. Từng biến thể có màu, size, kiểu dáng và có thể đặt giá riêng. Sản phẩm và biến thể ngừng bán vẫn có thể tra cứu.

Một sản phẩm có thể cấu hình thành set, với cách đặt nguyên set hoặc đặt từng thành phần. Số món vật lý và số món quy đổi để tính freeship được lưu riêng.

Catalog nhận ảnh JPEG, PNG và WebP. Ảnh được chuẩn hóa sang WebP và lưu cạnh tệp SQLite trong thư mục có hậu tố `-media`. Ảnh trùng nội dung sau chuẩn hóa được dùng lại trong cùng hồ sơ sản phẩm.

Tìm ảnh trong catalog và khi nhập đơn hỗ trợ so khớp ảnh đã lưu cũng như gợi ý gần giống từ hình dạng và màu sắc. Admin chọn sản phẩm từ kết quả. Mức nhận diện ảnh chụp màn hình, ảnh cắt và ảnh ghép cần đánh giá khi bổ sung mô hình CLIP.

Admin có thể tải Excel nội bộ của catalog và đơn hàng. File đơn hàng hỗ trợ lọc theo trạng thái và tách phần tổng đơn khỏi từng dòng hàng. File catalog có bảng sản phẩm và bảng biến thể.

Mục **Xem trước Excel lịch sử** hiển thị sheet, ô mẫu và số tệp đa phương tiện nhúng. Admin chọn dòng đầu, ánh xạ cột, xem các dòng hợp lệ và xác nhận nhập. Mỗi dòng được lưu riêng trong lịch sử, liên kết khách theo Instagram hợp lệ và giữ cọc trống ở trạng thái chưa rõ. Dữ liệu lưu trữ lịch sử nằm ngoài nhu cầu đặt, vận chuyển và báo cáo doanh thu đang theo dõi. Dòng đã nhập từ cùng tệp được bỏ qua. Dòng có thể trùng với tệp khác cần được kiểm tra trước.

Các luồng đọc `.xlsx` hỗ trợ tệp tối đa 500 MB (524.288.000 byte). Ứng dụng ghi tệp tải lên vào thư mục tạm của Windows và xóa sau mỗi lượt xử lý. Giới hạn mỗi lượt nhập khách hoặc đơn lịch sử vẫn là 5.000 dòng trên sheet đã chọn. Tổng dung lượng giải nén tối đa 1 GiB, trong đó phần dữ liệu nạp vào bộ nhớ như bảng chuỗi và định dạng tối đa 64 MiB.

Mục **Đơn hàng** cho phép lưu một bản nháp, nhập giá và giảm giá theo dòng hoặc toàn đơn, rồi chốt và xác nhận cọc thực nhận. Có thể chốt trước khi có địa chỉ. Giá, biến thể và cấu hình set được chụp lại trên dòng đơn khi lưu nháp để giữ nguyên dữ liệu của đơn đã chốt. Tiền nhận bổ sung được ghi theo từng ngày giao dịch và cộng vào tổng thực nhận của đơn gốc.

Trước khi tạo lần giao, Admin có thể thêm sản phẩm, đổi hoặc bỏ phần chưa đặt và chưa giữ hàng trong kho. Hệ thống giữ phần đã mua hoặc đã giữ, lưu dữ liệu trước và sau thay đổi, và tính lại mức cọc yêu cầu theo các dòng còn lại.

Mục **Hàng cần đặt** tổng hợp số lượng còn thiếu từ đơn đã chốt. Admin chọn số lượng theo từng dòng nhu cầu trong mỗi đợt đặt. Set được tính nguyên set hoặc theo thành phần tùy cấu hình lưu lúc nhập đơn.

Khi nhà cung cấp xác nhận không giao, Admin ghi nhận phần thiếu ngay trên đợt đặt. Hệ thống giữ số lượng đã đặt ban đầu và đưa phần thiếu trở lại danh sách cần đặt hoặc cho phép sửa dòng đơn tương ứng trước khi tạo lần giao.

Mở một đợt đặt để kiểm hàng theo từng phần hàng về, nhập mã kiện và ghi riêng số lượng tốt hoặc lỗi. Set đặt nguyên được tách thành các món vật lý khi kiểm hàng.

Mục **Kiện hàng Trung Quốc** gom phiếu kiểm cùng mã kiện từ nhiều đợt đặt. Admin lưu tổng khối lượng cho cả kiện và xem các đợt, phiếu kiểm liên quan.

**Đặt dư cho kho** ghi đợt đặt riêng cho sản phẩm lẻ và biến thể. Mở đợt đó để xác nhận phần thực nhận, ghi tình trạng và nhập kho. Số đặt dư chỉ có thể phân bổ cho khách sau khi Admin nhập kho và chọn dòng đơn cần giữ hàng.

Mục **Soạn hàng** chọn số lượng từ hàng tốt đã kiểm, hỗ trợ giao một phần theo yêu cầu của khách và gộp đơn của cùng khách. Admin chọn địa chỉ, nhập phí và khoản trừ cọc để tính COD, sau đó in phiếu soạn và xác nhận đóng gói.

Khi khách yêu cầu giao trước thành phần của set, Admin chọn thành phần đã kiểm và xác nhận giá trị tiền hàng cho lần giao đó. Lần giao thành phần cuối dùng phần giá trị còn lại. Đơn hoàn thành khi khách đã nhận đủ thành phần hoặc nguyên set theo số lượng chốt.

Admin có thể nhập hãng và mã vận đơn, bàn giao kiện đã đóng gói và cập nhật kết quả giao hoặc hoàn. Đơn chuyển sang hoàn thành khi khách nhận đủ hàng. Mẫu Excel của hãng sẽ cần đối chiếu với tệp thực tế khi chọn được đơn vị vận chuyển.

Nút **Xuất Excel nội bộ** nhận các lần giao Admin chọn. Lần giao cần đủ thông tin, đã đóng gói và hoàn thành dịch vụ ngoài. Xuất lại cần xác nhận và từng lượt xuất được lưu lịch sử. File này phục vụ đối chiếu nội bộ của June.

Điền cột **Hãng** và **Mã vận đơn** trong file đã xuất để lưu nhiều mã cùng lúc. June OMS hiển thị kết quả xem trước và giữ lần giao ở bước đóng gói cho đến khi Admin xác nhận đã bàn giao. Dùng định dạng văn bản cho mã có số 0 ở đầu.

Số lần bom trong hồ sơ khách chỉ thay đổi khi Admin xác nhận trên lần giao thất bại hoặc đã hoàn. Trường hợp ghi nhận lỗi do hãng không tăng số lần bom. Admin có thể sửa quyết định và xem lịch sử trong hồ sơ khách.

Mục **Tài chính** ghi doanh thu tiền hàng khi giao thành công và ghi dòng tiền COD vào ngày hãng thực trả. Admin có thể đối soát nhiều vận đơn cùng hãng và xác nhận chênh lệch. Báo cáo mặc định lấy bảy ngày theo giờ Việt Nam và có thể tải Excel theo kỳ đang xem. Chỉ tiêu COD còn chờ đối soát phản ánh số dư tại thời điểm xuất. Phí ship và dịch vụ ngoài đang được hiển thị trong lần giao riêng với doanh thu hàng hóa.

Khi nhập hoặc bổ sung dòng đơn, Admin chọn hàng thường hoặc hàng sale. Báo cáo phân bổ phần giảm giá toàn đơn tỷ lệ theo tiền hàng sau giảm giá dòng, giữ tổng tiền chính xác đến đồng. Các dòng cũ không có phân loại được hiển thị ở mục riêng.

Mục **Kho có sẵn** nhập hàng đã thực nhận và kiểm tra, ghi nguồn, tình trạng và giá bán lại do Admin quyết định. Hàng hỏng có tồn vật lý riêng. Hàng hoàn cần mã lần giao đã hoàn về. Hàng hủy cần mã đơn và được giới hạn theo số lượng đã kiểm sau khi giữ đủ cho phần đơn tiếp tục. Admin có thể giữ hàng có thể bán cho dòng đơn sản phẩm lẻ, làm giảm nhu cầu đặt và tăng số lượng soạn được. Sổ lô hàng Excel ghi số lượng nhập, chưa phân bổ và có thể bán tại thời điểm xuất.

Admin có thể hủy toàn bộ đơn đã chốt trước khi tạo lần giao. Hệ thống lưu quyết định xử lý cọc, giải phóng hàng đã giữ trong kho và ghi tiền hoàn theo ngày thực tế. Lịch sử đặt hàng Trung Quốc của đơn bị hủy vẫn dùng được khi đối chiếu hàng về.

Với sản phẩm lẻ đã đặt, Admin có thể hủy một phần trước khi tạo lần giao, xác nhận cọc giữ lại và nhập lại các khoản giảm còn áp dụng. Khoản giữ cọc làm giảm số có thể trừ khi giao tiếp. Hệ thống giữ nguyên các giao dịch tiền đã nhận và số lượng đặt ban đầu.

Đơn nháp đưa vào thùng rác có thể được khôi phục trong 30 ngày nếu chỗ bản nháp đang trống. Hệ thống dọn bản nháp hết hạn khi có thao tác lưu, bỏ hoặc khôi phục bản nháp tiếp theo.

## Sao lưu và phục hồi dữ liệu local

Sau khi đăng nhập, chọn **Tải bản sao lưu dữ liệu và ảnh** trong **Cài đặt cửa hàng**. Có thể tạo bản sao vào thư mục `data/backups` bằng lệnh dưới đây.

```powershell
.\.venv\Scripts\python.exe -m backend.backup create
```

Trong lúc ứng dụng đang chạy, June OMS tạo tối đa một bản sao tự động mỗi ngày theo giờ Việt Nam. Bản sao nằm trong thư mục `backups` cạnh SQLite. Có thể đặt `JUNE_AUTO_BACKUP=0` nếu cần tắt lịch này. Chính sách xóa bản sao cũ và sao lưu Google Drive sẽ được chốt riêng.

Gói ZIP chứa SQLite, ảnh catalog và manifest kiểm tra toàn vẹn từng tệp. Giữ gói sao lưu trong thư mục riêng tư vì có dữ liệu cửa hàng và thông tin xác thực Admin. Các phiên đăng nhập bị loại khỏi bản sao. Để phục hồi, chọn một đường dẫn SQLite mới rồi trỏ `JUNE_DB_PATH` vào tệp đó khi chạy migration và khởi động ứng dụng. Ảnh được phục hồi vào thư mục dữ liệu cạnh SQLite.

```powershell
.\.venv\Scripts\python.exe -m backend.backup restore '.\data\backups\june-backup.zip' --output '.\data\restored.sqlite3'
$env:JUNE_DB_PATH = 'data/restored.sqlite3'
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
```
