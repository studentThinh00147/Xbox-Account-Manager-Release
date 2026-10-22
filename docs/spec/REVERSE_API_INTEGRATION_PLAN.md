# KẾ HOẠCH TRIỂN KHAI TÍCH HỢP REVERSE MICROSOFT SSO & BALANCE API
## (REVERSE MICROSOFT API INTEGRATION & ADAPTER IMPLEMENTATION PLAN)

**Dự án:** Xbox Account Manager (Windows Desktop Application)  
**Tác giả:** Software Architecture Team & Senior Python Engineer  
**Ngày lập:** 22/10/2026  
**Trạng thái:** Kế hoạch kiến trúc phê duyệt (Architectural Specification Approved)  
**Tài liệu tham chiếu:**  
- `docs/spec/MICROSOFT_API_VERIFICATION_REPORT.md` (Báo cáo kiểm chứng thực nghiệm REA v42)  
- `docs/spec/ACCOUNT_PASSWORD_REDESIGN_PLAN.md` (Kế hoạch quản lý mật khẩu & credential blob)  
- `docs/TechSpec.md` & `docs/Architecture.md` (Đặc tả kiến trúc Clean Architecture & Invariants)  
- `src/xbox_manager/core/protocols.py` (`BalanceSourceProtocol`, `AccountRepositoryProtocol`, `SecretStoreProtocol`)  
- `src/xbox_manager/core/exceptions.py` (Hệ thống ngoại lệ Core Domain)  

---

## 1. TỔNG QUAN & BỐI CẢNH KIẾN TRÚC (EXECUTIVE SUMMARY)

### 1.1. Bối Cảnh & Mục Tiêu Trọng Tâm
Trong báo cáo kiểm chứng thực nghiệm `MICROSOFT_API_VERIFICATION_REPORT.md`, luồng xác thực Reverse Microsoft SSO và truy vấn số dư / vùng thanh toán đã được kiểm chứng độc lập trên môi trường mạng thực tế (Live Probe trên tài khoản thực) với kết quả đạt chuẩn **REA v42 Production Grade (9.8/10)**:
1. **Bước 1 (Khởi tạo phiên):** `GET login.live.com/oauth20_authorize.srf` bóc tách thành công token `PPFT` và `urlPost` thông qua thuật toán đếm ngoặc cân bằng `BalancedBraceParser` trên khối `var ServerData`.
2. **Bước 2 (Xác thực mật khẩu):** `POST <urlPost>` tiếp nhận URL-encoded payload mật khẩu và cấp phát bộ Web Session Cookies hoàn chỉnh (`.ASPXAUTH`, `MSPAuth`, `MSPOK`, `WLSSC`, `ANON`).
3. **Bước 3 (Silent Delegation):** `GET oauth20_authorize.srf` với tham số `prompt=none` và `state={"scopeSet":"pidl"}` cấp phát thành công token thanh toán `PIFD.*` có thời hạn sống lên tới **86.400 giây (24 giờ)**.
4. **Bước 4 (Truy vấn số dư):** `GET paymentinstruments.mp.microsoft.com/v6.0/users/me/paymentInstrumentsEx` với tiền tố bắt buộc `Authorization: MSADELEGATE1.0=<PIFD_TOKEN>` bóc tách chính xác số dư ví `balance` và mã tiền tệ `currency`.
5. **Bước 5 (Fallback vùng thanh toán):** `GET paymentinstruments.mp.microsoft.com/v6.0/users/me/addresses` cùng token `PIFD.*` xác định mã quốc gia ISO (`country`) cho các tài khoản mới chưa có số dư ví (`balance_amount = None`).

### 1.2. Mục Tiêu Ưu Tiên Số 1 (Direct Client First)
Theo chỉ đạo thiết kế, **ƯU TIÊN SỐ 1** của kế hoạch này là:
- Đưa toàn bộ API đã reverse vào hệ thống thành một adapter hoàn chỉnh, chuẩn mực theo Clean Architecture.
- Đảm bảo **Direct Client (đơn lẻ)** hoạt động trơn tru, ổn định, xử lý mượt mà cả 3 kịch bản đăng nhập (Happy Path 302, fmHF continuation, và thông báo lỗi 200).
- Tích hợp cơ chế **Random Jitter** (độ trễ ngẫu nhiên mô phỏng tương tác người dùng) để ngăn chặn việc bị hệ thống phát hiện bot / WAF gắn cờ.
- Chứng minh độ chính xác và tính toàn vẹn 100% thông qua bộ **Unit Tests**, **Mock Integration Tests**, và một công cụ **Smoke Runner CLI độc lập** trước khi đưa vào luồng đồng bộ hàng loạt.
- **Ranh giới phân kỳ (Scope Boundary):** Tạm hoãn các cấu phần phức tạp về phân cụm Proxy Sharding (750 cụm 1:40) hay điều phối song song hàng loạt cho các giai đoạn sau. Trọng tâm tuyệt đối hiện tại là **Single Account Direct Client hoạt động hoàn hảo 100%**.

### 1.3. Các Quy Tắc Dự Án Bất Biến (Invariants & Constraints)
1. **Quy tắc Clean Architecture:** Adapter đặt tại `src/xbox_manager/infrastructure/microsoft/`, triển khai `BalanceSourceProtocol` (tại `src/xbox_manager/core/protocols.py`). Chi tiết tầng giao thức HTTP, cookies, JSON payload tuyệt đối không rò rỉ ra ngoài Core/Domain.
2. **ZERO COMMENT RULE (🚨 Cực kỳ quan trọng):** Tuyệt đối **KHÔNG** viết comment (`#`) vào bất kỳ file mã nguồn Python nào (`.py`), bao gồm cả inline comment, docstring giả comment, hay TODO comment. Mã nguồn phải tự giải thích qua strict typing, naming convention rõ ràng, và cấu trúc hàm tường minh. Tài liệu markdown (`docs/`, `*.md`) được phép ghi chú chi tiết.
3. **Tiêu chuẩn chất lượng Code (Quality Gates):** Pass 100% kiểm tra `ruff format --check`, `ruff check`, `mypy --strict`, và `pytest` với độ phủ coverage `>= 80%`.
4. **Toàn vẹn số dư SQLite (Balance Invariant):** Nếu tài khoản chưa có số dư ví, `balance_amount` bắt buộc phải giữ nguyên `None` (`NULL` trong CSDL), tuyệt đối không tự suy diễn thành `0.00`.
5. **Bảo mật tuyệt đối (Zero Plaintext Secrets):** Mật khẩu và Session Cookies luôn được mã hóa thông qua `SecretStoreProtocol` (Windows DPAPI) trước khi lưu vào SQLite (`encrypted_password_blob`, `encrypted_secret_blob`). Mọi thông điệp log và exception phải đi qua `Sanitizer` để che email và xóa sạch Bearer / MSADELEGATE tokens.

---

## 2. PHÂN TÍCH KIẾN TRÚC KỸ THUẬT & LUỒNG 5 BƯỚC REVERSE API

```
                        [ Account Entity ]
                         │              │
        [encrypted_password_blob]     [encrypted_secret_blob]
                         │              │
                         ▼              ▼
           ┌──────────────────────────────────────────────┐
           │      MicrosoftBalanceAdapter (Port Impl)     │
           │  (Implements BalanceSourceProtocol in Core)  │
           └──────────────────────┬───────────────────────┘
                                  │
    ┌─────────────────────────────┼─────────────────────────────┐
    │ TẦNG 1: Fast-Path (< 24h)   │ TẦNG 2: Silent Renewal      │ TẦNG 3: Slow-Path Relogin
    │ Dùng PIFD Token có sẵn      │ Dùng Session Cookies        │ Giải mã Password qua DPAPI
    │                             │ Gọi BƯỚC 3 với prompt=none  │ Gọi BƯỚC 1 + BƯỚC 2
    └──────────────┬──────────────┴──────────────┬──────────────┴──────────────┬──────────────┘
                   │                             │                             │
                   ▼                             ▼                             ▼
       ┌───────────────────────┐     ┌───────────────────────┐     ┌───────────────────────┐
       │ BƯỚC 4 & BƯỚC 5       │     │ BƯỚC 3: Delegation    │     │ BƯỚC 1 & BƯỚC 2       │
       │ paymentInstrumentsEx  │     │ oauth20_authorize.srf │     │ PPFT Parser & WebAuth │
       │ users/me/addresses    │     │ Access Token PIFD     │     │ Full Session Cookies  │
       └───────────────────────┘     └───────────────────────┘     └───────────────────────┘
                   │                             │                             │
                   └─────────────────────────────┴─────────────────────────────┘
                                                 │
                                                 ▼
                             [ Anti-Bot Jitter Controller ]
                             (Randomized Human Delays: 0.4s - 2.8s)
                                                 │
                                                 ▼
                             [ HttpTransportProtocol ]
                             (CurlCffiTransport / HttpxTransport)
```

### 2.1. Chi Tiết Từng Bước Tương Tác API

#### Bước 1: Khởi Tạo Phiên & Thu Thập `PPFT` + `urlPost`
- **Mục đích:** Khởi tạo ngữ cảnh phiên OAuth và trích xuất Anti-CSRF Token (`PPFT`) cùng endpoint tiếp nhận đăng nhập (`urlPost`).
- **Endpoint:**
  `GET https://login.live.com/oauth20_authorize.srf?client_id=000000004C12AE6F&response_type=token&scope=service::user.auth.xboxlive.com::MBI_SSL&redirect_uri=https://login.live.com/oauth20_desktop.srf`
- **Cơ chế bóc tách (Balanced Brace Parser):**
  - Microsoft SPA render nội dung form rỗng trong static HTML, dữ liệu nằm trong biến JavaScript `var ServerData = {...};`.
  - Bộ bóc tách `BalancedBraceParser` duyệt qua mảng ký tự $O(N)$, duy trì `brace_depth`, bỏ qua các dấu ngoặc lồng nhau trong chuỗi escaped (`\"`).
  - Trích xuất:
    - `PPFT`: Tìm regex `value="([^"]+)"` bên trong chuỗi HTML `server_data["sFTTag"]`.
    - `urlPost`: Lấy trực tiếp từ `server_data["urlPost"]`.
  - Thu thập Cookies: `MSPRequ`, `uaid`, `MSPOK`, `OParams`.

#### Bước 2: Xác Thực Mật Khẩu & Thiết Lập Phiên Web (Web Auth)
- **Mục đích:** Gửi thông tin định danh và mật khẩu đã URL-encode để thiết lập phiên đăng nhập Web hoàn chỉnh.
- **Endpoint:** `POST <urlPost>`
- **Headers:** `Content-Type: application/x-www-form-urlencoded`, `Referer: <Bước 1 URL>`, `User-Agent: <Đồng bộ>`.
- **Payload:** `urllib.parse.urlencode({"login": email, "loginfmt": email, "passwd": password, "PPFT": ppft})`.
- **Xử lý 3 kịch bản phản hồi:**
  1. **Happy Path (HTTP 302 Found):** Nhận chuyển hướng về `redirect_uri`. Bộ cookie trả về tại header `Set-Cookie` chứa đầy đủ `.ASPXAUTH`, `MSPAuth`, `WLSSC`, `MSPOK`. Lưu toàn bộ cookie vào Cookie Jar.
  2. **Tiếp tục luồng (HTTP 200 kèm `<form id="fmHF">`):** Xuất hiện khi URL chuyển hướng chứa cờ `cancel?mkt=`. Bóc tách `{ipt, pprid, uaid}`, gửi POST tới `action` của form, nhận `returnUrl` và gửi GET để thu thập đủ cookie phiên.
  3. **Lỗi xác thực & Thử thách an ninh:**
     - Nếu `fHasError: true`: Đọc thông điệp lỗi trong `sErrTxt`. Nếu là sai thông tin đăng nhập, ném `AuthenticationError`. Nếu tài khoản bị treo/khóa, ném `AccountRestrictedError`.
     - Nếu xuất hiện `urlArkoseEnforcement` hoặc `oCaptchaInfo`: Bị kích hoạt FunCaptcha, ném `StepUpRequiredError`.

#### Bước 3: Silent Delegation Lấy Token `PIFD.*` (24 Giờ)
- **Mục đích:** Sử dụng Web Session Cookies từ Bước 2 để xin cấp quyền truy cập tài nguyên số dư mà không cần tương tác người dùng.
- **Endpoint:**
  `GET https://login.live.com/oauth20_authorize.srf?client_id=000000000004773A&response_type=token&scope=PIFD.Read+PIFD.Create+PIFD.Update+PIFD.Delete&redirect_uri=https://account.microsoft.com/auth/complete-silent-delegate-auth&state={"scopeSet":"pidl"}&prompt=none`
- **Headers:** Gửi kèm toàn bộ Session Cookies đã thu thập ở Bước 2.
- **Xử lý phản hồi (HTTP 302 Found):**
  - Trích xuất token từ URL fragment chuyển hướng: `#access_token=<PIFD_TOKEN>&token_type=bearer&expires_in=86400`.
  - Token `PIFD.*` có hiệu lực **86.400 giây (24 giờ)**.
  - Lưu trữ `pifd_token` và thời điểm hết hạn `pifd_expires_at` vào bộ nhớ phiên của tài khoản.

#### Bước 4: Truy Vấn Số Dư Ví (Balance Extraction)
- **Mục đích:** Lấy số dư ví điện tử của tài khoản Microsoft.
- **Endpoint:**
  `GET https://paymentinstruments.mp.microsoft.com/v6.0/users/me/paymentInstrumentsEx?status=active,removed&language=en-GB`
- **Headers:**
  - `Authorization: MSADELEGATE1.0=<PIFD_TOKEN>` (Bắt buộc đúng tiền tố `MSADELEGATE1.0=`).
  - `Origin: https://account.microsoft.com`
  - `Referer: https://account.microsoft.com/`
  - `Accept: application/json`
- **Xử lý dữ liệu:**
  - Lọc mảng instruments tìm item có `paymentMethod.paymentMethodType == "stored_value"`.
  - Lấy `balance = float(item["details"]["balance"])` và `currency = str(item["details"]["currency"]).upper()`.
  - **Invariant:** Nếu không tìm thấy instrument `stored_value`, giữ nguyên `balance_amount = None` và kích hoạt Bước 5 để xác định mã vùng quốc gia.

#### Bước 5: Fallback Truy Vấn Vùng Thanh Toán (Billing Address Profile)
- **Mục đích:** Khi tài khoản chưa nạp số dư (`paymentInstrumentsEx` trả về `[]`), truy vấn địa chỉ thanh toán để xác định quốc gia (`country`).
- **Endpoint:**
  `GET https://paymentinstruments.mp.microsoft.com/v6.0/users/me/addresses`
- **Headers:** Dùng chung `Authorization: MSADELEGATE1.0=<PIFD_TOKEN>`.
- **Trích xuất:** Lấy `country` (mã ISO 2 ký tự: `US`, `TR`, `VN`,...).

---

## 3. THIẾT KẾ CƠ CHẾ RANDOM JITTER (ANTI-BOT DETECTION)

### 3.1. Nguyên Lý Chống Phát Hiện Tự Động Hóa
Hệ thống phòng vệ của Microsoft WAF và Microsoft Identity Risk Engine theo dõi khoảng thời gian giữa các requests (Timing Anomalies). Các bot tự động truyền thống thường gửi request ngay lập tức (< 50ms) sau khi nhận response, hoặc gửi theo chu kỳ cố định (Fixed Interval), điều này làm lộ dấu hiệu tự động hóa.

Cơ chế **Random Jitter** mô phỏng hành vi tự nhiên của con người thông qua việc phân bổ độ trễ ngẫu nhiên có kiểm soát giữa các pha tương tác.

### 3.2. Cấu Hình Phân Bổ Độ Trễ (Jitter Timing Matrix)

| Bước Chuyển Tiếp | Ý Nghĩa Mô Phỏng Hành Vi | Phân Bổ Thời Gian (Giây) | Loại Phân Bổ |
| :--- | :--- | :--- | :--- |
| **B1 -> B2 (Form Fill Jitter)** | Mô phỏng người dùng đọc trang, nhập email và gõ mật khẩu vào form | `1.50s - 2.80s` | Phân bổ chuẩn (Gaussian / Truncated Normal) |
| **B2 -> B3 (Navigation Jitter)** | Mô phỏng trình duyệt xử lý redirect và điều hướng sang trang Account | `0.80s - 1.60s` | Phân bổ ngẫu nhiên đều (Uniform) |
| **B3 -> B4 (API Dispatch Jitter)**| Mô phỏng trang SPA tải resource và gửi request nền lấy thông tin ví | `0.40s - 1.00s` | Phân bổ ngẫu nhiên đều (Uniform) |
| **B4 -> B5 (Fallback Jitter)** | Độ trễ phụ khi chuyển tiếp sang endpoint địa chỉ | `0.30s - 0.70s` | Phân bổ ngẫu nhiên đều (Uniform) |

### 3.3. Thiết Kế Module `AntiBotJitter`
Module Jitter được thiết kế dưới dạng policy độc lập trong `src/xbox_manager/infrastructure/microsoft/jitter.py`:
- Cung cấp hàm `async def apply_jitter(self, stage: JitterStage) -> float` thực thi `asyncio.sleep()`.
- Cung cấp cờ `enabled: bool` (mặc định `True` trong production, `False` trong Unit Tests để bộ test chạy tức thì trong vài mili-giây).
- Cho phép inject `random_func` để kiểm thử tất định (Deterministic Testing).

---

## 4. QUẢN LÝ PHIÊN & VÒNG ĐỜI TOKEN 3 TẦNG (TOKEN LIFECYCLE MANAGEMENT)

### 4.1. Kiến Trúc Lưu Trữ Phiên Trong `Account.encrypted_secret_blob`
Không cần thay đổi DDL SQLite hiện tại, trường `encrypted_secret_blob` (kiểu `BLOB` trong bảng `accounts`) được sử dụng làm nơi lưu trữ an toàn toàn bộ dữ liệu phiên:

```
[ MicrosoftSessionData ] (Python Dataclass)
  ├─ cookies: dict[str, str]       (.ASPXAUTH, MSPAuth, WLSSC, MSPOK, uaid...)
  ├─ pifd_token: str | None        (Token thanh toán MSADELEGATE1.0)
  ├─ pifd_expires_at: str | None   (ISO 8601 Timestamp)
  └─ country_code: str | None      (Mã quốc gia US, VN, TR...)
                 │
                 ▼ (json.dumps -> UTF-8 bytes)
[ Plaintext Session Bytes ]
                 │
                 ▼ (SecretStoreProtocol.encrypt / Windows DPAPI CurrentUser)
[ Ciphertext Blob ] ──> Lưu vào database: accounts.encrypted_secret_blob
```

### 4.2. Thuật Toán Điều Phối 3 Tầng Khi Thực Thi `fetch_balance`

Khi `MicrosoftBalanceAdapter.fetch_balance(account)` được gọi:

```
                                [ BẮT ĐẦU fetch_balance ]
                                            │
                                            ▼
                       ┌─────────────────────────────────────────┐
                       │ Có encrypted_secret_blob trong Account? │
                       └────────────────────┬────────────────────┘
                                            │
                    ┌───────────────────────┴───────────────────────┐
                    │ CÓ                                            │ KHÔNG
                    ▼                                               ▼
     ┌───────────────────────────────┐               ┌───────────────────────────────┐
     │ Giải mã qua SecretStore       │               │ Giải mã encrypted_password    │
     │ Đọc MicrosoftSessionData      │               │ Có mật khẩu hợp lệ?           │
     └──────────────┬────────────────┘               └──────────────┬────────────────┘
                    │                                               │
                    ▼                                      ┌────────┴────────┐
     ┌───────────────────────────────┐                     │ CÓ              │ KHÔNG
     │ PIFD Token còn hạn (> 5 phút)?│                     ▼                 ▼
     └──────────────┬────────────────┘              [ Chạy TẦNG 3 ]   [ Ném lỗi:       ]
                    │                               (B1 + B2 + B3     [ Authentication ]
          ┌─────────┴─────────┐                     + B4 + B5)        [ Error          ]
          │ CÓ                │ KHÔNG                       │
          ▼                   ▼                             ▼
   [ Chạy TẦNG 1 ]     [ Chạy TẦNG 2 ]          [ Lưu Session Mới Vào ]
   (Gọi B4 + B5)       (Gọi B3 lấy PIFD)        [ encrypted_secret_blob]
          │                   │                             │
          │ Thất bại (401)    │ Thất bại (Redirect login)   │
          └─────────►─────────┴──────────────►──────────────┘
```

1. **Tầng 1 (Fast-Path Cache):**
   - Nếu `pifd_token` còn hạn sử dụng (thời điểm hiện tại trước `expires_at` ít nhất 5 phút dự phòng), nạp token và gọi thẳng Bước 4 (Balance) và Bước 5 (Fallback nếu cần).
   - Thời gian thực thi: **< 150ms**.
   - Nếu nhận HTTP 401 Unauthorized (token bị thu hồi sớm), tự động hạ cấp xuống Tầng 2.
2. **Tầng 2 (Silent Delegation Renewal):**
   - Nạp Session Cookies từ `MicrosoftSessionData`.
   - Gửi GET Bước 3 với `prompt=none`.
   - Nếu thành công (HTTP 302 về callback): Trích xuất `pifd_token` mới hạn 24h, cập nhật `MicrosoftSessionData`, mã hóa và lưu lại vào `encrypted_secret_blob`, sau đó gọi Bước 4 và 5.
   - Thời gian thực thi: **~200ms - 350ms**.
   - Nếu Bước 3 chuyển hướng về trang đăng nhập `login.srf` (Cookies phiên đã hết hạn sau 14-30 ngày), tự động hạ cấp xuống Tầng 3.
3. **Tầng 3 (Slow-Path Full Relogin):**
   - Chỉ kích hoạt khi tài khoản mới tạo hoặc Session Cookies đã chết.
   - Giải mã mật khẩu từ `encrypted_password_blob` bằng `SecretStoreProtocol.decrypt()`.
   - Thực hiện tuần tự Bước 1 -> Jitter -> Bước 2 -> Jitter -> Bước 3 -> Jitter -> Bước 4 (+ Bước 5).
   - Đóng gói toàn bộ Session Cookies và Token mới vào `MicrosoftSessionData`, mã hóa và cập nhật `encrypted_secret_blob`.
   - Cập nhật trạng thái `auth_state = AuthState.AUTHENTICATED`.

---

## 5. THIẾT KẾ LỚP MẠNG & AN TOÀN BẢO MẬT (TRANSPORT & SAFE LOGGING)

### 5.1. Trừu Tượng Hóa Giao Thức Mạng (`HttpTransportProtocol`)
Để đảm bảo Clean Architecture, tầng Core/Domain không bao giờ phụ thuộc trực tiếp vào thư viện HTTP bên ngoài (`httpx` hay `curl_cffi`). Adapter sử dụng abstraction:

```python
class HttpResponseDTO:
    status_code: int
    headers: dict[str, str]
    text: str
    cookies: dict[str, str]
    url: str


class HttpTransportProtocol(Protocol):
    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | str | None = None,
        cookies: dict[str, str] | None = None,
        follow_redirects: bool = False,
        timeout: float = 30.0,
    ) -> HttpResponseDTO: ...
```

- **Môi trường Live Production:** Sử dụng `CurlCffiTransport` (dựa trên thư viện `curl_cffi`) để giả lập 100% vân tay TLS/JA4 và HTTP/2 Frame parameters của Google Chrome 12x, loại bỏ nguy cơ bị Microsoft WAF nhận diện bất thường.
- **Môi trường Testing / CI:** Sử dụng `MockHttpTransport` (không cần mạng, trả về dữ liệu mẫu fixture) hoặc `HttpxTransport` cho các bài kiểm tra tích hợp nhẹ.
- **Cập nhật dependency:** Thêm `curl-cffi>=0.16.0` vào `pyproject.toml`.

### 5.2. Mở Rộng Sanitizer Bảo Vệ Thông Tin Nhạy Cảm (`sanitizer.py`)
Báo cáo kiểm chứng cho thấy API sử dụng header `Authorization: MSADELEGATE1.0=<TOKEN>`. Regex của `sanitizer.py` hiện tại mới chỉ che `Bearer `. Cần nâng cấp:
1. Thêm regex che giấu token ủy quyền Microsoft:
   `r"(?i)\bMSADELEGATE1\.0=[A-Za-z0-9_\-\.]+` -> `Authorization: MSADELEGATE1.0=[REDACTED_DELEGATE_TOKEN]`
2. Thêm regex che giấu giá trị `PPFT` trong chuỗi form data hoặc log.
3. Bổ sung các test cases kiểm tra che giấu `MSADELEGATE` vào `tests/unit/test_sanitizer.py`.

---

## 6. MA TRẬN ÁNH XẠ MÃ LỖI MICROSOFT VÀ NGOẠI LỆ DOMAIN (EXCEPTION MAPPING)

Hệ thống xử lý ngoại lệ chuyển đổi toàn bộ mã lỗi HTTP và nội dung phản hồi từ Microsoft sang hệ thống ngoại lệ chuẩn mực tại `src/xbox_manager/core/exceptions.py`:

| Tình Huống Phản Hồi Từ Microsoft | Mã Lỗi Phát Hiện | Ngoại Lệ Domain Ném Ra | Trạng Thái Tài Khoản (`AuthState`) | Trạng Thái Đồng Bộ (`SyncStatus`) |
| :--- | :--- | :--- | :--- | :--- |
| `fHasError: true` và `sErrTxt` chứa thông báo sai mật khẩu | `ERR_BAD_CREDENTIALS` | `AuthenticationError("Sai tên đăng nhập hoặc mật khẩu.")` | `NEEDS_REAUTH` | `FAILED` |
| URL redirect chứa `identity/confirm` hoặc `Abuse` | `ERR_ACCOUNT_LOCKED` | `AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")` | `NEEDS_REAUTH` | `FAILED` |
| Xuất hiện iframe Arkose Labs FunCaptcha (`oCaptchaInfo`) | `ERR_CAPTCHA_CHALLENGE` | `StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")` | `NEEDS_REAUTH` | `FAILED` |
| Bước 3 chuyển hướng về `login.srf` và không có password | `ERR_SESSION_EXPIRED` | `TokenExpiredError("Phiên đăng nhập đã hết hạn, cần xác thực lại.")` | `NEEDS_REAUTH` | `FAILED` |
| HTTP Status 429 Too Many Requests | `ERR_RATE_LIMITED` | `RateLimitedError("Bị giới hạn tần suất yêu cầu.", retry_after=...)` | Giữ nguyên | `FAILED` |
| HTTP Status 500, 502, 503, 504 hoặc Timeout mạng | `ERR_NETWORK_UNAVAILABLE`| `BalanceApiUnavailableError("Máy chủ Microsoft không phản hồi.")` | Giữ nguyên | `FAILED` |
| Dữ liệu JSON Bước 4 không đúng cấu trúc mong đợi | `ERR_INVALID_PAYLOAD` | `InvalidBalancePayloadError("Không thể phân tích dữ liệu số dư.")` | Giữ nguyên | `FAILED` |

---

## 7. CÔNG CỤ KIỂM CHỨNG ĐỘC LẬP (STANDALONE SMOKE RUNNER CLI)

Để đáp ứng **Ưu tiên số 1** (chứng minh API hoạt động tốt, chính xác trước khi tích hợp GUI/Batch), một công cụ dòng lệnh độc lập sẽ được xây dựng tại `tools/smoke_ms_balance.py`:

### 7.1. Chức Năng Của Smoke Runner
- Tiếp nhận tham số dòng lệnh:
  `uv run python tools/smoke_ms_balance.py --email <EMAIL> --password <PASSWORD>`
  Hoặc đọc từ file `.env` cục bộ (tuyệt đối không commit vào git).
- Tùy chọn cấu hình cờ:
  - `--no-jitter`: Tắt jitter để đo đạc độ trễ tối thiểu (Fast execution).
  - `--save-session <PATH>`: Lưu session cookies đã mã hóa vào file JSON để test tái cấp Tầng 2.
  - `--load-session <PATH>`: Chạy trực tiếp Tầng 2 (Silent Delegation) hoặc Tầng 1 (Fast-Path) mà không cần mật khẩu.
- Hiển thị tiến trình trực quan từng bước trên terminal:
  - B1: Khởi tạo & trích xuất PPFT (Thời gian ms, độ dài token).
  - Jitter delay (Số giây nghỉ).
  - B2: Gửi thông tin xác thực (Mã HTTP, danh sách cookies nhận được).
  - Jitter delay.
  - B3: Xin token PIFD.* (Thời gian ms, hạn token: 86400s).
  - Jitter delay.
  - B4: Đọc số dư ví (Balance amount, Currency).
  - B5: Đọc địa chỉ fallback nếu ví rỗng (Country code).
- Định dạng in kết quả sạch: Email được che tự động qua `mask_email()`, token được che qua `mask_token_patterns()`.

---

## 8. PHÂN KỲ TRIỂN KHAI TỪNG BƯỚC (STEP-BY-STEP IMPLEMENTATION PHASES)

Kế hoạch được chia thành **6 Phases** rõ ràng, mỗi phase có mục tiêu cụ thể và tiêu chí hoàn thành đo lường được:

```
[ Phase 1: Nền tảng & Parser ] ──► [ Phase 2: Transport & Jitter ] ──► [ Phase 3: Auth Flow ]
                                                                             │
[ Phase 6: Quality Gates & CI ] ◄── [ Phase 5: Smoke Runner ] ◄── [ Phase 4: Adapter & Balance ]
```

### Phase 1: Xây Dựng Bộ Bóc Tách Parser, DTOs & Mở Rộng Sanitizer
- **Mục tiêu:** Tạo các cấu trúc dữ liệu cơ bản, bộ parser ngoặc cân bằng và đảm bảo an toàn log.
- **Nhiệm vụ chi tiết:**
  1. Cập nhật `pyproject.toml` bổ sung dependency `curl-cffi>=0.16.0`.
  2. Mở rộng `src/xbox_manager/infrastructure/security/sanitizer.py`:
     - Thêm pattern che `Authorization: MSADELEGATE1.0=<TOKEN>`.
     - Thêm pattern che `PPFT` form token.
  3. Viết unit tests cho sanitizer cập nhật tại `tests/unit/test_sanitizer.py`.
  4. Tạo module `src/xbox_manager/infrastructure/microsoft/parser.py`:
     - Triển khai `extract_server_data(html: str) -> dict[str, Any]` sử dụng thuật toán Balanced Brace.
     - Triển khai `extract_ppft_and_url_post(server_data: dict[str, Any]) -> tuple[str, str]`.
     - Triển khai `extract_fmhf_params(html: str) -> tuple[str, str, str, str]`.
  5. Tạo module `src/xbox_manager/infrastructure/microsoft/session.py`:
     - Định nghĩa dataclass `MicrosoftSessionData` (cookies, pifd_token, pifd_expires_at, country_code).
     - Hàm `serialize()` và `deserialize()`.
  6. Viết bộ unit tests cho parser tại `tests/unit/test_microsoft_parser.py` (kiểm thử 100% edge cases: ngoặc lồng nhau, chuỗi escape `\"`, HTML hỏng, thiếu PPFT).
- **Tiêu chí hoàn thành (Exit Criteria):**
  - Unit tests cho Parser & Sanitizer pass 100%.
  - `mypy` và `ruff` không có lỗi.

### Phase 2: Lớp Mạng Giao Tiếp & Cơ Chế Random Jitter
- **Mục tiêu:** Xây dựng cơ chế delay ngẫu nhiên chống bot và trừu tượng hóa tầng HTTP.
- **Nhiệm vụ chi tiết:**
  1. Tạo module `src/xbox_manager/infrastructure/microsoft/jitter.py`:
     - Định nghĩa `JitterStage` (FORM_FILL, NAVIGATION, API_DISPATCH, FALLBACK).
     - Định nghĩa `JitterPolicy` (hỗ trợ phân bổ Uniform, Gaussian, và cờ `enabled`).
     - Hàm `apply_jitter(stage: JitterStage) -> float`.
  2. Tạo module `src/xbox_manager/infrastructure/microsoft/transport.py`:
     - Định nghĩa `HttpTransportProtocol` và `HttpResponseDTO`.
     - Triển khai `CurlCffiTransport` (sử dụng `curl_cffi.requests.AsyncSession` với impersonate="chrome120").
     - Triển khai `MockHttpTransport` phục vụ test.
  3. Viết unit tests tại `tests/unit/test_microsoft_jitter.py` và `tests/unit/test_microsoft_transport.py`.
- **Tiêu chí hoàn thành (Exit Criteria):**
  - Jitter kiểm thử thành công cả 2 chế độ (chế độ bật có độ trễ, chế độ tắt chạy 0ms).
  - Mock transport giả lập hoàn hảo các request/response HTTP.

### Phase 3: Hiện Thực Hóa Luồng Đăng Nhập & Cấp Token (Bước 1, 2, 3)
- **Mục tiêu:** Xây dựng `MicrosoftAuthFlow` xử lý đăng nhập tài khoản và Silent Delegation.
- **Nhiệm vụ chi tiết:**
  1. Tạo module `src/xbox_manager/infrastructure/microsoft/auth_flow.py`:
     - Hàm `async def initialize_login_session() -> tuple[str, str, dict[str, str]]` (Bước 1).
     - Hàm `async def authenticate_credentials(email, password, ppft, url_post, cookies) -> dict[str, str]` (Bước 2).
       - Xử lý Happy Path 302.
       - Xử lý fmHF continuation form.
       - Xử lý ném `AuthenticationError`, `AccountRestrictedError`, `StepUpRequiredError`.
     - Hàm `async def acquire_pifd_token(cookies) -> tuple[str, int]` (Bước 3 - Silent Delegation).
  2. Viết unit tests toàn diện tại `tests/unit/test_microsoft_auth_flow.py`:
     - Test Happy path đăng nhập thành công.
     - Test Sai mật khẩu (HTTP 200 `fHasError: true`).
     - Test Tài khoản bị khóa (Redirect identity/confirm).
     - Test Gặp Arkose Captcha challenge.
     - Test Silent Delegation thành công cấp token 24h.
     - Test Silent Delegation hết hạn (Redirect login.srf).
- **Tiêu chí hoàn thành (Exit Criteria):**
  - Mọi trường hợp biên và phản hồi từ Microsoft đều được ánh xạ đúng ngoại lệ Core Domain.

### Phase 4: Triển Khai `MicrosoftBalanceAdapter` (Bước 4, 5 & 3-Tier Lifecycle)
- **Mục tiêu:** Hiện thực hóa adapter chính triển khai `BalanceSourceProtocol`.
- **Nhiệm vụ chi tiết:**
  1. Tạo module `src/xbox_manager/infrastructure/microsoft/balance_adapter.py`:
     - Class `MicrosoftBalanceAdapter` nhận `secret_store: SecretStoreProtocol`, `transport: HttpTransportProtocol`, `jitter: JitterPolicy`.
     - Triển khai phương thức chuẩn:
       `async def fetch_balance(self, account: Account) -> tuple[float | None, str | None, BalanceSource]`
     - Triển khai logic 3 tầng:
       - Tầng 1: Đọc session -> gọi B4/B5.
       - Tầng 2: Dùng cookies gọi B3 -> B4/B5.
       - Tầng 3: Giải mã password -> B1 -> B2 -> B3 -> B4/B5.
     - Bước 4: Lọc `stored_value` lấy `balance` và `currency`.
     - Bước 5: Fallback lấy `country`.
     - Đảm bảo Invariant: Khi không có `stored_value`, giữ `balance_amount = None`.
     - Cập nhật session mới vào `account.encrypted_secret_blob`.
  2. Cập nhật `src/xbox_manager/infrastructure/microsoft/__init__.py` export các class chính.
  3. Viết mock integration tests tại `tests/integration/test_microsoft_balance_adapter.py`:
     - Test tài khoản mới tinh (Tầng 3 -> Tầng 1).
     - Test tài khoản có session còn hạn (Tầng 1 chạy siêu tốc).
     - Test tài khoản token hết hạn nhưng cookie còn hạn (Tầng 2 Silent Delegation).
     - Test tài khoản ví rỗng kích hoạt Bước 5 Fallback (`balance_amount is None`).
- **Tiêu chí hoàn thành (Exit Criteria):**
  - `MicrosoftBalanceAdapter` tương thích 100% với `BalanceSourceProtocol`.
  - Invariant `balance_amount = None` được bảo toàn nguyên vẹn.

### Phase 5: Xây Dựng Công Cụ Smoke Runner CLI Độc Lập
- **Mục tiêu:** Tạo công cụ kiểm chứng trực tiếp trên dòng lệnh cho developer.
- **Nhiệm vụ chi tiết:**
  1. Tạo script `tools/smoke_ms_balance.py`:
     - Hỗ trợ nhập email/password trực tiếp hoặc đọc file cấu hình tạm.
     - In log từng bước, đo thời gian chạy thực tế của từng phase.
     - In kết quả số dư đã che thông tin nhạy cảm.
  2. Tạo tài liệu hướng dẫn chạy smoke test tại `docs/spec/SMOKE_TEST_GUIDE.md` hoặc tích hợp vào README.
- **Tiêu chí hoàn thành (Exit Criteria):**
  - Chạy thử nghiệm thành công trên tài khoản live thực tế hoặc qua mock runner giả lập.

### Phase 6: Kiểm Thử Toàn Diện, Rà Soát Chất Lượng & Tuân Thủ Quy Tắc
- **Mục tiêu:** Đảm bảo toàn bộ dự án đạt chuẩn production, không vi phạm bất kỳ quy tắc nào.
- **Nhiệm vụ chi tiết:**
  1. Rà soát **ZERO COMMENT RULE**: Chạy lệnh kiểm tra tự động đảm bảo **hoàn toàn không có ký tự `#`** (trừ shebang dòng 1 nếu có) trong bất kỳ file `.py` nào thuộc `src/xbox_manager/infrastructure/microsoft/` và các file test liên quan.
  2. Chạy `uv run ruff format --check` và `uv run ruff check`.
  3. Chạy `uv run mypy src/`.
  4. Chạy toàn bộ test suite:
     `uv run pytest -v --cov=xbox_manager --cov-report=term-missing --cov-fail-under=80`
  5. Đảm bảo benchmark không bị ảnh hưởng: `uv run pytest tests/perf/ -v`.
- **Tiêu chí hoàn thành (Exit Criteria):**
  - Pass 100% Quality Gates.
  - Sẵn sàng tạo PR tích hợp vào nhánh `beta`.

---

## 9. DANH MỤC FILES CẦN TẠO MỚI & SỬA ĐỔI (FILE MANIFEST)

| STT | Đường Dẫn File | Trạng Thái | Tầng Kiến Trúc | Trách Nhiệm Kỹ Thuật |
| :---: | :--- | :---: | :--- | :--- |
| 1 | `pyproject.toml` | Sửa đổi | Configuration | Bổ sung dependency `curl-cffi>=0.16.0`. |
| 2 | `src/xbox_manager/infrastructure/security/sanitizer.py` | Sửa đổi | Infrastructure | Thêm pattern che `MSADELEGATE1.0=` và `PPFT`. |
| 3 | `tests/unit/test_sanitizer.py` | Sửa đổi | Tests | Thêm unit tests cho MSADELEGATE token masking. |
| 4 | `src/xbox_manager/infrastructure/microsoft/parser.py` | Tạo mới | Infrastructure | Thuật toán `BalancedBraceParser`, trích xuất `PPFT`, `urlPost`, `fmHF`. |
| 5 | `src/xbox_manager/infrastructure/microsoft/session.py` | Tạo mới | Infrastructure | Cấu trúc `MicrosoftSessionData`, serialization & deserialization. |
| 6 | `src/xbox_manager/infrastructure/microsoft/jitter.py` | Tạo mới | Infrastructure | Điều phối Random Jitter (`JitterPolicy`, `apply_jitter`). |
| 7 | `src/xbox_manager/infrastructure/microsoft/transport.py` | Tạo mới | Infrastructure | `HttpTransportProtocol`, `CurlCffiTransport`, `MockHttpTransport`. |
| 8 | `src/xbox_manager/infrastructure/microsoft/auth_flow.py` | Tạo mới | Infrastructure | Xử lý Bước 1, 2 (Web Auth) và Bước 3 (Silent Delegation). |
| 9 | `src/xbox_manager/infrastructure/microsoft/balance_adapter.py` | Tạo mới | Infrastructure | Triển khai `BalanceSourceProtocol` với 3-Tier Lifecycle Engine. |
| 10 | `src/xbox_manager/infrastructure/microsoft/__init__.py` | Sửa đổi | Infrastructure | Export các public interface và classes của adapter package. |
| 11 | `tools/smoke_ms_balance.py` | Tạo mới | Tooling | Standalone CLI Smoke Runner kiểm nghiệm trực tiếp live probe. |
| 12 | `tests/unit/test_microsoft_parser.py` | Tạo mới | Tests | Unit tests cho bộ parser $O(N)$ đếm ngoặc cân bằng. |
| 13 | `tests/unit/test_microsoft_jitter.py` | Tạo mới | Tests | Unit tests kiểm thử cơ chế Random Jitter và Bypass. |
| 14 | `tests/unit/test_microsoft_auth_flow.py` | Tạo mới | Tests | Unit tests cho luồng xác thực Microsoft SSO và xử lý lỗi. |
| 15 | `tests/integration/test_microsoft_balance_adapter.py` | Tạo mới | Tests | Integration tests cho 3-Tier lifecycle và SQLite invariants. |

---

## 10. MA TRẬN TEST CASES & KỊCH BẢN KIỂM THỬ (TEST MATRIX)

| Mã Test Case | Nhóm Kiểm Thử | Kịch Bản Kiểm Thử | Kết Quả Mong Đợi |
| :--- | :--- | :--- | :--- |
| **TC-PARSE-01** | Parser | HTML chứa `var ServerData = {...}` chuẩn | Bóc tách thành công JSON dict đầy đủ các trường |
| **TC-PARSE-02** | Parser | HTML có dấu ngoặc nhọn `{}` lồng nhau trong chuỗi escaped `\"` | Không bị ngắt sớm, parse đúng toàn bộ block |
| **TC-PARSE-03** | Parser | HTML không chứa `var ServerData` hoặc mất cân bằng ngoặc | Ném `InvalidBalancePayloadError` |
| **TC-PARSE-04** | Parser | Trích xuất `PPFT` từ `sFTTag` và `urlPost` | Lấy đúng giá trị token và URL POST |
| **TC-PARSE-05** | Parser | Form `fmHF` chuyển hướng tiếp tục phiên | Bóc tách chính xác `{ipt, pprid, uaid, action}` |
| **TC-JITTER-01** | Jitter | Gọi `apply_jitter` khi `enabled=True` | Thời gian thực thi nằm trong khoảng `[min_sec, max_sec]` |
| **TC-JITTER-02** | Jitter | Gọi `apply_jitter` khi `enabled=False` (Test Mode) | Thực thi ngay lập tức (`0.0s`) không gây chậm test |
| **TC-AUTH-01** | Auth Flow | Bước 1 khởi tạo phiên thành công | Nhận `PPFT`, `urlPost` và 4 cookies cơ sở |
| **TC-AUTH-02** | Auth Flow | Bước 2 Happy Path (HTTP 302 chuyển hướng) | Nhận đầy đủ Web Session Cookies (`.ASPXAUTH`, `MSPAuth`...) |
| **TC-AUTH-03** | Auth Flow | Bước 2 Sai mật khẩu (`fHasError: true`, `sErrTxt`) | Ném `AuthenticationError` có nội dung đã che |
| **TC-AUTH-04** | Auth Flow | Bước 2 Tài khoản bị khóa (Chuyển hướng identity/confirm)| Ném `AccountRestrictedError` |
| **TC-AUTH-05** | Auth Flow | Bước 2 Bị chặn bởi Arkose Labs FunCaptcha | Ném `StepUpRequiredError` |
| **TC-DELEG-01** | Silent Deleg | Bước 3 gửi cookies hợp lệ với `prompt=none` | Nhận HTTP 302 cấp token `PIFD.*` hạn 24 giờ |
| **TC-DELEG-02** | Silent Deleg | Bước 3 cookies hết hạn (Chuyển hướng về login.srf) | Phát hiện phiên chết, yêu cầu đăng nhập lại Tầng 3 |
| **TC-BAL-01** | Adapter | Bước 4 có `stored_value` instrument | Trả về `(balance, currency, REVERSE_MS_LOGIN_INTERNAL_API)` |
| **TC-BAL-02** | Adapter | Bước 4 danh sách rỗng `[]` -> Kích hoạt Bước 5 | Trả về `(None, None, ...)` và cập nhật country |
| **TC-BAL-03** | Invariant | Bảo toàn số dư SQLite khi không có dữ liệu | `balance_amount` là `None`, KHÔNG BAO GIỜ là `0.00` |
| **TC-LIFE-01** | Lifecycle | Fast-Path: Token PIFD còn hạn (< 24h) | Gọi thẳng Bước 4, bỏ qua hoàn toàn Bước 1, 2, 3 |
| **TC-LIFE-02** | Lifecycle | Token PIFD hết hạn nhưng Cookie còn sống | Tự động chạy Bước 3 (Silent Delegation) lấy token mới |
| **TC-LIFE-03** | Lifecycle | Cả Token và Cookie đều hết hạn | Tự động chạy Slow-Path (Bước 1 + 2) với mật khẩu DPAPI |
| **TC-SEC-01** | Sanitizer | Log có chứa `Authorization: MSADELEGATE1.0=...` | Che thành `Authorization: MSADELEGATE1.0=[REDACTED_DELEGATE_TOKEN]`|

---

## 11. HƯỚNG DẪN THỰC THI CHO CÁC PHIÊN TIẾP THEO

Khi bước sang giai đoạn triển khai code thực tế, các phiên sau cần tuân thủ triệt để nguyên tắc:
1. **Không chỉnh sửa vội vàng:** Triển khai tuần tự theo đúng thứ tự từ Phase 1 đến Phase 6.
2. **Kiểm tra Zero Comment Rule:** Mỗi khi tạo hoặc sửa bất kỳ file `.py` nào, tự động grep kiểm tra:
   `grep -n "^[[:space:]]*#" src/xbox_manager/infrastructure/microsoft/*.py`
   Đảm bảo kết quả trả về **hoàn toàn trống**.
3. **Chạy test song hành:** Viết test song song với việc viết code. Mỗi class/hàm mới đều phải có unit test tương ứng đảm bảo độ phủ coverage đạt ngưỡng `>= 80%`.
4. **Kiểm chứng độc lập bằng Smoke Runner:** Sử dụng `tools/smoke_ms_balance.py` để chứng minh luồng hoạt động mượt mà và chính xác trước khi kết thúc công việc.
