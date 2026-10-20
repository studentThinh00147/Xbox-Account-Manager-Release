# Technical Specification — Xbox Account Manager

| Thuộc tính | Giá trị |
|---|---|
| Trạng thái | Đề xuất triển khai theo quyết định kỹ thuật mới; cần hoàn tất cổng xác minh nguồn số dư trước khi bật tích hợp thật |
| Nền tảng | Windows 10 22H2 trở lên, 64-bit |
| Ngôn ngữ tài liệu | Tiếng Việt |
| Tài liệu yêu cầu | [PRD.md](PRD.md) |
| Tài liệu kiến trúc | [Architecture.md](Architecture.md) — tài liệu riêng do Dev Lead/Claude duy trì |
| Tài liệu schema | [DatabaseSchema.md](DatabaseSchema.md) — tài liệu riêng do Dev Lead/Claude duy trì |

> **Phạm vi tài liệu:** TechSpec quy định stack, nguyên tắc kỹ thuật, concurrency, tích hợp nguồn, bảo mật, trạng thái, xử lý lỗi, logging, đóng gói và kiểm thử. Chi tiết kiến trúc thành phần và schema cơ sở dữ liệu thuộc hai tài liệu liên kết ở trên, không được lặp lại tại đây.

## 1. Technical Principles & Coding Conventions

### 1.1. Định hướng công nghệ đã chốt

| Lĩnh vực | Quyết định |
|---|---|
| Python / package / environment | Python 3.11+ (khuyến nghị 3.12 nếu toàn bộ dependency tương thích), quản lý bằng `uv`, khai báo dependency trong `pyproject.toml`, commit lockfile `uv.lock`. |
| Chuẩn metadata | PEP 621 cho metadata dự án; PEP 735 cho dependency groups. |
| Desktop UI | PySide6 (Qt for Python); bảng dùng `QTableView` + `QAbstractTableModel`, không tạo widget riêng cho từng ô. |
| Background work | `QThreadPool` / `QRunnable` và Qt signals; worker không thao tác trực tiếp lên widget. |
| Windows credential protection | DPAPI thông qua thư viện Windows/native phù hợp (ví dụ `win32crypt`, backend `keyring` dùng DPAPI, hoặc wrapper đã được rà soát). |
| Packaging | Đánh giá PyInstaller hoặc Nuitka để tạo self-contained single-file `.exe` cho Windows 10 22H2+ 64-bit. |

### 1.2. Kiểu dữ liệu và chất lượng mã

- Dùng type hints cho toàn bộ API nội bộ, hàm public, model dữ liệu và signal payload; bật kiểm tra static bằng `mypy` hoặc `pyright` ở strict mode theo phạm vi khả thi.
- Dùng `ruff` làm formatter và linter; cấu hình trong `pyproject.toml`, cố định rule set và phiên bản trong lockfile.
- Ưu tiên `dataclass`/kiểu bất biến cho DTO và kết quả provider; dùng `Enum` cho trạng thái và nhóm lỗi, tránh chuỗi tùy ý xuyên các lớp.
- Tách UI, nghiệp vụ, persistence và tích hợp mạng theo ranh giới trong [Architecture.md](Architecture.md). Không để widget gọi API, xử lý token hoặc truy cập DB trực tiếp.
- I/O mạng và DB phải có timeout/cancellation phù hợp; không dùng API đồng bộ dài hạn trên UI thread.
- Dùng UTC cho thời gian lưu trữ; chuyển sang giờ địa phương chỉ tại lớp hiển thị.
- Không đưa account identifier, token, response body hoặc dữ liệu cá nhân vào exception message mặc định.
- Dependency mới phải có mục đích rõ, phiên bản khóa, giấy phép phù hợp và được rà soát trước khi đưa vào package phát hành.

### 1.3. Exception hierarchy và kết quả nghiệp vụ

Exception chỉ dùng cho lỗi thực thi; kết quả dự kiến như `NeedsReauth` hoặc `RateLimited` nên biểu diễn bằng typed result/error code để UI và retry policy xử lý tường minh.

Phân cấp gợi ý:

```text
AppError
├── ValidationError
├── PersistenceError
│   ├── DatabaseUnavailableError
│   └── DatabaseCorruptedError
├── ProviderError
│   ├── ProviderUnavailableError
│   ├── AuthenticationError
│   │   ├── TokenExpiredError
│   │   └── StepUpRequiredError
│   ├── RateLimitedError
│   ├── AccountRestrictedError
│   ├── InvalidProviderPayloadError
│   └── UnsupportedBalanceError
└── OperationCancelledError
```

- Giữ nguyên exception gốc qua chaining (`raise ... from exc`) khi chuyển tầng; không nuốt exception hoặc chỉ log rồi tiếp tục như thành công.
- Thông điệp hiển thị cho người dùng phải an toàn, dễ hành động; diagnostic chi tiết được lọc trước khi log.
- Không retry validation, MFA/CAPTCHA challenge, token hết hạn, tài khoản bị khóa/hạn chế, lỗi payload hoặc DB corruption.
- Retry chỉ áp dụng cho lỗi tạm thời được phân loại rõ và theo giới hạn của dịch vụ; HTTP 429 phải tuân thủ `Retry-After` hoặc dừng, không tìm cách né giới hạn.

## 2. Qt/PySide Threading & Concurrency Model

### 2.1. Mô hình worker

- UI thread chỉ xử lý sự kiện, cập nhật model/view và thao tác ngắn. Mọi request mạng, import/export lớn, truy vấn có thể chặn và xử lý batch chạy ngoài UI thread.
- Dùng `QThreadPool` dùng chung và `QRunnable` cho tác vụ đồng bộ. Không tạo một thread không giới hạn cho mỗi tài khoản.
- Worker phát Qt signals có kiểu payload rõ ràng, tối thiểu gồm `started`, `progress`, `account_result`, `finished`, `failed` và trạng thái hủy.
- Signal được nhận ở UI thread qua queued connection để cập nhật `QAbstractTableModel`; worker tuyệt đối không gọi trực tiếp method của `QWidget`/`QAbstractItemModel`.
- Cập nhật bảng theo batch hoặc theo tài khoản với tần suất giới hạn, tránh repaint liên tục. `QTableView`/`QAbstractTableModel` giữ rendering ảo hóa phía Qt/C++ cho quy mô 1.000 dòng.
- Exception không được thoát khỏi `QRunnable` mà không chuyển thành kết quả lỗi; mỗi account có kết quả riêng và lỗi đơn lẻ không dừng batch.

### 2.2. Batch, giới hạn đồng thời và tiến trình

- Chỉ chạy một batch đồng bộ toàn cục tại một thời điểm; thao tác đồng bộ trùng lặp cần bị disable hoặc được hợp nhất theo chính sách UI.
- `QThreadPool.maxThreadCount` đặt mặc định cấu hình được, giá trị ban đầu đề xuất 3–5 worker; đây là giới hạn tài nguyên và tuân thủ, không phải cơ chế vượt giới hạn phía dịch vụ.
- Tổng tiến trình thể hiện số đã hoàn thành, thành công, thất bại, cần xác thực lại, bị giới hạn và chưa xử lý.
- Các lần đồng bộ dùng thao tác rõ ràng do người dùng kích hoạt; không thêm lịch chạy nền tự động ngoài phạm vi MVP của PRD.
- UI phải luôn phản hồi: không có tác vụ đồng bộ nào giữ event loop; mục tiêu NFR-01 là không freeze quá 200 ms. Đo bằng profiling trên build release với 1.000 account.

### 2.3. Hủy batch và race conditions

- Qt/PySide6 không cung cấp `QAtomicInt` Python binding ổn định cho mẫu cancellation đa worker trên mọi phiên bản. Dùng `threading.Event` hoặc cancellation flag được bảo vệ bằng lock làm token hủy dùng chung; có thể bọc abstraction `CancellationToken` nội bộ. Nếu dùng native `QAtomicInt`, phải xác minh binding/phiên bản và không dựa vào API không được PySide6 hỗ trợ.
- Nút Hủy đặt cờ hủy; worker kiểm tra trước khi bắt đầu account tiếp theo, trước request mới và giữa các bước có thể hủy. Request đang chạy được dừng bằng timeout/close nếu thư viện HTTP hỗ trợ; nếu không, UI báo trạng thái “đang dừng” cho tới khi request kết thúc.
- Hủy không rollback kết quả hợp lệ đã lưu. Tài khoản chưa chạy được ghi nhận là chưa xử lý/hủy theo trạng thái batch; không báo thành công giả.
- Khi đóng ứng dụng, yêu cầu hủy worker, chờ trong khoảng thời gian hữu hạn, rồi đóng an toàn; không chặn UI vô hạn.
- Kết quả worker cần có batch ID/account ID; UI bỏ qua kết quả đến muộn nếu batch đã bị thay thế hoặc account đã bị xóa.

## 3. Balance Provider, Authentication & API Strategy

### 3.1. Điều kiện sử dụng nguồn

PRD yêu cầu nguồn số dư phải khả thi, được phép và chứng minh bằng dữ liệu thật trước nghiệm thu. PRD cũng nêu các hướng API chính thức, WebView2 do người dùng đăng nhập, hoặc nhập tay/CSV dự phòng. Quyết định Dev Lead đề cập reverse Microsoft Login API và internal Microsoft/Xbox API; đây là giao diện không công khai và có thể thay đổi, không có cam kết tương thích hay quyền sử dụng.

- Tích hợp internal/reverse API chỉ được triển khai sau khi chủ sản phẩm/Dev Lead xác nhận bằng văn bản quyền sử dụng, điều khoản áp dụng, endpoint/scope được cho phép và đánh giá bảo mật/pháp lý phù hợp.
- TechSpec không đặc tả endpoint undocumented, cách giả lập client, quy trình trích xuất ticket/token, né anti-bot hoặc vượt CAPTCHA/MFA. Không xem việc endpoint đang hoạt động là bằng chứng nó được phép dùng.
- Nếu chưa có phê duyệt hoặc nguồn được phép không đáp ứng yêu cầu, dùng manual entry/CSV (PRD phương án C) và không tuyên bố đã hỗ trợ đồng bộ số dư tự động.
- Kiến trúc provider phải cô lập nguồn; chuyển sang provider được hỗ trợ không yêu cầu sửa UI. Chi tiết interface/class placement thuộc [Architecture.md](Architecture.md).

### 3.2. Token lifecycle và phiên xác thực

- Ưu tiên luồng đăng nhập chính thức/được Microsoft công bố và xác thực tương tác do người dùng thực hiện, bao gồm MFA khi được yêu cầu.
- Không nhận, lưu hoặc xử lý mật khẩu Microsoft trong ứng dụng. Không tự động điền mật khẩu, OTP, cookie hoặc CAPTCHA; không tự động đăng nhập hàng loạt.
- Chỉ lưu credential/session token tối thiểu nếu provider được phê duyệt thực sự cần; token phải được bảo vệ DPAPI trước khi ghi xuống đĩa.
- Token được gắn với account nội bộ, có scope/audience/purpose rõ và chỉ truyền đến host đã được allowlist. Không gửi bearer token tới host khác, redirect không tin cậy, log hoặc telemetry.
- Không giả định refresh token có thể dùng cho internal endpoint. Chỉ refresh theo flow được tài liệu hóa/cho phép; khi token hết hạn hoặc bị từ chối, chuyển `NeedsReauth` và yêu cầu người dùng xác thực lại.
- Sign-out/xóa account phải xóa session material được ứng dụng quản lý, cache liên quan và dữ liệu mã hóa tương ứng theo chính sách xóa của PRD.
- Token không được xuất trong backup. Vì DPAPI `CurrentUser` gắn với Windows user/profile, backup chuyển máy không khôi phục session; người dùng cần xác thực lại.

### 3.3. Request policy và headers

- Chỉ gửi request tới endpoint/provider đã được phê duyệt và allowlist; TLS certificate validation luôn bật.
- Request headers chỉ gồm các header tối thiểu được endpoint/documentation yêu cầu. Không giả mạo `User-Agent`, client fingerprint, device identity, origin hoặc header nội bộ để vượt kiểm tra truy cập.
- Không log request headers đầy đủ; đặc biệt cấm `Authorization`, `Cookie`, `Set-Cookie`, token/ticket, CSRF value, mã MFA và header có thể chứa định danh.
- Cookies/session do luồng xác thực hợp lệ quản lý phải được giới hạn theo host, lưu trong vùng bảo vệ phù hợp và xóa khi sign-out/xóa account. Không trích xuất cookie từ browser profile bên ngoài.
- Parse response theo schema dự kiến, kiểm tra amount/currency/region và tính hợp lệ trước khi cập nhật snapshot. Không ghi body thô vào log.
- Timeout kết nối/đọc phải hữu hạn và cấu hình được. Không tự động theo redirect sang host ngoài allowlist.

### 3.4. Rate limiting, 429 và jitter

- Không triển khai jitter hoặc xoay IP/proxy nhằm tránh Microsoft chặn IP/account, né quota, CAPTCHA, MFA hoặc cơ chế chống lạm dụng.
- Tuân thủ quota/terms của provider. Khi nhận HTTP 429 hoặc tín hiệu throttling, dừng request account/batch liên quan theo chính sách provider; tôn trọng `Retry-After` nếu có, áp dụng backoff có giới hạn và chỉ thử lại sau thời điểm được phép.
- Nếu không có hướng dẫn retry rõ, không lặp request liên tục; thông báo người dùng và yêu cầu chờ/thử lại sau. Có thể dùng concurrency thấp cố định để giảm tải và bảo vệ tính ổn định, không nhằm lách phát hiện.
- Với HTTP 401/403 hoặc challenge, không đổi header/IP để thử lại; phân loại theo response đã được phép diễn giải, dừng thao tác và chuyển trạng thái xác thực/lỗi phù hợp.
- Mọi cài đặt concurrency/delay phải có giới hạn cứng, giá trị mặc định thận trọng và không tạo hành vi né kiểm soát truy cập.

## 4. Security & Credential Protection

### 4.1. DPAPI và lưu trữ bí mật

- Windows DPAPI là yêu cầu cho token/credential lưu cục bộ; dùng scope `CurrentUser` để ràng buộc với Windows user hiện hành. Có thể dùng `win32crypt`, `keyring` với DPAPI backend hoặc native wrapper đã được đánh giá.
- Chọn một adapter `SecretStore` để phần nghiệp vụ không phụ thuộc thư viện mã hóa cụ thể. Adapter phải xác thực lỗi decrypt, phiên bản payload và trường hợp profile Windows không khả dụng.
- Không coi base64, obfuscation, biến môi trường hay file cấu hình là mã hóa.
- **Zero plaintext password:** ứng dụng không lưu mật khẩu trong DB, file, keyring, crash dump có chủ đích, log hoặc telemetry; luồng login được thực hiện trên thành phần xác thực phù hợp.
- Token plaintext chỉ tồn tại trong bộ nhớ ngắn nhất cần thiết; tránh copy không cần thiết, repr/debug output, exception formatting và dump biến. Python không đảm bảo zeroization tuyệt đối do immutable strings/garbage collector; giảm thời gian sống và không tuyên bố xóa bộ nhớ an toàn tuyệt đối.
- DPAPI không mã hóa toàn bộ SQLite. Nếu cần bảo vệ DB khi file bị sao chép, phải có quyết định riêng về SQLCipher hoặc giải pháp tương đương; không đưa token vào DB nếu chưa có lớp bảo vệ.

### 4.2. LocalAppData isolation

- DB, cấu hình cục bộ và log đặt dưới `%LOCALAPPDATA%\<Vendor>\XboxAccountManager\`; không ghi dữ liệu người dùng vào thư mục cài đặt hoặc thư mục hiện hành.
- Tạo thư mục với ACL mặc định của user profile; không mở rộng quyền cho `Everyone`/`Users`.
- Backup mặc định không có token/session. Export/import phải cảnh báo về dữ liệu định danh; không âm thầm gửi dữ liệu ra ngoài máy.
- Khi xóa account, xóa credential đã mã hóa, cache, snapshot và log liên quan theo chính sách PRD/schema; xử lý lỗi xóa và báo người dùng nếu không hoàn tất.
- Không có telemetry mặc định hoặc kết nối tới máy chủ nhà phát triển theo NFR-02/PRD.

## 5. Edge Cases & Error Handling

Tầng provider phải ánh xạ lỗi kỹ thuật sang error code ổn định; UI không phụ thuộc nội dung văn bản từ server.

| Tình huống | Phân loại | Hành vi/retry | Trạng thái và thông báo |
|---|---|---|---|
| DNS, mất mạng, connect/read timeout | `NetworkTransient` | Có thể retry hữu hạn với backoff; trong batch chỉ ảnh hưởng account đó. Không retry vô hạn. | Nếu có snapshot: giữ số dư, đánh dấu `Stale`; nếu chưa có snapshot: `Error`. Thông báo kiểm tra mạng và thử lại. |
| CAPTCHA / MFA / step-up challenge | `StepUpRequired` | Không tự giải, không retry tự động, không né challenge. Dừng provider call; yêu cầu người dùng hoàn tất xác thực được hỗ trợ. | `NeedsReauth` khi session không còn dùng được; nêu cần người dùng xác thực. |
| Token hết hạn / bị từ chối | `TokenExpired` / `AuthenticationError` | Không retry cùng token; làm mới chỉ theo flow được phép, nếu không thì dừng. | `NeedsReauth`; giữ snapshot cũ. |
| HTTP 429 / throttling | `RateLimited` | Tôn trọng `Retry-After`; tạm dừng đúng phạm vi. Không đổi IP/proxy/header để né. Nếu không có chỉ dẫn, không retry tự động. | Lưu kết quả lần thử; snapshot cũ thành `Stale`, chưa có snapshot là `Error`; thông báo thử lại sau. |
| Account banned/suspended/restricted | `AccountRestricted` | Dừng đồng bộ account; không thử lại tự động và không tìm cách vượt hạn chế. | `Error` với thông báo trung tính, không khẳng định nguyên nhân ngoài thông tin đáng tin cậy; giữ snapshot cũ và đánh dấu stale. |
| Provider endpoint không khả dụng/không hỗ trợ balance | `ProviderUnavailable` / `UnsupportedBalance` | Không giả lập số dư; retry chỉ nếu lỗi được phân loại tạm thời. | `Error`; dữ liệu cũ giữ nguyên. |
| Response thiếu trường/amount không parse được/currency không hợp lệ | `InvalidProviderPayload` | Không retry mù; có thể log correlation/error code đã lọc, không log body thô. | Không ghi đè snapshot; `Stale` nếu có dữ liệu cũ, nếu không `Error`. |
| SQLite lỗi mở/ghi hoặc transaction thất bại | `PersistenceError` | Dừng ghi account đó; không báo sync thành công nếu chưa commit. Không tự xóa DB. | Lỗi ứng dụng/persistence; giữ nguyên dữ liệu nếu transaction rollback được; báo đường dẫn/log hỗ trợ. |
| Local DB corruption | `DatabaseCorruptedError` | Dừng ghi và không tự khởi tạo DB rỗng đè dữ liệu. Khuyến nghị sao lưu bản lỗi rồi phục hồi backup/repair theo quy trình được duyệt. | Thông báo dữ liệu cục bộ cần phục hồi; không tiếp tục đồng bộ ghi dữ liệu. |
| Người dùng hủy batch | `Cancelled` | Không bắt đầu account mới; request đang chạy dừng theo giới hạn thư viện. | Kết quả đã commit giữ nguyên; phần chưa xử lý được báo là cancelled/pending. |
| Xóa account khi worker đang chạy | `AccountRemoved` / cancellation | Hủy worker account đó; kiểm tra account còn tồn tại trước commit. | Không tái tạo account hoặc lưu snapshot mồ côi. |

## 6. Business State Mapping

Mapping tuân thủ PRD mục 9.1/9.2; freshness threshold mặc định 24 giờ và cần xác nhận theo PRD. Trạng thái UI nên được tính từ job runtime, auth state, snapshot gần nhất và kết quả sync gần nhất; không suy ra balance nếu provider không trả dữ liệu hợp lệ.

| Trạng thái | Điều kiện | UI / dữ liệu hiển thị |
|---|---|---|
| `NoData` | Chưa từng có lần lấy số dư thành công và không có task đang chạy hoặc lỗi/challenge hiện hành cần ưu tiên hiển thị. | Dấu “—”, nhãn xám; không tạo số dư mặc định. |
| `Syncing` | Có task sync hiện hành cho account. | Biểu tượng xoay/tiến trình; vẫn giữ snapshot cũ nếu có và không trình bày nó như mới. |
| `Fresh` | Có snapshot hợp lệ và tuổi snapshot không vượt freshness threshold; lần sync mới nhất không làm snapshot mất hiệu lực. | Số dư và currency, nhãn xanh, fetched-at. |
| `Stale` | Có snapshot hợp lệ nhưng quá threshold, hoặc lần sync mới nhất thất bại/cancel sau khi đã có snapshot cũ. | Số dư cũ hiển thị mờ, nhãn vàng, thời điểm cập nhật cuối và lỗi nếu có. |
| `NeedsReauth` | Phiên hết hạn/bị từ chối hoặc provider báo cần xác thực lại. | Nhãn cam và nút “Xác thực lại”; snapshot cũ có thể hiện kèm nhãn stale. |
| `Error` | Không có snapshot dùng được và lần thao tác gần nhất lỗi mạng/provider/parse, hoặc lỗi khác không phải re-auth. | Nhãn đỏ, lý do an toàn qua tooltip/chi tiết. |

### 6.1. Thứ tự ưu tiên hiển thị

1. Task đang chạy → `Syncing`.
2. Provider/auth xác định cần người dùng xác thực → `NeedsReauth`.
3. Có snapshot nhưng snapshot quá hạn hoặc lần sync mới nhất lỗi/hủy → `Stale` (lỗi được giữ kèm để xem chi tiết).
4. Không có snapshot và lần chạy gần nhất có lỗi → `Error`.
5. Không có snapshot và chưa có lỗi → `NoData`.
6. Snapshot hợp lệ còn trong ngưỡng và không có lỗi mới hơn → `Fresh`.

Trạng thái cần được cập nhật nguyên tử sau khi kết thúc từng account. Lỗi batch không được làm đổi trạng thái account khác. Không cộng số dư khác currency; tổng được nhóm theo từng currency đúng PRD.

## 7. Safe Logging

### 7.1. Quy tắc log

- Log rolling file cục bộ; chỉ ghi dữ liệu tối thiểu: timestamp UTC, batch ID, account internal ID, kết quả, error code, thời lượng và version ứng dụng.
- Mask định danh trước khi log, ví dụ `ab***@outlook.com`; ưu tiên internal ID thay cho email. Không log identifier đầy đủ nếu không có nhu cầu hỗ trợ được phê duyệt.
- Cấm tuyệt đối log password, OTP/MFA code, token/access/refresh token, Xbox auth ticket, cookie, `Authorization` header, CSRF value, request/response body chứa bí mật hoặc URL query có credential.
- Không dump object request/session theo repr; không bật HTTP debug logging trong release.
- Error message từ provider/server phải được sanitize, giới hạn độ dài, loại URL/query và chuỗi có dạng token/cookie trước khi ghi.
- Có rotation theo dung lượng/thời gian và retention cấu hình; file log nằm trong LocalAppData, không đính kèm tự động vào telemetry.
- Tên logger theo Python stack là Loguru (hoặc `logging` chuẩn với handler tương đương). Serilog là lựa chọn .NET ở tài liệu cũ, không dùng trong ứng dụng Python mới.

### 7.2. Audit log tests

- Unit test cho masking email, lọc header nhạy cảm, token/cookie patterns, exception sanitization và giới hạn body/error length.
- Integration test chạy mock response chứa marker token/cookie giả, sau đó quét toàn bộ log artifact để đảm bảo marker không xuất hiện.
- Test cả success, timeout, 401/403, 429, CAPTCHA/MFA, parse error, DB error và cancellation.
- Nếu test phát hiện secret, build/test pipeline phải fail; không chỉ ghi cảnh báo.

## 8. Testing Conventions

### 8.1. Nguyên tắc

- Test tự động tách unit, integration, UI/model và packaging smoke tests. Thời gian, filesystem, provider và secret store cần injectable để test xác định được.
- Network tests mặc định không gọi Microsoft thật. Dùng mock provider/HTTP transport với fixture đã làm sạch; không lưu credential hoặc response nhạy cảm thật trong repo.
- Không đưa tài khoản thật, token thật, cookie thật hoặc dữ liệu cá nhân vào test/CI. Test provider thật chỉ thực hiện thủ công trong PoC với tài khoản được phép, có sự đồng ý và không tự động hóa challenge.
- UI tests xác nhận model/view cập nhật trên GUI thread, hàng nghìn dòng không tạo widget-per-cell, thao tác tìm/lọc đáp ứng PRD ≤ 300 ms trên máy kiểm thử tham chiếu.
- Concurrency tests kiểm tra giới hạn worker, cancellation, kết quả đến muộn, xóa account giữa chừng và lỗi một account không làm dừng batch.
- Persistence tests xác nhận snapshot cũ được giữ khi provider lỗi và dữ liệu không bị mất khi transaction thất bại; test corruption trên bản DB disposable.

### 8.2. Provider mock cases

Mock các trường hợp tối thiểu:

- Balance success (nhiều currency), NoData, malformed/unsupported payload.
- Network timeout, DNS/connect error, service unavailable.
- Token expired/401, forbidden/403, MFA/CAPTCHA step-up.
- HTTP 429 với/không có `Retry-After`.
- Account restricted/banned response (không tái hiện credential/PII thật).
- Cancellation trước request, trong request và giữa các account.

Mock chứng minh UI/luồng nghiệp vụ, không chứng minh khả thi hoặc được phép lấy số dư thật. Nghiệm thu số dư vẫn theo điều kiện PRD: nguồn thật, được phép và đã qua PoC.

### 8.3. Ma trận kiểm thử nghiệm thu

Các ca TC-01–TC-12 và AC mapping được định nghĩa tại mục kiểm thử của PRD/nguồn gốc. TechSpec bổ sung kỹ thuật cho concurrency, token, 429, DB corruption và log; không thay đổi tiêu chí nghiệm thu PRD.

## 9. Packaging & Windows Deployment

### 9.1. Build strategy

- Tạo build release `win-x64` trên Windows CI/runner tương thích Windows 10 22H2+; khóa Python/dependencies từ `uv.lock`.
- Đánh giá PyInstaller và Nuitka bằng prototype: cold start, kích thước, antivirus false positives, native Qt plugins, DPAPI backend, SQLite driver, WebView2 dependency và khả năng cập nhật.
- PyInstaller: cấu hình hidden imports, Qt platform/image plugins, certificates, `--onefile` và `--windowed` phù hợp; kiểm tra dữ liệu runtime cần ghi ở LocalAppData thay vì thư mục giải nén tạm.
- Nuitka: cấu hình standalone/onefile, plugin PySide6, data files và compiler/toolchain Windows; kiểm tra tính tương thích và reproducibility.
- Chỉ chọn một công cụ sau prototype; không cam kết single-file cho tới khi đã chạy smoke test trên máy Windows sạch.
- Ký mã `.exe`/installer nếu quy trình phát hành có certificate; giữ checksum và build metadata.

### 9.2. Runtime dependencies

- PySide6 Qt libraries/plugins phải được đóng gói đầy đủ theo license và cấu hình deploy của Qt.
- Dùng TLS certificates từ môi trường Python/package phù hợp; không tắt certificate validation để xử lý lỗi máy người dùng.
- DPAPI backend cần kiểm chứng trên Windows 10/11 64-bit; không fallback âm thầm sang plaintext nếu backend không khả dụng.
- Nếu auth cần web view, WebView2 có thể là fallback/host tùy chọn: kiểm tra WebView2 Runtime presence, mở luồng login tương tác do người dùng thực hiện, không trích xuất browser profile/cookies. Nếu Runtime thiếu, hướng dẫn cài từ nguồn chính thức hoặc dùng phương thức đăng nhập thay thế đã được phê duyệt.
- Installer MSIX/Inno Setup là lựa chọn phân phối nếu portable `.exe` không đáp ứng cập nhật, shortcut hoặc runtime dependency. Quyết định theo môi trường bàn giao trong PRD.

### 9.3. Release checks

- Khởi chạy/đóng ứng dụng trên Windows sạch; xác nhận không cần Python cài sẵn.
- CRUD, import/export được (nếu MVP bật), hiển thị 1.000 account và UI vẫn phản hồi.
- DPAPI encrypt/decrypt bằng đúng Windows user; user khác không đọc được session blob.
- Không tạo DB/log trong install directory; không có outbound telemetry mặc định.
- Kiểm tra log sạch, lỗi dependency rõ ràng, version/build ID và khả năng phục hồi DB theo quy trình.

## 10. External Document References & Open Technical Decisions

### 10.1. Tài liệu ngoài phạm vi TechSpec

- [Architecture.md](Architecture.md): thành phần, dependency direction, service/provider boundaries và luồng dữ liệu.
- [DatabaseSchema.md](DatabaseSchema.md): bảng, cột, constraint, index, migration, transaction và retention.

Không thêm bản sao chi tiết của các nội dung trên tại đây; nếu quyết định kỹ thuật thay đổi, cập nhật tài liệu sở hữu trước rồi cập nhật các tham chiếu liên quan.

### 10.2. Quyết định cần xác nhận trước tích hợp thật

- Phê duyệt cho reverse/internal API: chủ sở hữu endpoint, điều khoản/permission, scope, data handling và quyền lưu session.
- Có tài liệu chính thức/ủy quyền cho endpoint balance nào; nếu không, xác nhận fallback manual/CSV.
- Cơ chế login được phép và cách đáp ứng MFA/step-up mà người dùng trực tiếp hoàn tất.
- Công cụ đóng gói cuối cùng: PyInstaller hay Nuitka; có cần MSIX/Inno Setup và code signing không.
- Phiên bản Python chốt (3.11 hay 3.12), `mypy` hay `pyright`, logger `Loguru` hay `logging` chuẩn.
- Ngưỡng mới 24 giờ, concurrency khởi điểm, retention log và quy trình recovery DB.

