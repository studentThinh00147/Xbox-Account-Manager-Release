# PRODUCT REQUIREMENTS DOCUMENT

## XBOX ACCOUNT MANAGER

Ứng dụng Windows Desktop quản lý tập trung nhiều tài khoản Xbox/Microsoft

| Hạng mục                         | Thông tin                                                     |
| -------------------------------- | ------------------------------------------------------------- |
| Phiên bản theo nội dung tài liệu | 0.2                                                           |
| Trạng thái                       | Draft – chờ xác nhận các câu hỏi mở (mục 13 của tài liệu này) |
| Nền tảng                         | Windows Desktop (Windows 10 22H2 / Windows 11 – đề xuất)      |
| Loại sản phẩm                    | Công cụ quản lý tài khoản cá nhân                             |
| Ngày cập nhật                    | 16/10/2026                                                    |

**Quy ước đọc tài liệu:** PRD định nghĩa nghiệp vụ, yêu cầu, scope, luồng người dùng, tiêu chí nghiệm thu, UI và roadmap. Nguyên tắc triển khai thuộc [TechSpec.md](TechSpec.md), kiến trúc thuộc [Architecture.md](Architecture.md), schema thuộc [DatabaseSchema.md](DatabaseSchema.md).

**Nguồn số dư MVP:** Reverse Microsoft Login API cho xác thực, tiếp theo Internal Microsoft/Xbox API lấy số dư; chỉ bật tích hợp sau khi qua cổng xác minh khả thi và quyền sử dụng tại [TechSpec.md](TechSpec.md). Dữ liệu số dư mới nhất được lưu hợp nhất trong `accounts`; lịch sử batch và lỗi thuộc `sync_batches` và `sync_account_errors` theo [DatabaseSchema.md](DatabaseSchema.md).

### Lịch sử thay đổi

| Phiên bản | Ngày       | Mô tả                                                                                                                                                                         |
| --------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0.1       | —          | Bản nháp ban đầu: tổng quan, user story, yêu cầu chức năng/phi chức năng, phạm vi MVP, tiêu chí nghiệm thu.                                                                   |
| 0.2       | 16/10/2026 | Bổ sung: đánh giá khả thi nguồn số dư, kiến trúc, mô hình dữ liệu, quy tắc trạng thái, đặc tả giao diện, bảo mật, kế hoạch kiểm thử, lộ trình, rủi ro, câu hỏi mở, thuật ngữ. |

## 1. Product Overview

### 1.1. Product Description

Xbox Account Manager là ứng dụng Windows Desktop hỗ trợ người dùng quản lý tập trung nhiều tài khoản Xbox/Microsoft trên cùng một giao diện.

Ứng dụng cho phép người dùng lưu danh sách tài khoản, theo dõi số dư tài khoản, kiểm tra thông tin và chủ động đồng bộ dữ liệu khi cần thiết.

Mục tiêu là giảm thời gian đăng nhập, kiểm tra từng tài khoản riêng lẻ và hạn chế sai sót trong quá trình quản lý số lượng lớn tài khoản.

### 1.2. Problem Statement

Khi quản lý nhiều tài khoản Xbox/Microsoft, người dùng gặp các vấn đề:

- Phải đăng nhập từng tài khoản để kiểm tra số dư.
- Khó theo dõi và đối chiếu số dư của nhiều tài khoản cùng lúc.
- Tốn thời gian cập nhật thông tin thủ công.
- Khó xác định tài khoản nào đã được kiểm tra, tài khoản nào chưa cập nhật hoặc gặp lỗi.
- Khó quản lý danh sách tài khoản khi số lượng tăng lên hàng trăm hoặc hàng nghìn.

### 1.3. Product Goals

- Quản lý tập trung từ 1.000 đến 30.000+ tài khoản trong một ứng dụng Windows Desktop độc lập.
- Cho phép lưu trữ an toàn thông tin đăng nhập (Email và Mật khẩu được mã hóa bảo vệ qua Windows DPAPI) để phục vụ luồng tự động đăng nhập (Automated Login) trích xuất token.
- Hiển thị danh sách tài khoản và số dư trên cùng một giao diện với cơ chế ảo hóa render mượt mà.
- Hỗ trợ lấy số dư tự động theo phương thức được triển khai và cho phép chủ động bắt đầu đồng bộ.
- Cung cấp trạng thái cập nhật để người dùng biết dữ liệu nào còn mới, dữ liệu nào đã cũ hoặc gặp lỗi.
- Đóng gói ứng dụng thành file .exe để cài đặt hoặc chạy trên Windows theo phương thức bàn giao đã thống nhất.

### 1.4. Target Users

Người dùng cá nhân sở hữu hoặc được ủy quyền quản lý nhiều tài khoản Xbox/Microsoft và cần theo dõi số dư tập trung.

### 1.5. Success Metrics

- Có thể thêm, xem, cập nhật, xóa và import hàng loạt tài khoản trong danh sách.
- Có thể quản lý mượt mà tới 30.000 bản ghi tài khoản mà không gây giật lag hoặc treo ứng dụng.
- Hiển thị rõ số dư, trạng thái đồng bộ và thời điểm cập nhật gần nhất.
- Không hiển thị số dư cũ như thể đó là dữ liệu mới nhất.
- Có thể bàn giao và chạy ứng dụng theo môi trường Windows đã thống nhất.

## 2. User Stories

| ID    | User Story                                                                           | Ưu tiên |
| ----- | ------------------------------------------------------------------------------------ | ------- |
| US-01 | Là người dùng, tôi muốn thêm tài khoản vào danh sách để quản lý tập trung.           | Must    |
| US-02 | Là người dùng, tôi muốn xem danh sách tài khoản và số dư để nhanh chóng đối chiếu.   | Must    |
| US-03 | Là người dùng, tôi muốn chủ động đồng bộ số dư để cập nhật dữ liệu khi cần.          | Must    |
| US-04 | Là người dùng, tôi muốn đăng nhập hoặc xác thực lại tài khoản thủ công khi cần.      | Must    |
| US-05 | Là người dùng, tôi muốn xem chi tiết và cập nhật thông tin cơ bản tài khoản.         | Must    |
| US-06 | Là người dùng, tôi muốn xóa tài khoản khỏi danh sách quản lý.                        | Must    |
| US-07 | Là người dùng, tôi muốn biết tài khoản nào đồng bộ thất bại và lý do để xử lý.       | Must    |
| US-08 | Là người dùng, tôi muốn tìm kiếm hoặc lọc tài khoản để quản lý danh sách lớn.        | Should  |
| US-09 | Là người dùng, tôi muốn ứng dụng ghi nhớ danh sách tài khoản sau khi đóng và mở lại. | Must    |

## 3. Functional Requirements

### FR-01: Account Management

- Cho phép thêm tài khoản đơn lẻ vào danh sách (Email và tùy chọn Mật khẩu).
- Hỗ trợ tính năng Bulk Import nhập hàng loạt số lượng lớn tài khoản từ tệp dữ liệu (định dạng `email:password` hoặc CSV/TXT).
- Cho phép xem thông tin cơ bản của từng tài khoản.
- Cho phép chỉnh sửa thông tin quản lý do người dùng cung cấp (display name, note, tags, password).
- Cho phép xóa tài khoản đơn lẻ hoặc xóa hàng loạt (Bulk Delete) khỏi danh sách sau khi xác nhận.
- Ngăn việc thêm trùng tài khoản theo định danh email đã chuẩn hóa (case-insensitive).
- Hỗ trợ quản lý quy mô mở rộng lên đến 30.000+ tài khoản (hạn mức hệ thống 50.000 tài khoản).

### FR-02: Balance Monitoring

- Hiển thị số dư của từng tài khoản khi dữ liệu có sẵn và lấy được từ nguồn hợp lệ.
- Hiển thị đơn vị tiền tệ hoặc loại số dư tương ứng nếu nguồn dữ liệu cung cấp.
- Phân biệt số dư đã cập nhật, dữ liệu cũ, chưa có dữ liệu và lỗi truy xuất.
- Không tự suy diễn số dư khi nguồn dữ liệu không trả về thông tin hợp lệ.

### FR-03: Manual Synchronization

- Cung cấp thao tác đồng bộ do người dùng chủ động kích hoạt.
- Cho phép đồng bộ một tài khoản hoặc nhiều tài khoản.
- Hiển thị trạng thái tiến trình đồng bộ.
- Thông báo số tài khoản thành công, thất bại và chưa xử lý.
- Cho phép thử lại các tài khoản thất bại.
- Không làm mất dữ liệu hợp lệ đã lưu khi lần đồng bộ mới thất bại.

### FR-04: Authentication

- Cho phép lưu trữ thông tin xác thực gồm Email (identifier) và Mật khẩu (được mã hóa bảo vệ qua Windows DPAPI CurrentUser scope) phục vụ cơ chế tự động đăng nhập (Automated Headless / API Login) trích xuất token.
- Tuyệt đối không lưu mật khẩu dưới dạng văn bản thuần (Zero Plaintext Password in Storage).
- Mật khẩu chỉ được giải mã trong bộ nhớ RAM tạm thời theo nguyên tắc Just-In-Time khi thực hiện đăng nhập và lập tức giải phóng sau khi có token.
- Khi thu hồi hoặc xóa phiên xác thực (Clear Auth Credentials), chỉ xóa token trong `encrypted_secret_blob`, bảo toàn `encrypted_password_blob` để worker có thể tự động đăng nhập lại sau đó.
- Hiển thị trạng thái cần đăng nhập lại khi phiên xác thực hết hạn hoặc thông tin đăng nhập không chính xác.
- Tuân thủ cơ chế xác thực và giới hạn truy cập của nền tảng Microsoft.

### FR-05: Search and Filtering

- Tìm kiếm tài khoản theo định danh hoặc thông tin hiển thị.
- Lọc tài khoản theo trạng thái đồng bộ.
- Cho phép nhận diện nhanh tài khoản chưa có số dư hoặc đang gặp lỗi.

### FR-06: Local Data Persistence

- Lưu danh sách tài khoản và dữ liệu cần thiết để ứng dụng hoạt động qua các lần khởi chạy.
- Giữ lại số dư hợp lệ gần nhất cùng thời điểm cập nhật.
- Xóa tài khoản khỏi danh sách quản lý theo xác nhận của người dùng.
- Làm rõ trong thiết kế kỹ thuật việc xóa dữ liệu tài khoản có đồng thời xóa thông tin xác thực cục bộ hay không (đề xuất tại mục 5.4 của TechSpec.md, tương ứng mục 14.4 nguồn).

### FR-07: Error Handling and Logging

- Hiển thị thông báo dễ hiểu khi mất kết nối, xác thực thất bại hoặc nguồn dữ liệu không khả dụng.
- Ghi nhận kết quả đồng bộ và thông tin lỗi cần thiết để hỗ trợ xử lý sự cố.
- Không ghi mật khẩu, mã xác thực hoặc token nhạy cảm vào log.
- Phân biệt lỗi của một tài khoản với lỗi khiến toàn bộ ứng dụng không hoạt động.

## 4. Non-Functional Requirements

| ID     | Yêu cầu                                                                                                                                                                                                                               | Chỉ tiêu đề xuất                                                                                                                 |
| ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| NFR-01 | Performance: Hỗ trợ danh sách quy mô lớn từ 1.000 đến 30.000+ tài khoản. Thao tác xem danh sách, tìm kiếm và lọc phản hồi mượt mà nhờ cơ chế ảo hóa Viewport. Thao tác chèn hàng loạt (Bulk Insert) cực nhanh trong 1 transaction SQLite WAL.   | Khởi động ≤ 2 giây. Tìm kiếm/lọc phân trang ≤ 100 ms. Chèn 10.000 tài khoản ≤ 2.5 giây. Giao diện luôn phản hồi (không freeze > 200 ms).                       |
| NFR-02 | Security: Bảo vệ thông tin xác thực và dữ liệu nhạy cảm lưu cục bộ. Không lưu mật khẩu hoặc token dạng văn bản thuần. Tuyệt đối không rò rỉ thông tin đăng nhập trong file log, console hoặc exception.                              | Toàn bộ password blob và session token đều được mã hóa bằng Windows DPAPI (CurrentUser scope). Log Sanitizer che giấu mọi dạng credentials. |
| NFR-03 | Reliability: Lỗi đồng bộ của một tài khoản không làm mất dữ liệu của tài khoản khác. Dữ liệu được giữ nguyên khi đóng ứng dụng bình thường hoặc khi mạng lỗi. Trạng thái lỗi thể hiện rõ.                                             | Ghi dữ liệu theo transaction. Tắt ứng dụng đột ngột không làm hỏng cơ sở dữ liệu (SQLite WAL).                                   |
| NFR-04 | Usability: Giao diện dễ hiểu, tập trung vào danh sách và số dư. Thao tác thêm, xóa, xác thực, đồng bộ dễ tìm. Có phản hồi trực quan khi đang chạy/hoàn tất.                                                                           | Người dùng mới hoàn thành “thêm tài khoản → đồng bộ” trong ≤ 3 phút không cần hướng dẫn.                                         |
| NFR-05 | Compatibility: Chạy trên phiên bản Windows được thống nhất. Bàn giao .exe và các thành phần phụ thuộc cần thiết.                                                                                                                      | Windows 10 22H2 trở lên, 64-bit. Bản self-contained hoặc kèm installer cài runtime.                                              |

## 5. User Flow

### Flow A: Add Account

1. Người dùng mở ứng dụng.
2. Chọn chức năng thêm tài khoản đơn lẻ.
3. Nhập Email (bắt buộc) và Mật khẩu (tùy chọn để phục vụ tự động hóa đăng nhập), cùng các thông tin quản lý tùy chọn (display name, note, tags).
4. Ứng dụng kiểm tra dữ liệu đầu vào và định danh trùng lặp.
5. Mật khẩu được mã hóa an toàn qua DPAPI trước khi lưu xuống SQLite; tài khoản được thêm vào danh sách nếu hợp lệ.
6. Hệ thống sẵn sàng kích hoạt luồng tự động đăng nhập hoặc đồng bộ lấy số dư.

### Flow B: Synchronize Balance

1. Người dùng mở danh sách tài khoản.
2. Chọn một tài khoản hoặc yêu cầu đồng bộ nhiều tài khoản.
3. Ứng dụng kiểm tra trạng thái xác thực và điều kiện truy xuất dữ liệu.
4. Ứng dụng thực hiện Reverse Microsoft Login để xác thực, sau đó gọi Internal Microsoft/Xbox API lấy dữ liệu số dư đã được phê duyệt.
5. Dữ liệu hợp lệ được cập nhật và lưu lại.
6. Giao diện hiển thị kết quả, thời điểm cập nhật và lỗi nếu có.

### Flow C: Re-authenticate Account

1. Người dùng chọn tài khoản cần xác thực lại.
2. Ứng dụng mở luồng đăng nhập được hỗ trợ.
3. Người dùng hoàn tất xác thực.
4. Ứng dụng cập nhật trạng thái tài khoản.
5. Người dùng thực hiện đồng bộ lại khi cần.

### Flow D: Remove Account

1. Người dùng chọn một hoặc nhiều tài khoản cần xóa.
2. Ứng dụng yêu cầu xác nhận.
3. Tài khoản và thông tin xác thực liên quan được loại khỏi danh sách quản lý.
4. Dữ liệu lỗi liên quan được tự động xóa theo quan hệ ràng buộc cascade.

### Flow E: Bulk Import Accounts

1. Người dùng chọn chức năng Import tài khoản hàng loạt (tệp `.txt` hoặc `.csv`).
2. Tệp chứa danh sách tài khoản theo định dạng `email:password` hoặc phân tách bằng dấu phẩy/chấm phẩy.
3. Ứng dụng đọc và phân tích cú pháp dữ liệu:
   - Chuẩn hóa định dạng email (`strip().lower()`).
   - Lọc trùng lặp so với database và trong chính tệp tải lên.
   - Kiểm tra validation mật khẩu.
4. Hệ thống mã hóa mật khẩu và chèn toàn bộ danh sách hợp lệ vào SQLite trong một giao dịch đơn (Batch Transaction).
5. Ứng dụng thông báo chi tiết: số lượng tài khoản thêm thành công, số lượng trùng lặp bị bỏ qua, và danh sách các dòng lỗi cú pháp.

## 6. MVP Scope

### In Scope

- Ứng dụng Windows Desktop độc lập.
- Quản lý danh sách mở rộng lên tới 30.000+ tài khoản (hạn mức tối đa 50.000).
- Thêm tài khoản đơn lẻ hoặc Import hàng loạt danh sách lớn từ tệp (`email:password`).
- Lưu trữ mật khẩu và token mã hóa an toàn qua Windows DPAPI (CurrentUser scope).
- Thêm, xem, chỉnh sửa thông tin quản lý, đổi mật khẩu và xóa đơn/xóa hàng loạt tài khoản.
- Hiển thị số dư lấy được từ nguồn dữ liệu được hỗ trợ.
- Đồng bộ thủ công một tài khoản hoặc nhiều tài khoản.
- Đăng nhập tự động hoặc xác thực lại thủ công.
- Hiển thị trạng thái đồng bộ và thời điểm cập nhật.
- Tìm kiếm, lọc tài khoản với phân trang tối ưu.
- Lưu dữ liệu cần thiết qua các lần khởi chạy.
- Xử lý lỗi cơ bản và ghi log an toàn (Zero leakage).
- Bàn giao file .exe theo môi trường đã thống nhất.
- Hiển thị số dư lấy được từ nguồn dữ liệu được hỗ trợ.
- Đồng bộ thủ công một tài khoản hoặc nhiều tài khoản.
- Đăng nhập hoặc xác thực lại thủ công.
- Hiển thị trạng thái đồng bộ và thời điểm cập nhật.
- Tìm kiếm, lọc tài khoản ở mức cơ bản.
- Lưu dữ liệu cần thiết qua các lần khởi chạy.
- Xử lý lỗi cơ bản và ghi log an toàn.
- Bàn giao file .exe theo môi trường đã thống nhất.

### Out of Scope

- Tự động đồng bộ định kỳ khi người dùng không kích hoạt.
- Mua hàng, nạp tiền hoặc thực hiện giao dịch trên tài khoản.
- Thay đổi mật khẩu hoặc quản lý bảo mật tài khoản Microsoft.
- Hỗ trợ đăng nhập tự động hàng loạt nếu phương thức đó không được nền tảng cho phép.
- Đồng bộ dữ liệu qua nhiều máy tính hoặc cloud.
- Phân quyền nhiều người dùng.
- Dashboard thống kê nâng cao, biểu đồ lịch sử và cảnh báo tùy chỉnh.
- Cam kết lấy được số dư cho mọi loại tài khoản hoặc mọi khu vực nếu nguồn dữ liệu không hỗ trợ.

## 7. Assumptions and Constraints

- Ứng dụng phục vụ nhu cầu quản lý cá nhân.
- Người dùng có quyền truy cập hợp pháp vào các tài khoản được quản lý.
- Phương thức lấy số dư phải được xác minh về tính khả thi, quyền truy cập và độ ổn định trước khi cam kết nghiệm thu.
- Không mặc định mọi API Xbox hoặc Xbox Live đều cung cấp số dư tài khoản Microsoft.
- Khả năng lấy số dư, loại số dư và giới hạn truy cập có thể khác nhau theo dịch vụ, tài khoản và khu vực.
- Quy mô 30.000+ tài khoản là quy mô lưu trữ và hiển thị dữ liệu cục bộ, không đồng nghĩa với việc gửi hàng loạt yêu cầu mạng đồng thời (mạng tuân thủ throttling 3-5 tác vụ đồng thời).
- Cần xác định rõ ứng dụng chạy trên một máy tính hay nhiều máy tính và cách sao lưu dữ liệu.

## 8. Acceptance Criteria

MVP được xem là đáp ứng yêu cầu khi:

1. Người dùng có thể thêm, xem, chỉnh sửa, đổi mật khẩu, xóa và import hàng loạt tài khoản.
2. Hệ thống ngăn hoặc cảnh báo tài khoản trùng theo quy tắc đã thống nhất.
3. Danh sách có thể quản lý tới 30.000 tài khoản trong điều kiện kiểm thử đã xác định.
4. Người dùng có thể kích hoạt đồng bộ thủ công cho một tài khoản hoặc nhiều tài khoản.
5. Kết quả đồng bộ thể hiện rõ thành công, thất bại, thời điểm cập nhật và trạng thái dữ liệu.
6. Lỗi của một tài khoản không làm mất dữ liệu đã lưu của các tài khoản khác.
7. Ứng dụng giữ lại dữ liệu cần thiết sau khi đóng và mở lại.
8. Thông tin xác thực không bị ghi vào log dưới dạng dữ liệu nhạy cảm.
9. Các chức năng thuộc MVP vượt qua bộ kiểm thử nghiệm thu đã thống nhất.
10. File .exe được bàn giao và chạy được trên môi trường Windows đã thống nhất.

**Điều kiện nghiệm thu quan trọng:** Khả năng truy xuất số dư thực tế phải được chứng minh bằng một phương thức khả thi và được phép sử dụng. Nếu không có nguồn dữ liệu đáp ứng yêu cầu, không được coi chức năng số dư tự động là đã hoàn thành chỉ vì giao diện đã hiển thị được số liệu mẫu.

## 9. Quy tắc nghiệp vụ & Trạng thái đồng bộ

Thiết kế kỹ thuật chi tiết và cách suy ra trạng thái được tham chiếu tại mục 6 của [TechSpec.md](TechSpec.md).

### 9.1. Trạng thái đồng bộ

| Trạng thái                      | Điều kiện                                                                                         | Hiển thị đề xuất                           |
| ------------------------------- | ------------------------------------------------------------------------------------------------- | ------------------------------------------ |
| Chưa có dữ liệu (NoData)        | Chưa từng lấy số dư thành công.                                                                   | Dấu “—”, nhãn xám.                         |
| Đang đồng bộ (Syncing)          | Tác vụ đồng bộ đang chạy.                                                                         | Biểu tượng xoay, thanh tiến trình.         |
| Mới (Fresh)                     | Lần thành công gần nhất trong ngưỡng “mới”.                                                       | Số dư + nhãn xanh.                         |
| Cũ (Stale)                      | Lần thành công gần nhất vượt ngưỡng “mới”, hoặc lần đồng bộ mới nhất thất bại nhưng còn số dư cũ. | Số dư mờ + nhãn vàng + thời điểm cập nhật. |
| Cần đăng nhập lại (NeedsReauth) | Phiên xác thực hết hạn / bị từ chối.                                                              | Nhãn cam + nút “Xác thực lại”.             |
| Lỗi (Error)                     | Lỗi mạng, nguồn không khả dụng, hoặc phân tích dữ liệu thất bại.                                  | Nhãn đỏ + lý do (tooltip/chi tiết).        |

### 9.2. Quy tắc

- Ngưỡng “Mới”: mặc định 24 giờ, cho phép chỉnh trong Cài đặt (cần xác nhận).
- Chống trùng: so sánh Identifier sau khi cắt khoảng trắng và đổi chữ thường; trùng thì chặn và báo tài khoản đã tồn tại.
- Số dư không hợp lệ: nếu dữ liệu trả về không phân tích được → coi là lỗi, không ghi đè số dư cũ.
- Xóa tài khoản: cần xác nhận hai bước khi xóa nhiều tài khoản cùng lúc.
- Tổng số dư: chỉ cộng các tài khoản cùng đơn vị tiền tệ; khác tiền tệ hiển thị tổng theo từng loại, không tự quy đổi.

## 10. Đặc tả giao diện người dùng

Nội dung này tương ứng mục 13 trong nguồn.

### 10.1. Màn hình chính

- Thanh công cụ: Thêm tài khoản · Đồng bộ đã chọn · Đồng bộ tất cả · Thử lại các tài khoản lỗi · Hủy.
- Ô tìm kiếm + bộ lọc trạng thái (Tất cả / Mới / Cũ / Lỗi / Cần đăng nhập lại / Chưa có dữ liệu).
- Bảng danh sách (ảo hóa dòng): ô chọn, Tài khoản, Tên hiển thị, Số dư, Tiền tệ, Trạng thái, Cập nhật lần cuối, Ghi chú, Thao tác.
- Thanh trạng thái dưới cùng: tổng số tài khoản · thành công/thất bại/chưa xử lý của lần đồng bộ gần nhất · tiến trình.

### 10.2. Các hộp thoại

| Hộp thoại            | Nội dung và hành vi                                                                                      |
| -------------------- | -------------------------------------------------------------------------------------------------------- |
| Thêm / sửa tài khoản | Identifier, tên hiển thị, ghi chú, nhóm. Nút “Xác thực” bắt đầu luồng Reverse Microsoft Login đã qua cổng xác minh. Báo lỗi trùng ngay tại trường. |
| Chi tiết tài khoản   | Thông tin cơ bản, số dư, trạng thái, lịch sử vài lần đồng bộ gần nhất, nút Xác thực lại / Đồng bộ / Xóa. |
| Tiến trình đồng bộ   | Thanh tiến trình, đếm thành công/thất bại/chưa xử lý, danh sách lỗi, nút Hủy và Thử lại tài khoản lỗi.   |
| Xác nhận xóa         | Nêu rõ dữ liệu sẽ bị xóa (kể cả thông tin xác thực cục bộ).                                              |
| Cài đặt              | Ngưỡng “Mới”, số tác vụ đồng thời, thư mục log, sao lưu/khôi phục dữ liệu.                               |

### 10.3. Thông báo lỗi (ví dụ)

| Trường hợp                   | Thông báo                                                             |
| ---------------------------- | --------------------------------------------------------------------- |
| Mất kết nối mạng             | “Không thể kết nối. Kiểm tra mạng và thử lại. Số dư cũ vẫn được giữ.” |
| Phiên hết hạn                | “Phiên đăng nhập đã hết hạn. Nhấn Xác thực lại để tiếp tục.”          |
| Nguồn dữ liệu không khả dụng | “Không lấy được số dư từ nguồn hiện tại. Thử lại sau.”                |
| Tài khoản trùng              | “Tài khoản này đã có trong danh sách.”                                |

## 11. Lộ trình triển khai

Ước tính cho 1 lập trình viên, cần điều chỉnh sau PoC. Chi tiết nguồn dữ liệu xem [TechSpec.md, mục 3](TechSpec.md).

| Giai đoạn                        | Nội dung                                                                                                                                  | Thời lượng | Sản phẩm                            |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---------- | ----------------------------------- |
| Giai đoạn 0: PoC khả thi         | Kiểm chứng Reverse Microsoft Login/Internal Microsoft/Xbox API theo [TechSpec.md](TechSpec.md), mục 3; Go/No-Go.                                                                                           | 1–2 tuần   | Báo cáo PoC, quyết định phương án.  |
| Giai đoạn 1: Nền tảng            | Khung ứng dụng, SQLite, quản lý tài khoản (thêm/sửa/xóa/chống trùng), danh sách ảo hóa, tìm kiếm/lọc; bản chạy được với dữ liệu tài khoản chưa đồng bộ. | 2–3 tuần   | Bản chạy được với dữ liệu tài khoản chưa đồng bộ. |
| Giai đoạn 2: Xác thực & đồng bộ  | Đồng bộ một/nhiều tài khoản. AuthService và adapter Reverse Microsoft Login/Internal API, hàng đợi đồng bộ, trạng thái, thử lại, hủy.                              | 3–4 tuần   | Bản đồng bộ một/nhiều tài khoản.    |
| Giai đoạn 3: Hoàn thiện          | Log an toàn, xử lý lỗi, sao lưu, cài đặt, tối ưu hiệu năng 30.000 tài khoản.                                                               | 1–2 tuần   | Bản release candidate.              |
| Giai đoạn 4: Kiểm thử & bàn giao | Chạy bộ test nghiệm thu, đóng gói .exe, tài liệu hướng dẫn.                                                                               | 1–2 tuần   | File .exe, hướng dẫn sử dụng.       |

**Tổng ước tính:** khoảng 8–13 tuần, phụ thuộc kết quả PoC.

## 12. Rủi ro & Biện pháp giảm thiểu

| Rủi ro                                                | Mức độ     | Biện pháp                                                                                    |
| ----------------------------------------------------- | ---------- | -------------------------------------------------------------------------------------------- |
| Không có nguồn hợp lệ để lấy số dư                    | Cao        | PoC sớm cho Reverse Microsoft Login/Internal API; Go/No-Go trước khi bật tích hợp thật.                    |
| Microsoft đổi giao diện/API làm hỏng cách lấy dữ liệu | Cao        | Cô lập trong adapter tích hợp; theo dõi lỗi hợp đồng API và cập nhật sau khi xác minh.                         |
| Bị giới hạn tốc độ / yêu cầu xác minh bổ sung         | Trung bình | Giới hạn đồng thời, độ trễ giữa yêu cầu, không tự động hóa vượt kiểm tra; báo trạng thái rõ. |
| Vi phạm điều khoản dịch vụ của Microsoft              | Cao        | Rà soát điều khoản; chỉ dùng tài khoản hợp pháp; người dùng tự xác thực; không né bảo vệ.    |
| Rò rỉ token/dữ liệu cục bộ                            | Cao        | DPAPI, log lọc dữ liệu nhạy cảm, không telemetry, cân nhắc mã hóa DB.                        |
| Hiệu năng giảm với 30.000 tài khoản                   | Thấp       | Ảo hóa danh sách, truy vấn có chỉ mục, xử lý nền, batch insert transactions.                  |
| Phạm vi mở rộng ngoài MVP                             | Trung bình | Bám mục Out of Scope; ghi nhận yêu cầu mới vào backlog giai đoạn sau.                        |

## 13. Câu hỏi mở cần xác nhận

1. Định danh tài khoản: dùng email Microsoft làm khóa duy nhất có phù hợp không, hay cần thêm gamertag?
2. Loại số dư: cần lấy số dư nào (Microsoft account balance, thẻ quà tặng, Xbox Game Pass, điểm thưởng…)?
3. Khu vực / tiền tệ: các tài khoản thuộc những khu vực nào? Có cần hiển thị tổng theo từng tiền tệ không?
4. Phương thức xác thực: người dùng chấp nhận tự đăng nhập (kể cả MFA) cho từng tài khoản, hay muốn quy trình khác?
5. Số lượng thực tế: thường đồng bộ bao nhiêu tài khoản mỗi lần và tần suất? (ảnh hưởng thiết kế giới hạn tốc độ).
6. Môi trường Windows: phiên bản tối thiểu, một hay nhiều máy, có cần installer hay chỉ file .exe chạy trực tiếp?
7. Sao lưu dữ liệu: có cần sao lưu/khôi phục, xuất CSV/Excel không?
8. Ngưỡng dữ liệu “cũ”: 24 giờ có phù hợp không?
9. Ngôn ngữ giao diện: chỉ tiếng Việt hay thêm tiếng Anh?
10. Chính sách xóa: đồng ý xóa toàn bộ dữ liệu và thông tin xác thực khi xóa tài khoản (xem chính sách xóa tại [TechSpec.md](TechSpec.md))?

## 14. Thuật ngữ

| Thuật ngữ  | Định nghĩa                                                                             |
| ---------- | -------------------------------------------------------------------------------------- |
| MVP        | Minimum Viable Product – phiên bản tối thiểu đủ dùng đầu tiên.                         |
| PoC        | Proof of Concept – thử nghiệm chứng minh tính khả thi.                                 |
| DPAPI      | Data Protection API của Windows – mã hóa dữ liệu gắn với người dùng Windows.           |
| MFA        | Xác thực đa yếu tố.                                                                    |
| SQLite WAL | Chế độ ghi nhật ký giúp cơ sở dữ liệu an toàn khi tắt đột ngột.                        |
| Stale      | Dữ liệu đã cũ: có số dư nhưng quá ngưỡng thời gian hoặc lần đồng bộ mới nhất thất bại. |
