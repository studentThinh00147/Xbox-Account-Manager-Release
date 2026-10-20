# TECHNICAL SPECIFICATION

## Xbox Account Manager

| Thuộc tính | Thông tin |
|---|---|
| Phiên bản nội dung nguồn | 0.2 (tên file nguồn ghi v1.1) |
| Trạng thái | Đề xuất kỹ thuật; còn phụ thuộc PoC và câu hỏi mở trong [PRD.md](PRD.md#13-câu-hỏi-mở-cần-xác-nhận) |
| Nền tảng | Windows Desktop (Windows 10 22H2 / Windows 11 – đề xuất) |
| Phạm vi | Các phần kỹ thuật nguồn 9–15, cùng yêu cầu đóng gói/môi trường liên quan ở mục 10, 14–17 |

> **Audit note — version:** Metadata trong nguồn ghi phiên bản 0.2, dù tên file DOCX ghi `v1.1`; xem audit note tại [PRD.md](PRD.md#audit-note--version). Các số mục “nguồn” bên dưới giữ nguyên số của tài liệu trích xuất để truy vết. Đây là TechSpec được tách từ nội dung kỹ thuật của cùng tài liệu, không phải một phiên bản sản phẩm mới.

## 1. Đánh giá khả thi nguồn dữ liệu số dư

Phần này tương ứng mục 9 nguồn. Đây là rủi ro lớn nhất của dự án và cần được giải quyết trước khi phát triển.

Số dư Microsoft (Microsoft account balance / Xbox gift card balance) hiện không có API công khai chính thức dành cho ứng dụng bên thứ ba tại thời điểm viết tài liệu. Các API Xbox Live công khai chủ yếu phục vụ hồ sơ, bạn bè, thành tích, trạng thái trực tuyến… chứ không phải số dư ví. Vì vậy cần một giai đoạn Proof of Concept (PoC) để xác minh trước khi cam kết.

### 1.1. Các phương án nguồn dữ liệu (nguồn 9.1)

| Phương án | Mô tả | Ưu điểm | Rủi ro / Hạn chế |
|---|---|---|---|
| A: API chính thức | Dùng Microsoft Identity Platform (OAuth 2.0 / MSAL) cùng API được Microsoft công bố và cho phép. | Ổn định, hợp lệ, an toàn nhất. | Có thể không tồn tại endpoint trả số dư. Cần kiểm chứng trong PoC. |
| B: WebView2 + phiên đăng nhập do người dùng thực hiện | Nhúng trình duyệt WebView2; người dùng tự đăng nhập (kể cả MFA) vào trang thanh toán/ví của Microsoft; ứng dụng đọc thông tin hiển thị trên trang mà người dùng đã được phép xem. | Không cần lưu mật khẩu; phiên do Microsoft quản lý; hỗ trợ MFA. | Phụ thuộc giao diện trang web (dễ vỡ khi Microsoft đổi layout). Cần kiểm tra Điều khoản dịch vụ. Tốc độ chậm với số lượng lớn. |
| C: Nhập thủ công / import CSV | Người dùng tự nhập hoặc nhập file số dư; ứng dụng chỉ lưu và hiển thị. | Luôn khả thi, không rủi ro tuân thủ. | Không “tự động”; không đáp ứng mục tiêu tự lấy số dư. |

### 1.2. Đề xuất (nguồn 9.2)

- **Giai đoạn 0 – PoC (1–2 tuần):** thử phương án A, nếu không có thì thử B trên 3–5 tài khoản thật (nhiều khu vực/loại tài khoản), đo tỷ lệ thành công và độ ổn định.
- **Cổng quyết định (Go/No-Go):** nếu tỷ lệ lấy số dư thành công ≥ 90% trên tập thử nghiệm và phương thức tuân thủ điều khoản Microsoft → tiếp tục. Nếu không → chuyển MVP sang phương án C và giữ giao diện sẵn sàng để cắm nguồn dữ liệu sau.
- **Thiết kế dạng cắm rút:** tách “nguồn số dư” thành interface (`IBalanceProvider`) để thay đổi phương án mà không sửa giao diện hoặc cơ sở dữ liệu.
- **Lưu ý tuân thủ:** Ứng dụng chỉ được dùng với tài khoản mà người dùng sở hữu hoặc được ủy quyền hợp pháp. Không triển khai cơ chế tự động hóa đăng nhập hàng loạt, né CAPTCHA/MFA hoặc vượt giới hạn truy cập của Microsoft (khớp với mục Out of Scope trong PRD.md). Mọi lần đăng nhập/xác thực do người dùng tự thực hiện.

## 2. Đề xuất kiến trúc và công nghệ

### 2.1. Công nghệ (nguồn 10.1)

| Thành phần | Đề xuất | Lý do |
|---|---|---|
| Ngôn ngữ / Framework | C# (.NET 8) + WPF (hoặc WinUI 3) | Gốc Windows, DataGrid ảo hóa tốt cho 1.000 dòng, đóng gói .exe dễ. |
| Xác thực / trình duyệt nhúng | Microsoft.Identity.Client (MSAL) và WebView2 | Chuẩn chính thức của Microsoft; người dùng tự đăng nhập, hỗ trợ MFA. |
| Lưu trữ | SQLite (chế độ WAL) qua EF Core hoặc Dapper | Nhẹ, một file, an toàn khi tắt đột ngột, truy vấn lọc nhanh. |
| Bảo vệ bí mật | Windows DPAPI (`ProtectedData`, phạm vi `CurrentUser`) | Mã hóa gắn với tài khoản Windows, không tự quản lý khóa. |
| Logging | Serilog (file, xoay vòng) + bộ lọc che dữ liệu nhạy cảm | Dễ cấu hình; đáp ứng FR-07. |
| Đóng gói | Publish self-contained single-file `.exe`; tùy chọn installer MSIX/Inno Setup | Chạy được trên máy không cài sẵn .NET. |

**Phương án thay thế:** Electron hoặc Tauri nếu đội phát triển ưu tiên web stack; tradeoff là dung lượng lớn hơn (Electron) hoặc hệ sinh thái nhỏ hơn (Tauri).

### 2.2. Phân lớp (nguồn 10.2)

- **UI (WPF/MVVM):** danh sách, bộ lọc, hộp thoại, thanh tiến trình.
- **Application:** `AccountService`, `SyncService` (điều phối hàng đợi đồng bộ), `AuthService`.
- **Infrastructure:** Repository (SQLite), `SecretStore` (DPAPI), `IBalanceProvider` (các phương án A/B/C), Logger.

### 2.3. Cơ chế đồng bộ nhiều tài khoản (nguồn 10.3)

- Hàng đợi tác vụ chạy nền (async/await), giao diện không bị chặn (NFR-01).
- Giới hạn đồng thời (ví dụ 3–5 tác vụ cùng lúc, cấu hình được) để tránh bị giới hạn truy cập; có độ trễ ngẫu nhiên nhỏ giữa các yêu cầu.
- Mỗi tài khoản xử lý độc lập: thành công/thất bại được ghi riêng, lỗi một tài khoản không dừng cả lô (NFR-03).
- Hỗ trợ Hủy (Cancel) lô đang chạy; kết quả đã có vẫn được lưu.
- Thử lại tự động tối đa 1–2 lần với lỗi tạm thời (mạng); lỗi xác thực không thử lại mà chuyển sang trạng thái “Cần đăng nhập lại”.
- Ghi đè số dư chỉ khi lần lấy mới hợp lệ; nếu thất bại giữ nguyên số dư cũ và đánh dấu dữ liệu cũ.

### 2.4. Ranh giới trách nhiệm triển khai

Đây là cách ánh xạ các lớp được đề xuất, không làm thay đổi nội dung yêu cầu nguồn:

- UI gửi lệnh tới Application; không tự truy cập SQLite hoặc nguồn số dư.
- `AccountService` thực hiện nghiệp vụ tài khoản và chống trùng.
- `AuthService` điều phối luồng đăng nhập/xác thực do người dùng thực hiện.
- `SyncService` điều phối hàng đợi, hủy, thử lại và kết quả từng tài khoản.
- Provider triển khai `IBalanceProvider`; repository quản lý persistence; `SecretStore` bảo vệ dữ liệu xác thực; logger lọc dữ liệu nhạy cảm.

## 3. Mô hình dữ liệu

Các trường dưới đây giữ đủ kiểu dữ liệu, ràng buộc và mô tả từ nguồn mục 11. Thời gian được ghi bằng UTC theo chỉ định nguồn.

### 3.1. Bảng Account (nguồn 11.1)

| Trường | Kiểu dữ liệu | Ràng buộc / Mô tả |
|---|---|---|
| Id | INTEGER | PK – Khóa nội bộ. |
| Identifier | TEXT | UNIQUE, chuẩn hóa chữ thường – Định danh tài khoản (email Microsoft). Dùng chống trùng (FR-01). |
| DisplayName / Gamertag | TEXT | Tên hiển thị, có thể để trống. |
| Note | TEXT | Ghi chú do người dùng nhập. |
| Tags / Group | TEXT | Nhãn nhóm (tùy chọn, hỗ trợ lọc). |
| AuthState | TEXT | `NotAuthenticated` / `Authenticated` / `NeedsReauth`. |
| EncryptedSecretBlob | BLOB | Token/refresh token mã hóa DPAPI (nếu phương án dùng token). Không lưu mật khẩu. |
| CreatedAt / UpdatedAt | DATETIME (UTC) | Thời điểm tạo và sửa. |

### 3.2. Bảng BalanceSnapshot (nguồn 11.2)

| Trường | Kiểu dữ liệu | Ràng buộc / Mô tả |
|---|---|---|
| Id | INTEGER | PK – Khóa. |
| AccountId | INTEGER | FK – Tham chiếu Account (xóa theo cascade). |
| Amount | DECIMAL | Số dư; NULL nếu chưa có (không suy diễn). |
| Currency | TEXT | Mã tiền tệ (ví dụ VND, USD) nếu nguồn cung cấp. |
| FetchedAt | DATETIME (UTC) | Thời điểm lấy thành công. |
| Source | TEXT | Phương án nguồn dữ liệu (A/B/C). |

### 3.3. Bảng SyncLog (nguồn 11.3)

| Trường | Kiểu dữ liệu | Ràng buộc / Mô tả |
|---|---|---|
| Id | INTEGER | PK – Khóa. |
| AccountId | INTEGER | FK – Tài khoản liên quan. |
| StartedAt / FinishedAt | DATETIME (UTC) | Thời gian chạy. |
| Result | TEXT | `Success` / `Failed` / `Cancelled`. |
| ErrorCode / Message | TEXT | Mã lỗi và thông báo đã lọc dữ liệu nhạy cảm. |

**Lưu ý:** Giữ tối đa 1 bản ghi BalanceSnapshot “gần nhất hợp lệ” cho mỗi tài khoản trong MVP (lịch sử biến động thuộc Out of Scope); có thể mở rộng sau mà không đổi cấu trúc.

## 4. Logic trạng thái hiển thị

Bảng trạng thái và hiển thị dưới đây giữ nội dung nguồn mục 12.1; điều kiện xác định được ghi rõ theo mô tả trạng thái. `Syncing` là trạng thái runtime của tác vụ đang chạy.

| Trạng thái | Điều kiện xác định | Hiển thị đề xuất |
|---|---|---|
| Chưa có dữ liệu (NoData) | Chưa từng lấy số dư thành công. | Dấu “—”, nhãn xám. |
| Đang đồng bộ (Syncing) | Tác vụ đồng bộ đang chạy. | Biểu tượng xoay, thanh tiến trình. |
| Mới (Fresh) | Lần thành công gần nhất trong ngưỡng “mới”. | Số dư + nhãn xanh. |
| Cũ (Stale) | Lần thành công gần nhất vượt ngưỡng “mới”, hoặc lần đồng bộ mới nhất thất bại nhưng còn số dư cũ. | Số dư mờ + nhãn vàng + thời điểm cập nhật. |
| Cần đăng nhập lại (NeedsReauth) | Phiên xác thực hết hạn / bị từ chối. | Nhãn cam + nút “Xác thực lại”. |
| Lỗi (Error) | Lỗi mạng, nguồn không khả dụng, hoặc phân tích dữ liệu thất bại. | Nhãn đỏ + lý do (tooltip/chi tiết). |

### 4.1. Quy tắc nghiệp vụ liên quan (nguồn 12.2)

- Ngưỡng “Mới”: mặc định 24 giờ, cho phép chỉnh trong Cài đặt (cần xác nhận).
- Chống trùng: so sánh Identifier sau khi cắt khoảng trắng và đổi chữ thường; trùng thì chặn và báo tài khoản đã tồn tại.
- Số dư không hợp lệ: nếu dữ liệu trả về không phân tích được → coi là lỗi, không ghi đè số dư cũ.
- Xóa tài khoản: cần xác nhận hai bước khi xóa nhiều tài khoản cùng lúc.
- Tổng số dư: chỉ cộng các tài khoản cùng đơn vị tiền tệ; khác tiền tệ hiển thị tổng theo từng loại, không tự quy đổi.

### 4.2. Diễn giải chuyển trạng thái

Các điều kiện dưới đây chỉ diễn đạt lại định nghĩa ở mục 12.1 để thuận tiện triển khai:

- Khi một tác vụ bắt đầu, tài khoản chuyển sang `Syncing`; khi hủy, thất bại hoặc hoàn tất, trạng thái runtime kết thúc và được xác định lại từ kết quả, xác thực và snapshot.
- Khi xác thực hết hạn/bị từ chối, đặt `NeedsReauth`; sau khi xác thực thành công, có thể đồng bộ lại. Việc xác thực thành công không tự tạo snapshot số dư mới.
- Đồng bộ thành công với số dư hợp lệ cập nhật snapshot và thời điểm lấy; trạng thái là `Fresh` nếu trong ngưỡng 24 giờ (hoặc ngưỡng được cấu hình).
- Đồng bộ thất bại nhưng đã có snapshot: giữ snapshot, hiển thị `Stale` và thông tin lỗi phù hợp. Nếu chưa có snapshot, hiển thị `Error`.
- Dữ liệu không phân tích được được coi là lỗi; không ghi đè snapshot hợp lệ hiện có.

## 5. Bảo mật & Dữ liệu cục bộ

### 5.1. Nguyên tắc (nguồn 14.1)

- Ưu tiên không lưu mật khẩu; dùng đăng nhập do Microsoft xử lý (MSAL/WebView2) và chỉ giữ token cần thiết.
- Token/bí mật mã hóa bằng DPAPI phạm vi CurrentUser; không ghi vào log, không hiển thị trên giao diện.
- Cơ sở dữ liệu SQLite đặt trong thư mục `%LOCALAPPDATA%`; cân nhắc mã hóa toàn bộ (SQLCipher) nếu khách hàng yêu cầu mức bảo vệ cao hơn.
- Không có kết nối tới máy chủ của nhà phát triển; không gửi telemetry mặc định.

### 5.2. Log an toàn (nguồn 14.2)

- Chỉ ghi: thời gian, mã tài khoản nội bộ, kết quả, mã lỗi.
- Che một phần định danh (ví dụ `ab***@outlook.com`) trong log.
- Có test tự động quét log để phát hiện chuỗi giống token/mật khẩu.

### 5.3. Sao lưu / khôi phục (nguồn 14.3)

- Cho phép xuất bản sao lưu danh sách tài khoản (không kèm token) và nhập lại. Token không chuyển giữa các máy do gắn với DPAPI – người dùng cần xác thực lại trên máy mới.

### 5.4. Chính sách xóa (đề xuất cho FR-06, nguồn 14.4)

- Khi xóa tài khoản: xóa toàn bộ bản ghi Account, BalanceSnapshot, SyncLog liên quan và thông tin xác thực cục bộ (EncryptedSecretBlob, cache token). Không giữ lại dữ liệu mồ côi.

## 6. Kế hoạch kiểm thử kỹ thuật

Bảng dưới đây giữ đầy đủ các trường hợp TC-01–TC-12 và ánh xạ AC từ mục 8 PRD (mục 8 nguồn).

| ID | Kịch bản | Kết quả mong đợi | AC mapping |
|---|---|---|---|
| TC-01 | Thêm tài khoản hợp lệ | Tài khoản xuất hiện trong danh sách, trạng thái “Chưa có dữ liệu”. | AC 1 |
| TC-02 | Thêm tài khoản trùng (khác hoa/thường) | Bị chặn, hiển thị cảnh báo. | AC 2 |
| TC-03 | Nạp 1.000 tài khoản, cuộn, tìm kiếm, lọc | Không treo; tìm/lọc ≤ 300 ms. | AC 3 |
| TC-04 | Đồng bộ 1 tài khoản thành công | Số dư, tiền tệ, thời điểm cập nhật được lưu và hiển thị. | AC 4, 5 |
| TC-05 | Đồng bộ hàng loạt, trong đó có tài khoản lỗi | Tài khoản lỗi báo đúng lý do; tài khoản khác không bị ảnh hưởng. | AC 5, 6 |
| TC-06 | Đồng bộ thất bại với tài khoản đã có số dư | Số dư cũ được giữ, đánh dấu “Cũ”. | AC 5, 6 |
| TC-07 | Ngắt mạng giữa lúc đồng bộ | Không mất dữ liệu; thông báo mất kết nối. | AC 6 |
| TC-08 | Đóng và mở lại ứng dụng | Danh sách, số dư và thời điểm cập nhật còn nguyên. | AC 7 |
| TC-09 | Phiên hết hạn | Trạng thái “Cần đăng nhập lại”; xác thực lại xong đồng bộ được. | AC 4, 5 |
| TC-10 | Kiểm tra log sau nhiều lần đồng bộ/lỗi | Không chứa mật khẩu/token. | AC 8 |
| TC-11 | Xóa tài khoản | Dữ liệu liên quan và token cục bộ bị xóa theo chính sách. | AC 1 |
| TC-12 | Chạy file .exe trên máy Windows sạch | Chạy được, không cần cài thêm ngoài danh sách đã thống nhất. | AC 10 |

**Ghi chú nguồn:** Cột AC tham chiếu số thứ tự trong mục 8. Dữ liệu thử nghiệm ban đầu có thể dùng nguồn giả lập (mock provider) cho các test giao diện; riêng nghiệm thu số dư phải dùng nguồn thật theo điều kiện nghiệm thu quan trọng.

## 7. Đóng gói & Môi trường triển khai

- Nền tảng đề xuất: Windows Desktop, Windows 10 22H2 / Windows 11; chỉ tiêu tương thích NFR-05 yêu cầu Windows 10 22H2 trở lên, 64-bit.
- Đóng gói đề xuất: publish self-contained single-file `.exe`, chạy được trên máy không cài sẵn .NET.
- Có thể cung cấp installer MSIX hoặc Inno Setup nếu phương thức bàn giao đã thống nhất.
- Nếu dùng WebView2, cần tính đến thành phần WebView2 Runtime trong môi trường đích và thống nhất cách cung cấp/cài đặt thành phần phụ thuộc.
- NFR-05 cho phép bản self-contained hoặc installer cài runtime; TC-12 xác minh ứng dụng trên máy Windows sạch theo danh sách thành phần đã thống nhất.
- File `.exe`/installer phải được bàn giao theo môi trường Windows đã chốt; yêu cầu một máy hay nhiều máy và cách sao lưu cần được xác nhận theo PRD.

## 8. Technical Risks & Open Technical Questions

### 8.1. Rủi ro kỹ thuật (nguồn 17)

| Rủi ro | Mức độ | Biện pháp giảm thiểu |
|---|---|---|
| Không có nguồn hợp lệ để lấy số dư | Cao | PoC sớm; Go/No-Go; phương án C dự phòng; giao diện độc lập nguồn dữ liệu. |
| Microsoft đổi giao diện/API làm hỏng cách lấy dữ liệu | Cao | Cô lập trong IBalanceProvider; có test cảnh báo sớm; cập nhật nhanh. |
| Bị giới hạn tốc độ / yêu cầu xác minh bổ sung | Trung bình | Giới hạn đồng thời, độ trễ giữa yêu cầu, không tự động hóa vượt kiểm tra; báo trạng thái rõ. |
| Vi phạm điều khoản dịch vụ của Microsoft | Cao | Rà soát điều khoản; chỉ dùng tài khoản hợp pháp; người dùng tự xác thực; không né bảo vệ. |
| Rò rỉ token/dữ liệu cục bộ | Cao | DPAPI, log lọc dữ liệu nhạy cảm, không telemetry, cân nhắc mã hóa DB. |
| Hiệu năng giảm với 1.000 tài khoản | Thấp | Ảo hóa danh sách, truy vấn có chỉ mục, xử lý nền. |
| Phạm vi mở rộng ngoài MVP | Trung bình | Bám mục Out of Scope; ghi nhận yêu cầu mới vào backlog giai đoạn sau. |

### 8.2. Câu hỏi kỹ thuật cần chốt

Các câu hỏi sau được trích nguyên nội dung mục 18 nguồn và ảnh hưởng trực tiếp đến thiết kế kỹ thuật:

1. Định danh tài khoản: dùng email Microsoft làm khóa duy nhất có phù hợp không, hay cần thêm gamertag?
2. Loại số dư: cần lấy số dư nào (Microsoft account balance, thẻ quà tặng, Xbox Game Pass, điểm thưởng…)?
3. Khu vực / tiền tệ: các tài khoản thuộc những khu vực nào? Có cần hiển thị tổng theo từng tiền tệ không?
4. Phương thức xác thực: người dùng chấp nhận tự đăng nhập (kể cả MFA) cho từng tài khoản, hay muốn quy trình khác?
5. Số lượng thực tế: thường đồng bộ bao nhiêu tài khoản mỗi lần và tần suất? (ảnh hưởng thiết kế giới hạn tốc độ).
6. Môi trường Windows: phiên bản tối thiểu, một hay nhiều máy, có cần installer hay chỉ file .exe chạy trực tiếp?
7. Sao lưu dữ liệu: có cần sao lưu/khôi phục, xuất CSV/Excel không?
8. Ngưỡng dữ liệu “cũ”: 24 giờ có phù hợp không?
9. Ngôn ngữ giao diện: chỉ tiếng Việt hay thêm tiếng Anh?
10. Chính sách xóa: đồng ý xóa toàn bộ dữ liệu và thông tin xác thực khi xóa tài khoản (mục 14.4 nguồn)?

Câu hỏi mở tổng thể được theo dõi trong [PRD.md, mục 13](PRD.md#13-câu-hỏi-mở-cần-xác-nhận).
