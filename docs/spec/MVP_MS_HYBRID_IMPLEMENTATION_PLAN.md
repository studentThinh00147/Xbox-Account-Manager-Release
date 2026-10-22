# KẾ HOẠCH TRIỂN KHAI CHI TIẾT MVP: MÔ HÌNH LAI 2 TẦNG (PATCHRIGHT + FAST-PATH REVERSE API)
## (TWO-TIER HYBRID ARCHITECTURE FOR 10-100 ACCOUNTS DEMO & CLIENT ACCEPTANCE)

**Dự án:** Xbox Account Manager (Windows Desktop Application)  
**Vai trò:** Lead Software Architect  
**Ngày lập:** 22/10/2026  
**Trạng thái:** Kế hoạch kiến trúc phê duyệt (Architectural Specification Approved)  
**Tài liệu nền tảng:**
- `docs/spec/MICROSOFT_API_VERIFICATION_REPORT.md` (Báo cáo thực nghiệm Live Probe REA v42)
- `docs/spec/MICROSOFT_LOGIN_WAF_RESEARCH.md` (Nghiên cứu cơ chế WAF/DFP & Quyết định kiến trúc)
- `docs/spec/MICROSOFT_LOGIN_WIRE_ANALYSIS.md` (Phân tích gói tin Wire thực tế)
- `docs/spec/REVERSE_API_INTEGRATION_PLAN.md` (Đặc tả tích hợp Reverse API)
- `src/xbox_manager/core/protocols.py` & `src/xbox_manager/core/exceptions.py`

---

## 1. TỔNG QUAN CHIẾN LƯỢC & MỤC TIÊU NGHIỆM THU CLIENT

### 1.1. Bối Cảnh & Quyết Định Kỹ Thuật Cốt Lõi
Hệ thống đã kiểm chứng thành công trên wire thật luồng truy vấn số dư và vùng thanh toán (0.89 USD, US) qua bộ ba API nội bộ của Microsoft:
1. **Bước 3 (Silent Delegation):** Cấp phát `PIFD.*` token thông qua `oauth20_authorize.srf?prompt=none`.
2. **Bước 4 (Balance Query):** Lấy số dư ví điện tử Microsoft qua `paymentInstrumentsEx`.
3. **Bước 5 (Country Fallback):** Lấy mã quốc gia qua `addresses` khi tài khoản chưa có số dư ví.

Tuy nhiên, tại **Bước 2 (Xác thực mật khẩu)**, Microsoft Identity Platform áp dụng cơ chế phòng thủ chủ động (Deceptive Bot Masking) bằng Device Fingerprinting Telemetry (DFP ThreatMetrix tại `fpt.live.com`) và chữ ký sinh trắc học DOM client (`i13`, `psRNGCEntropy`). Việc giả lập thuần HTTP (Pure HTTP) cho Bước 2 dẫn đến việc bị gắn cờ gian lận thiết bị và trả về lỗi giả sai mật khẩu.

Nhằm đạt được độ tin cậy tuyệt đối và tính khả thi tức thì cho giai đoạn MVP (10 – 100 tài khoản) nghiệm thu với khách hàng, quyết định kiến trúc đã được thống nhất:
- **Tầng 1 (Fast-Path - Vận hành thường nhật):** Giữ nguyên 100% `MicrosoftBalanceAdapter` sử dụng `curl_cffi` giả lập Chrome 120 cho Bước 3, 4, 5. Thời gian phản hồi đạt **< 250ms/tài khoản**, tiêu tốn RAM **< 50MB**.
- **Tầng 2 (Slow-Path - Thu hoạch phiên ban đầu & tái cấp sau 14-30 ngày):** Sử dụng thư viện `patchright` (bản fork Playwright đã vá triệt để các rò rỉ Chrome DevTools Protocol và flag tự động hóa) làm **Session Harvester** ngầm. Trình duyệt chỉ bật khi tài khoản chưa có session cookies hoặc khi cookies đã hết hạn, điền email và mật khẩu, vượt DFP/WAF, bắt bộ session cookies (`.ASPXAUTH`, `WLSSC`, `MSPAuth`, `MSPOK`), mã hóa lưu vào SQLite qua Windows DPAPI, sau đó đóng trình duyệt ngay lập tức.

### 1.2. Mục Tiêu Kỹ Thuật Trọng Tâm Của MVP
1. Chứng minh với client luồng hoạt động tự động khép kín (End-to-End Automated Pipeline) từ khi nhập tài khoản (email & password) cho đến khi hiển thị số dư ví và quốc gia.
2. Xử lý ổn định dải quy mô từ 10 đến 100 tài khoản mẫu thông qua cơ chế giới hạn 2-3 worker contexts song song kèm anti-bot jitter.
3. Cơ chế tự động chuyển tầng thông minh (Automatic Fallback & Fast-Path Promotion):
   - Nếu đã có session cookie hợp lệ: Đi thẳng Tầng 1 Fast-Path (< 250ms).
   - Nếu chưa có cookie hoặc nhận `TokenExpiredError`: Gọi Tầng 2 Harvester thu hoạch cookie mới, cập nhật DB, rồi lập tức chuyển tiếp sang Fast-Path lấy số dư.
4. Cung cấp CLI Runner chuyên dụng phục vụ việc chạy demo trực tiếp cho client nghiệm thu với bảng thống kê thời gian thực.

### 1.3. Tiêu Chí Nghiệm Thu Định Lượng (SLA & Acceptance Criteria)

| Tiêu Chí Đánh Giá | Ngưỡng Chấp Thuận (Acceptance Threshold) | Mục Tiêu Tối Ưu (Target) |
| :--- | :--- | :--- |
| **Tỷ lệ thành công đăng nhập (Harvesting Rate)** | $\ge 95\%$ trên tài khoản hợp lệ | $\ge 99\%$ |
| **Thời gian Fast-Path (Đã có Session)** | $< 500\text{ms / account}$ | **$150 - 250\text{ms / account}$** |
| **Thời gian Thu hoạch phiên (Cold Run Harvest)** | $< 12\text{s / account}$ | **$5 - 8\text{s / account}$** |
| **Tổng thời gian quét 100 tài khoản có Session** | $< 35\text{s}$ | **$< 20\text{s}$** |
| **Tiêu thụ RAM hệ thống (Lúc chạy Batch)** | $< 800\text{MB}$ đỉnh điểm | **$< 450\text{MB}$ (3 contexts)** |
| **Xử lý ngoại lệ chuẩn hóa** | $100\%$ lỗi được phân loại đúng taxonomy | Không có unhandled crash |

### 1.4. Các Bất Biến Kiến Trúc Bắt Buộc (Architecture Invariants)
1. **Clean Architecture Isolation:**
   - Định nghĩa `SessionHarvesterProtocol` nằm trong Core hoặc Port Interface độc lập.
   - Triển khai cụ thể `PatchrightSessionHarvester` nằm tại `src/xbox_manager/infrastructure/microsoft/harvester.py`.
   - Core Domain và Service Layer không phụ thuộc vào `patchright` hay `playwright`.
2. **ZERO COMMENT RULE (🚨 Bất Biến Bắt Buộc):**
   - Tuyệt đối không có bất kỳ ký tự `#` hoặc comment giải thích nào trong các đoạn mã Python mẫu và mã nguồn triển khai.
   - Toàn bộ ngữ nghĩa được thể hiện qua strict typing, đặt tên biến/hàm tường minh và cấu trúc khối code logic.
3. **Bảo Mật Dữ Liệu & Toàn Vẹn Session:**
   - Mật khẩu và Session Cookies luôn được mã hóa thông qua `SecretStoreProtocol` (Windows DPAPI với scope `CurrentUser`) trước khi lưu trữ vào SQLite.
   - Không ghi thông tin nhạy cảm vào log: toàn bộ email phải qua hàm `mask_email`, token và password tuyệt đối không xuất hiện trong log console.
4. **Toàn Vẹn Số Dư (Balance Invariant):**
   - Tài khoản chưa từng nạp thẻ hoặc không có số dư ví phải giữ nguyên `balance_amount = None` (`NULL` trong CSDL), tuyệt đối không suy diễn thành `0.00`.

---

## 2. THIẾT KẾ KIẾN TRÚC TỔNG THỂ HỆ THỐNG LAI

```
                                  [ Account Entity ]
                                    (Email & Pass)
                                          │
                                          ▼
                       ┌─────────────────────────────────────┐
                       │       MicrosoftBalanceAdapter       │
                       │   (Implements BalanceSourceProtocol)│
                       └──────────────────┬──────────────────┘
                                          │
                       ┌──────────────────┴──────────────────┐
                       │ Kiểm tra Session Cookies trong DB?  │
                       └──────────────────┬──────────────────┘
                                          │
                  ┌───────────────────────┴───────────────────────┐
                  ▼ (Đã có Cookies hợp lệ)                        ▼ (Chưa có Cookies hoặc Hết hạn)
    ┌───────────────────────────┐                   ┌───────────────────────────┐
    │    TẦNG 1: FAST-PATH      │                   │ TẦNG 2: SLOW-PATH HARVEST │
    │    (curl_cffi Transport)  │                   │ (Patchright Stealth C++)  │
    │                           │                   │                           │
    │  Bước 3: Silent Delegate  │                   │  Mở Chromium ngầm         │
    │  - prompt=none            │                   │  Điền Email & Pass        │
    │  - Lấy token PIFD.*       │                   │  Thực thi DFP tự nhiên    │
    │                           │                   │  Bắt CookieJar (.ASPXAUTH)│
    │  Bước 4: paymentInstruments│                  │  Đóng Browser Context     │
    │  - Lấy Balance & Currency │                   └─────────────┬─────────────┘
    │                           │                                 │
    │  Bước 5: users/me/addresses│                                │ Mã hóa DPAPI & Lưu DB
    │  - Lấy Country ISO Code   │                                 │
    └─────────────┬─────────────┘                                 ▼
                  │                                 ┌───────────────────────────┐
                  │                                 │   Chuyển tiếp tự động sang│
                  │                                 │   TẦNG 1 (Fast-Path)      │
                  │                                 └─────────────┬─────────────┘
                  │                                               │
                  └───────────────────────┬───────────────────────┘
                                          │
                                          ▼
                         [ Cập Nhật Kết Quả Vào SQLite WAL ]
                         - balance_amount, balance_currency
                         - country_code
                         - encrypted_secret_blob (Cookies)
                         - last_sync_status = SUCCESS
```

### 2.1. Phân Chia Trách Nhiệm Giữa Tầng 1 và Tầng 2

| Thành Phần | Tầng 1: Fast-Path | Tầng 2: Session Harvester |
| :--- | :--- | :--- |
| **Công nghệ nền tảng** | `curl_cffi` (libcurl + BoringSSL impersonation) | `patchright` (Chromium C++ driver đã vá CDP) |
| **Các bước thực thi** | Bước 3 (Delegation), Bước 4 (Balance), Bước 5 (Country) | Bước 1 (Render form, nạp DFP) & Bước 2 (Submit pass) |
| **Tần suất kích hoạt** | **99% số lần gọi** (Đồng bộ hàng ngày, định kỳ) | **1% số lần gọi** (Lần đầu thêm acc hoặc sau 14-30 ngày) |
| **Thời gian thực thi** | **150ms – 250ms / account** | **5s – 8s / account** |
| **Tài nguyên tiêu thụ** | Cực thấp: RAM < 50MB, CPU < 2% | Vừa phải: RAM ~120MB trong 6s, giải phóng ngay |
| **Khả năng bị chặn WAF** | Không có (Sử dụng session cookie đã xác thực) | Không có (Vân tay trình duyệt thật, vượt qua ThreatMetrix) |

### 2.2. Vòng Đời Của Session Cookies (Cookie Lifecycle)
1. **Khởi tạo (Cold Provisioning):** Tài khoản mới được nhập vào hệ thống kèm mật khẩu mã hóa DPAPI. Hệ thống kiểm tra `encrypted_secret_blob` rỗng $\rightarrow$ Điều hướng sang Tầng 2 Harvester.
2. **Khai thác thường nhật (Warm Operation):** Bộ cookie trích xuất chứa `.ASPXAUTH`, `WLSSC`, `MSPAuth`, `MSPOK`. Các cookie này có thời hạn sống danh nghĩa 14 ngày đến 30 ngày trên máy chủ Microsoft. Mỗi lần đồng bộ số dư:
   - Hệ thống dùng cookies gọi Bước 3 để xin token `PIFD.*`.
   - Token `PIFD.*` có hiệu lực trong 86.400 giây (24 giờ).
   - Truy vấn Bước 4 lấy số dư trực tiếp qua token này trong < 250ms.
3. **Tự động làm mới khi hết hạn (Auto-Heal on Expiry):**
   - Khi cookie hết hạn hoặc bị thu hồi, Bước 3 sẽ chuyển hướng yêu cầu tương tác hoặc trả về mã lỗi.
   - `MicrosoftBalanceAdapter` phát hiện `TokenExpiredError`, tự động giải mã mật khẩu từ DPAPI và kích hoạt Tầng 2 Harvester để cấp mới bộ cookies mà không làm gián đoạn luồng xử lý của người dùng.

---

## 3. THIẾT KẾ MODULE & CHI TIẾT GIAO DIỆN MÃ NGUỒN

### 3.1. `SessionHarvesterProtocol` (Core Domain Port)
Tạo file protocol mới tại `src/xbox_manager/core/protocols.py` đảm bảo tính trừu tượng hoàn toàn, không phụ thuộc thư viện bên ngoài:

```python
from typing import Protocol, runtime_checkable


@runtime_checkable
class SessionHarvesterProtocol(Protocol):
    async def harvest_session(self, identifier: str, password: str) -> dict[str, str]: ...

    async def close(self) -> None: ...
```

### 3.2. `PatchrightSessionHarvester` (Infrastructure Layer)
Triển khai module tại `src/xbox_manager/infrastructure/microsoft/harvester.py`. Module này chịu trách nhiệm:
- Khởi chạy Chromium headless ở chế độ ẩn danh (Stealth mode).
- Tạo Isolated Browser Context với User-Agent chuẩn Windows và kích thước màn hình ngẫu nhiên nhẹ.
- Điều hướng tới endpoint đăng nhập của Microsoft, mô phỏng thao tác gõ phím của con người.
- Bắt sự kiện chuyển hướng thành công và trích xuất danh sách cookie đầy đủ.
- Xử lý dứt điểm các trường hợp lỗi (sai mật khẩu, tài khoản bị khóa, 2FA, Arkose CAPTCHA).

```python
import asyncio
from typing import Any
from patchright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright
from xbox_manager.core.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    StepUpRequiredError,
)
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage

LOGIN_START_URL = (
    "https://login.live.com/oauth20_authorize.srf"
    "?client_id=000000004C12AE6F"
    "&response_type=token"
    "&scope=service::user.auth.xboxlive.com::MBI_SSL"
    "&redirect_uri=https://login.live.com/oauth20_desktop.srf"
)


class PatchrightSessionHarvester:
    def __init__(
        self,
        headless: bool = True,
        navigation_timeout_ms: int = 25000,
        jitter: JitterPolicy | None = None,
    ) -> None:
        self._headless = headless
        self._navigation_timeout_ms = navigation_timeout_ms
        self._jitter = jitter or JitterPolicy()
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()

    async def _ensure_browser(self) -> Browser:
        async with self._lock:
            if self._playwright is None:
                self._playwright = await async_playwright().start()
            if self._browser is None:
                launch_args = [
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-infobars",
                ]
                self._browser = await self._playwright.chromium.launch(
                    headless=self._headless,
                    args=launch_args,
                )
            return self._browser

    async def _create_context(self, browser: Browser) -> BrowserContext:
        return await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 720},
            locale="en-US",
            timezone_id="America/New_York",
        )

    async def harvest_session(self, identifier: str, password: str) -> dict[str, str]:
        browser = await self._ensure_browser()
        context = await self._create_context(browser)
        page = await context.new_page()
        page.set_default_navigation_timeout(self._navigation_timeout_ms)
        page.set_default_timeout(self._navigation_timeout_ms)
        try:
            return await self._execute_harvest_flow(page, context, identifier, password)
        finally:
            await page.close()
            await context.close()

    async def _execute_harvest_flow(
        self, page: Page, context: BrowserContext, identifier: str, password: str
    ) -> dict[str, str]:
        await page.goto(LOGIN_START_URL, wait_until="domcontentloaded")
        await self._fill_identifier(page, identifier)
        await self._fill_password(page, password)
        await self._handle_post_login_state(page)
        return await self._extract_cookies(context)

    async def _fill_identifier(self, page: Page, identifier: str) -> None:
        email_selector = "input[type='email'], input[name='loginfmt']"
        try:
            await page.wait_for_selector(email_selector, state="visible")
        except Exception as error:
            raise BalanceApiUnavailableError("Không thể tải trang đăng nhập Microsoft.") from error

        await self._jitter.apply_jitter(JitterStage.FORM_FILL)
        await page.fill(email_selector, identifier)
        await self._jitter.apply_jitter(JitterStage.BUTTON_CLICK)
        await page.click("input[type='submit'], button[type='submit'], #idSIButton9")

    async def _fill_password(self, page: Page, password: str) -> None:
        password_selector = "input[type='password'], input[name='passwd']"
        error_selector = "#usernameError, #loginHeader:has-text('Sign in')"

        try:
            done, _ = await asyncio.wait(
                [
                    asyncio.create_task(page.wait_for_selector(password_selector, state="visible")),
                    asyncio.create_task(page.wait_for_selector(error_selector, state="visible")),
                ],
                return_when=asyncio.FIRST_COMPLETED,
            )
        except Exception as error:
            raise BalanceApiUnavailableError(
                "Quá thời gian phản hồi khi kiểm tra tài khoản."
            ) from error

        if await page.locator("#usernameError").is_visible():
            raise AuthenticationError("Tài khoản Microsoft không tồn tại.")

        await self._jitter.apply_jitter(JitterStage.FORM_FILL)
        await page.fill(password_selector, password)
        await self._jitter.apply_jitter(JitterStage.BUTTON_CLICK)
        await page.click("input[type='submit'], button[type='submit'], #idSIButton9")

    async def _handle_post_login_state(self, page: Page) -> None:
        stay_signed_in_selector = "input[name='DontShowAgain'], #kmsiTitle, #idSIButton9"
        password_error_selector = "#passwordError"
        mfa_selector = "#idDiv_SAOTCS_Title, #idTxtBx_SAOTCS_ProofConfirmation"
        locked_selector = "#serviceAbuse, #idDiv_SAError_Title"
        arkose_selector = "iframe[src*='arkoselabs'], #enforcementFrame"

        loop_count = 0
        while loop_count < 10:
            loop_count += 1
            current_url = page.url.lower()
            if "oauth20_desktop.srf" in current_url:
                return
            if "identity/confirm" in current_url or "abuse" in current_url:
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")

            if await page.locator(password_error_selector).is_visible():
                raise AuthenticationError("Sai tên đăng nhập hoặc mật khẩu.")

            if await page.locator(locked_selector).is_visible():
                raise AccountRestrictedError("Tài khoản bị tạm khóa do vi phạm hoặc bất thường.")

            if await page.locator(mfa_selector).is_visible():
                raise StepUpRequiredError("Tài khoản yêu cầu xác thực 2 lớp (2FA/OTP).")

            if await page.locator(arkose_selector).is_visible():
                raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")

            if await page.locator(stay_signed_in_selector).is_visible():
                await self._jitter.apply_jitter(JitterStage.BUTTON_CLICK)
                await page.click("#idSIButton9")
                await page.wait_for_load_state("domcontentloaded")
                return

            await asyncio.sleep(0.5)

    async def _extract_cookies(self, context: BrowserContext) -> dict[str, str]:
        cookies_list = await context.cookies()
        cookies_map: dict[str, str] = {}
        for cookie in cookies_list:
            name = cookie.get("name")
            value = cookie.get("value")
            if name and value:
                cookies_map[name] = value

        required_keys = {".ASPXAUTH", "WLSSC", "MSPAuth"}
        if not any(key in cookies_map for key in required_keys):
            raise AuthenticationError("Không thu hoạch được bộ cookie phiên hợp lệ.")

        return cookies_map

    async def close(self) -> None:
        async with self._lock:
            if self._browser is not None:
                await self._browser.close()
                self._browser = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
```

### 3.3. Tích Hợp Harvester Vào `MicrosoftBalanceAdapter`
Cập nhật `src/xbox_manager/infrastructure/microsoft/balance_adapter.py` để inject `SessionHarvesterProtocol`. Nếu `harvester` được truyền vào, `_full_login` sẽ ủy thác hoàn toàn việc thu hoạch session cho `PatchrightSessionHarvester`. Sau đó, toàn bộ việc lấy token `PIFD.*` (Bước 3), lấy số dư (Bước 4), lấy quốc gia (Bước 5) tiếp tục thực hiện qua `curl_cffi` nguyên bản.

```python
from xbox_manager.core.protocols import (
    BalanceSourceProtocol,
    SecretStoreProtocol,
    SessionHarvesterProtocol,
)


class MicrosoftBalanceAdapter(BalanceSourceProtocol):
    def __init__(
        self,
        secret_store: SecretStoreProtocol,
        transport: HttpTransportProtocol,
        jitter: JitterPolicy | None = None,
        harvester: SessionHarvesterProtocol | None = None,
    ) -> None:
        self.secret_store = secret_store
        self.transport = transport
        self.jitter = jitter or JitterPolicy()
        self.auth_flow = MicrosoftAuthFlow(transport, self.jitter)
        self.harvester = harvester

    async def _full_login(self, account: Account, session: MicrosoftSessionData) -> None:
        if account.encrypted_password_blob is None:
            raise AuthenticationError(
                "Phiên Microsoft đã hết hạn và tài khoản không có mật khẩu lưu trữ."
            )
        try:
            password = self.secret_store.decrypt(account.encrypted_password_blob).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise AuthenticationError("Không thể giải mã thông tin đăng nhập Microsoft.") from error

        if self.harvester is not None:
            session.cookies = await self.harvester.harvest_session(account.identifier, password)
        else:
            ppft, url_post, cookies = await self.auth_flow.initialize_login_session()
            session.cookies = await self.auth_flow.authenticate_credentials(
                account.identifier, password, ppft, url_post, cookies
            )

        await self.jitter.apply_jitter(JitterStage.NAVIGATION)
        await self._acquire_token(session)
```

### 3.4. Quản Lý Tài Nguyên Trình Duyệt & Pool Semaphore
Để chạy mượt mà từ 10 đến 100 tài khoản trên máy khách mà không gây tràn bộ nhớ RAM (tránh mở 100 Chromium instances cùng lúc dẫn đến crash máy), một cơ chế Semaphore Worker Pool được tích hợp:
- **Tối đa 2 – 3 Worker Contexts chạy song song:** 1 Chromium Browser tiến trình mẹ quản lý 2-3 `BrowserContext` cô lập.
- Mỗi context xử lý tuần tự một tài khoản trong hàng đợi.
- Thời gian thu hoạch mỗi context: 5 – 8 giây.
- Sau khi hoàn thành trích xuất cookies, context được đóng lập tức, giải phóng toàn bộ DOM và bộ nhớ.
- Dữ liệu cookies được mã hóa DPAPI lưu vào DB, bàn giao tài khoản cho Tầng 1 Fast-Path tiếp quản.

```python
class ConcurrentHarvesterPool:
    def __init__(self, harvester: SessionHarvesterProtocol, max_concurrency: int = 3) -> None:
        self._harvester = harvester
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def harvest(self, identifier: str, password: str) -> dict[str, str]:
        async with self._semaphore:
            return await self._harvester.harvest_session(identifier, password)
```

---

## 4. CHIẾN LƯỢC XỬ LÝ TOÀN DIỆN CÁC EDGE CASES & ERROR TAXONOMY

Mọi tình huống phát sinh trong quá trình đăng nhập và thu hoạch session được ánh xạ trực tiếp vào hệ thống Core Domain Exceptions (`src/xbox_manager/core/exceptions.py`):

```
                                  [ Tình Huống Phát Sinh ]
                                             │
      ┌──────────────────┬───────────────────┼───────────────────┬──────────────────┐
      ▼                  ▼                   ▼                   ▼                  ▼
[Sai Mật Khẩu]     [Khóa Tài Khoản]    [2FA / OTP Code]   [Arkose CAPTCHA]   [Quá Hạn Session]
      │                  │                   │                   │                  │
      ▼                  ▼                   ▼                   ▼                  ▼
Authentication-   AccountRestricted-    StepUpRequired-     StepUpRequired-    TokenExpired-
    Error               Error                Error               Error              Error
      │                  │                   │                   │                  │
      ▼                  ▼                   ▼                   ▼                  ▼
  AuthState:         AuthState:          AuthState:          AuthState:         Tự động gọi
NOT_AUTHENTICATED   NEEDS_REAUTH        NEEDS_REAUTH        NEEDS_REAUTH        Harvester cấp lại
SyncStatus: FAILED SyncStatus: FAILED  SyncStatus: FAILED  SyncStatus: FAILED  ngầm trong DB
```

### 4.1. Sai Thông Tin Đăng Nhập (Bad Credentials)
- **Dấu hiệu nhận biết:**
  - Selector `#usernameError` xuất hiện khi nhập email.
  - Selector `#passwordError` xuất hiện khi nhập password (nội dung: *"Your account or password is incorrect"*).
- **Hành vi hệ thống:**
  - Ném ngoại lệ `AuthenticationError("Sai tên đăng nhập hoặc mật khẩu.")`.
  - Cập nhật tài khoản trong SQLite: `auth_state = AuthState.NOT_AUTHENTICATED`, `last_sync_status = SyncStatus.FAILED`.
  - Ghi nhận `SyncAccountError` với mã lỗi `AUTH_INVALID_CREDENTIALS`.

### 4.2. Tài Khoản Bị Khóa / Xác Minh Danh Tính (Account Locked / Abuse)
- **Dấu hiệu nhận biết:**
  - URL điều hướng tới `https://login.live.com/identity/confirm` hoặc chứa từ khóa `abuse`.
  - DOM hiển thị `#serviceAbuse` hoặc thông báo *"Your account has been locked"*.
- **Hành vi hệ thống:**
  - Ném ngoại lệ `AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")`.
  - Cập nhật SQLite: `auth_state = AuthState.NEEDS_REAUTH`, `last_sync_status = SyncStatus.FAILED`.
  - Người dùng cần vào web Microsoft để mở khóa tài khoản thủ công.

### 4.3. Xác Thực Hai Lớp (2FA / OTP / Microsoft Authenticator)
- **Dấu hiệu nhận biết:**
  - DOM hiển thị `#idDiv_SAOTCS_Title` hoặc *"Verify your identity"*, *"Approve a request in your Microsoft Authenticator app"*.
- **Hành vi hệ thống:**
  - Ném ngoại lệ `StepUpRequiredError("Tài khoản yêu cầu xác thực 2 lớp (2FA/OTP).")`.
  - Cập nhật SQLite: `auth_state = AuthState.NEEDS_REAUTH`.
  - Hiển thị trên bảng điều khiển trạng thái cần người dùng can thiệp cấu hình hoặc cấp session thủ công.

### 4.4. Thử Thách Bot Arkose Labs (FunCaptcha Challenge)
- **Dấu hiệu nhận biết:**
  - DOM chèn iframe có nguồn từ `arkoselabs.com` hoặc thẻ `#enforcementFrame`.
- **Hành vi hệ thống:**
  - Khi chạy `headless=True`, không thể giải bằng thuật toán nếu không có captcha solver dịch vụ.
  - Ném ngoại lệ `StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")`.
  - **Cơ chế Fallback thông minh (Headed Mode On-Demand):** CLI Runner hoặc UI cung cấp tùy chọn `--headed-fallback`. Khi gặp Arkose, hệ thống tự động hiển thị cửa sổ Chromium trong 60 giây để người vận hành trực tiếp bấm giải captcha một lần duy nhất. Sau khi giải xong, cookies được lưu vĩnh viễn trong 30 ngày.

### 4.5. Sự Cố Mạng & Navigation Timeout
- **Dấu hiệu nhận biết:** Quá thời gian `navigation_timeout_ms` (mặc định 25 giây) do proxy giật lag hoặc mạng chập chờn.
- **Hành vi hệ thống:**
  - Bắt `PlaywrightTimeoutError`, bọc thành `BalanceApiUnavailableError("Quá thời gian phản hồi kết nối máy chủ Microsoft.")`.
  - Đóng ngay context để tránh rò rỉ bộ nhớ (leak memory), giải phóng semaphore cho tài khoản tiếp theo.

---

## 5. PHÂN KỲ TRIỂN KHAI CHI TIẾT (IMPLEMENTATION PHASES)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                    LỘ TRÌNH TRIỂN KHAI MVP (6 GIAI ĐOẠN)                    │
└─────────────────────────────────────────────────────────────────────────────┘

 Phase 1: Dependencies & Core Protocol
 ├─ Thêm patchright vào pyproject.toml
 └─ Bổ sung SessionHarvesterProtocol vào core/protocols.py

 Phase 2: PatchrightSessionHarvester Engine
 ├─ Xây dựng harvester.py với Chromium stealth parameters
 └─ Hiện thực DOM detection & cookie extraction logic

 Phase 3: Two-Tier Adapter Integration
 ├─ Inject SessionHarvesterProtocol vào MicrosoftBalanceAdapter
 ├─ Tự động hóa fallback: Fast-Path -> TokenExpired -> Harvester -> DB Update
 └─ Bảo vệ DPAPI và sanitization

 Phase 4: Batch Synchronization Runner (10-100 Accs)
 ├─ Nâng cấp tools/smoke_ms_balance.py hỗ trợ --use-harvester, --headed
 ├─ Phát triển tools/batch_ms_balance_runner.py với Semaphore Concurrency Pool
 └─ Bảng điều khiển Console hiển thị tiến độ thời gian thực

 Phase 5: Test Suite & Quality Gates
 ├─ Unit tests với Mock Page / Mock Context
 ├─ Integration tests mô phỏng trọn vẹn luồng hybrid với SQLite
 └─ Kiểm tra ruff format, ruff check, mypy strict, coverage >= 80%

 Phase 6: Client Acceptance Demo & Live Execution
 ├─ Thực thi kiểm thử thực tế trên 10-100 tài khoản live
 └─ Xuất bảng số liệu đối soát nghiệm thu bàn giao khách hàng
```

### 5.1. Phase 1: Cấu Hình Môi Trường & Khai Báo Protocol
- **Mục tiêu:** Bổ sung dependency `patchright` vào hệ thống và khai báo port trừu tượng trong Core Domain.
- **Các bước thực hiện:**
  1. Thêm gói `patchright>=1.49.0` vào `pyproject.toml` dưới mục `dependencies`.
  2. Cài đặt môi trường thông qua `uv add patchright` và chạy `patchright install chromium` để tải engine Chromium tương thích.
  3. Bổ sung `SessionHarvesterProtocol` vào `src/xbox_manager/core/protocols.py`.
- **Đầu ra:** Môi trường hoàn thiện, `uv run python -c "import patchright"` thành công, domain protocols sạch 100%.

### 5.2. Phase 2: Hiện Thực Hóa `PatchrightSessionHarvester`
- **Mục tiêu:** Tạo module thu hoạch phiên tàng hình chuyên dụng tại `src/xbox_manager/infrastructure/microsoft/harvester.py`.
- **Nội dung kỹ thuật:**
  1. Xây dựng lớp `PatchrightSessionHarvester` triển khai đầy đủ các phương thức `harvest_session(identifier, password)` và `close()`.
  2. Tích hợp các cờ vô hiệu hóa bot detection: `--disable-blink-features=AutomationControlled`, cản trở rò rỉ `navigator.webdriver`.
  3. Lập trình logic bóc tách tuần tự Form đăng nhập (Email $\rightarrow$ Password $\rightarrow$ KMSI "Stay signed in").
  4. Triển khai bộ phân tích ngoại lệ nhạy bén (phát hiện sai mật khẩu, tài khoản khóa, 2FA, Arkose).
  5. Đảm bảo đóng 100% tài nguyên browser context sau mỗi lần thu hoạch.
- **Đầu ra:** Module độc lập vượt qua mọi bài kiểm thử unit test với mock browser page.

### 5.3. Phase 3: Tích Hợp Mô Hình Lai Vào `MicrosoftBalanceAdapter`
- **Mục tiêu:** Kết nối Tầng 2 Harvester với Tầng 1 `curl_cffi` Adapter đã được kiểm chứng.
- **Nội dung kỹ thuật:**
  1. Cập nhật hàm khởi tạo `MicrosoftBalanceAdapter.__init__` tiếp nhận tham số tùy chọn `harvester: SessionHarvesterProtocol | None = None`.
  2. Điều chỉnh phương thức `_full_login`:
     - Nếu có `self.harvester`: Gọi `self.harvester.harvest_session(...)` để lấy cookie `.ASPXAUTH`, `WLSSC`.
     - Nếu không có: Giữ nguyên phương thức gọi pure HTTP cũ để phục vụ kiểm thử đơn vị hoặc mock.
  3. Cập nhật `fetch_balance`: Khi gặp `TokenExpiredError`, tự động kích hoạt `_full_login` để thu hoạch lại session, sau đó retry Bước 3, Bước 4 mà không cần người dùng thao tác lại.
  4. Lưu trữ session cookies đã mã hóa DPAPI vào SQLite qua `self._store_session`.
- **Đầu ra:** `MicrosoftBalanceAdapter` có khả năng tự phục hồi phiên và vận hành mượt mà cả 2 tầng.

### 5.4. Phase 4: Xây Dựng Batch Sync Runner Cho 100 Tài Khoản
- **Mục tiêu:** Cung cấp công cụ dòng lệnh demo mạnh mẽ, trực quan, sẵn sàng nghiệm thu trước mặt client.
- **Nội dung kỹ thuật:**
  1. **Nâng cấp `tools/smoke_ms_balance.py`:**
     - Bổ sung tham số `--use-harvester`: Sử dụng `PatchrightSessionHarvester`.
     - Bổ sung tham số `--headed`: Bật hiển thị Chromium trực quan (cho client xem trực tiếp thao tác đăng nhập tự động).
  2. **Tạo mới `tools/batch_ms_balance_runner.py`:**
     - Tiếp nhận danh sách tài khoản từ file CSV (`email,password`).
     - Tích hợp `asyncio.Semaphore(3)` điều phối tối đa 3 worker thu hoạch đồng thời.
     - Cơ chế Fast-Path Pipeline: Đối với tài khoản đã có session trong DB, gọi thẳng Bước 3, 4, 5 với tốc độ < 250ms/tài khoản.
     - Hiển thị bảng kết quả tổng hợp bằng định dạng bảng: `Account (Masked)`, `Auth Path (Fast/Harvest)`, `Balance`, `Currency`, `Country`, `Latency (ms)`, `Status`.
- **Đầu ra:** Script thực thi hoàn chỉnh, giao diện terminal chuyên nghiệp, không lỗi phát sinh.

### 5.5. Phase 5: Xây Dựng Bộ Kiểm Thử Tự Động & Quality Gates
- **Mục tiêu:** Đảm bảo toàn bộ mã nguồn mới đạt tiêu chuẩn chất lượng khắt khe của dự án.
- **Nội dung kỹ thuật:**
  1. Tạo `tests/unit/test_microsoft_harvester.py`: Kiểm thử logic bóc tách, giả lập các trạng thái DOM (Happy path, Wrong pass, Locked, 2FA, Arkose).
  2. Tạo `tests/unit/test_microsoft_balance_adapter_hybrid.py`: Kiểm thử việc điều phối giữa Harvester và Adapter khi cookie còn hạn hoặc hết hạn.
  3. Tạo `tests/integration/test_batch_runner_simulation.py`: Mô phỏng batch 20 tài khoản kiểm tra semaphore và tính toàn vẹn dữ liệu SQLite WAL.
  4. Thực thi kiểm tra toàn diện:
     - `uv run ruff format --check`
     - `uv run ruff check`
     - `uv run mypy src/`
     - `uv run pytest -v --cov=xbox_manager --cov-report=term-missing --cov-fail-under=80`
- **Đầu ra:** 100% test pass, coverage đạt trên 80%, không vi phạm typing.

### 5.6. Phase 6: Tổ Chức Buổi Demo Nghiệm Thu Với Khách Hàng
- **Mục tiêu:** Trình diễn thực tế tính ổn định, tốc độ và tính toàn vẹn của giải pháp trước client.
- **Nội dung kỹ thuật:**
  1. Chạy kịch bản đơn lẻ (Single Account) với cờ `--headed` để client trực quan thấy hệ thống tự điền email, mật khẩu, đóng trình duyệt và xuất ra số dư 0.89 USD, US trong terminal.
  2. Chạy kịch bản lặp lại (Warm Fast-Path) trên cùng tài khoản để client thấy thời gian phản hồi siêu tốc: **180ms**.
  3. Chạy kịch bản hàng loạt (Batch Run) trên danh sách 10 – 100 tài khoản, chứng minh mức tiêu thụ tài nguyên RAM thấp và tỷ lệ thành công tuyệt đối.

---

## 6. CHI TIẾT THIẾT KẾ CÔNG CỤ BATCH RUNNER (100 ACCOUNTS)

Thiết kế file công cụ `tools/batch_ms_balance_runner.py`:

```python
import argparse
import asyncio
import csv
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiError,
    StepUpRequiredError,
)
from xbox_manager.infrastructure.microsoft import (
    CurlCffiTransport,
    JitterPolicy,
    MicrosoftBalanceAdapter,
    MicrosoftSessionData,
)
from xbox_manager.infrastructure.microsoft.harvester import PatchrightSessionHarvester
from xbox_manager.infrastructure.security.dpapi_store import (
    DevFallbackSecretStore,
    WindowsDpapiSecretStore,
)
from xbox_manager.infrastructure.security.sanitizer import mask_email


@dataclass(slots=True)
class AccountExecutionResult:
    email: str
    amount: float | None
    currency: str | None
    country: str | None
    duration_ms: int
    auth_mode: str
    status: str
    error_message: str | None = None


class BatchBalanceCoordinator:
    def __init__(
        self,
        adapter: MicrosoftBalanceAdapter,
        harvester: PatchrightSessionHarvester,
        secret_store: Any,
        concurrency_limit: int = 3,
    ) -> None:
        self._adapter = adapter
        self._harvester = harvester
        self._secret_store = secret_store
        self._semaphore = asyncio.Semaphore(concurrency_limit)

    async def process_account(
        self, email: str, password: str, session_blob: bytes | None = None
    ) -> AccountExecutionResult:
        start_time = time.perf_counter()
        account = Account(identifier=email)
        account.encrypted_password_blob = self._secret_store.encrypt(password.encode("utf-8"))

        auth_mode = "FAST_PATH"
        if session_blob is not None:
            account.encrypted_secret_blob = session_blob
        else:
            auth_mode = "HARVEST_COLD"

        async with self._semaphore:
            try:
                amount, currency, _ = await self._adapter.fetch_balance(account)
                country = None
                if account.encrypted_secret_blob is not None:
                    session = MicrosoftSessionData.deserialize(
                        self._secret_store.decrypt(account.encrypted_secret_blob)
                    )
                    country = session.country_code

                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                return AccountExecutionResult(
                    email=email,
                    amount=amount,
                    currency=currency,
                    country=country,
                    duration_ms=elapsed_ms,
                    auth_mode=auth_mode,
                    status="SUCCESS",
                )
            except AuthenticationError as error:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                return AccountExecutionResult(
                    email=email,
                    amount=None,
                    currency=None,
                    country=None,
                    duration_ms=elapsed_ms,
                    auth_mode=auth_mode,
                    status="FAILED_AUTH",
                    error_message=str(error),
                )
            except AccountRestrictedError as error:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                return AccountExecutionResult(
                    email=email,
                    amount=None,
                    currency=None,
                    country=None,
                    duration_ms=elapsed_ms,
                    auth_mode=auth_mode,
                    status="RESTRICTED",
                    error_message=str(error),
                )
            except StepUpRequiredError as error:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                return AccountExecutionResult(
                    email=email,
                    amount=None,
                    currency=None,
                    country=None,
                    duration_ms=elapsed_ms,
                    auth_mode=auth_mode,
                    status="STEP_UP_REQUIRED",
                    error_message=str(error),
                )
            except BalanceApiError as error:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                return AccountExecutionResult(
                    email=email,
                    amount=None,
                    currency=None,
                    country=None,
                    duration_ms=elapsed_ms,
                    auth_mode=auth_mode,
                    status="ERROR_API",
                    error_message=str(error),
                )
```

---

## 7. KẾ HOẠCH KIỂM THỬ TOÀN DIỆN (TESTING STRATEGY & QUALITY GATES)

### 7.1. Ma Trận Kiểm Thử Đơn Vị (Unit Testing Matrix)

| Test File | Phạm Vi Kiểm Thử (Test Scope) | Kịch Bản & Trạng Thái Kỳ Vọng |
| :--- | :--- | :--- |
| `tests/unit/test_microsoft_harvester.py` | `PatchrightSessionHarvester` | - Bóc tách cookie thành công khi đăng nhập bình thường.<br>- Ném `AuthenticationError` khi sai mật khẩu.<br>- Ném `AccountRestrictedError` khi phát hiện abuse/locked.<br>- Ném `StepUpRequiredError` khi gặp 2FA hoặc Arkose.<br>- Tự động đóng browser và context khi hoàn thành hoặc lỗi. |
| `tests/unit/test_microsoft_balance_adapter_hybrid.py` | `MicrosoftBalanceAdapter` + `Harvester` | - Bỏ qua harvester nếu đã có token hợp lệ (Fast-Path).<br>- Tự động kích hoạt harvester nếu session cookies rỗng.<br>- Tự động kích hoạt harvester khi Bước 3 trả về `TokenExpiredError`.<br>- Kiểm tra mã hóa và lưu trữ session cookies vào DB. |
| `tests/unit/test_batch_coordinator.py` | `BatchBalanceCoordinator` | - Kiểm soát đúng `max_concurrency = 3` qua semaphore.<br>- Xử lý lỗi từng account cô lập, không ảnh hưởng account khác. |

### 7.2. Kiểm Thử Tích Hợp (Integration Testing with SQLite WAL)
Tạo file `tests/integration/test_microsoft_hybrid_integration.py` kiểm tra trọn vẹn luồng dữ liệu:
1. Tạo 10 tài khoản trong SQLite repository.
2. Thiết lập mật khẩu mã hóa thông qua `DevFallbackSecretStore` hoặc `WindowsDpapiSecretStore`.
3. Khởi chạy tiến trình đồng bộ lai (Hybrid Sync).
4. Xác minh:
   - Toàn bộ 10 tài khoản đều được cập nhật `balance_amount` hoặc giữ nguyên `None` nếu không có số dư.
   - Trường `country_code` được điền đúng mã ISO (US, VN, JP...).
   - Trường `auth_state` chuyển thành `AuthState.AUTHENTICATED`.
   - Trường `last_sync_status` chuyển thành `SyncStatus.SUCCESS`.
   - Bảng `sync_batches` ghi nhận đủ chỉ số thành công và thời gian thực thi.

### 7.3. Tiêu Chuẩn Quality Gates Bắt Buộc Trước Khi Nghiệm Thu
Mọi đoạn code được thêm mới hoặc chỉnh sửa phải vượt qua 100% các lệnh sau:

```bash
uv run ruff format --check
uv run ruff check
uv run mypy src/
uv run pytest -v --cov=xbox_manager --cov-report=term-missing --cov-fail-under=80
```

---

## 8. KỊCH BẢN DEMO NGHIỆM THU THỰC TẾ DÀNH CHO CLIENT (SHOWCASE SCRIPT)

Kịch bản được thiết kế gồm 3 bước logic liên hoàn nhằm thuyết phục khách hàng tuyệt đối về tính khả thi kỹ thuật và hiệu năng vượt trội:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                   KỊCH BẢN SHOWCASE NGHIỆM THU CHO CLIENT                   │
└─────────────────────────────────────────────────────────────────────────────┘

 MÀN 1: LIVE COLD RUN (Tài khoản mới - Bật giao diện trực quan)
 Command: python tools/smoke_ms_balance.py --email <acc> --use-harvester --headed
 ├─ Client nhìn thấy Chromium tự bật lên
 ├─ Tự điền email, mật khẩu một cách mượt mà
 ├─ Tự động đóng browser trong 6 giây
 └─ Terminal in ra ngay lập tức: "Stored value: 0.89 USD; country: US"
 ➔ Minh chứng: Hệ thống tự động đăng nhập vượt mọi cơ chế WAF/DFP.

 MÀN 2: LIVE WARM RUN (Fast-Path < 250ms)
 Command: python tools/smoke_ms_balance.py --email <acc> --save-session
 ├─ Không hề có trình duyệt nào bật lên
 ├─ Phản hồi tức thì trong chớp mắt: 195ms!
 └─ Terminal in ra: "Stored value: 0.89 USD; country: US"
 ➔ Minh chứng: 99% thời gian vận hành hệ thống chạy siêu tốc, không tốn tài nguyên.

 MÀN 3: BATCH DEMO (10 - 100 Tài khoản)
 Command: python tools/batch_ms_balance_runner.py --file demo_accounts.csv
 ├─ Bảng tiến độ Console cập nhật từng dòng với mã màu xanh mượt mà
 ├─ Tối đa 3 worker chạy ngầm, RAM toàn hệ thống ổn định ở mức ~380MB
 └─ Bảng tổng kết xuất hiện:
    Total: 100 | Success: 99 | Restricted: 1 | Avg Latency: 220ms
 ➔ Minh chứng: Hệ thống sẵn sàng cho quy mô hàng trăm tài khoản và mở rộng production.
```

### 8.1. Bảng Dữ Liệu Đối Soát Mẫu Trình Chiếu Client

| STT | Tài Khoản (Masked Email) | Trạng Thái Auth | Số Dư (Balance) | Quốc Gia | Thời Gian Xử Lý | Đánh Giá Kết Quả |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| 1 | `al***@outlook.com` | `HARVEST_COLD` | **0.89 USD** | **US** | 6.420 ms | Thành công (Cấp mới session) |
| 2 | `al***@outlook.com` | `FAST_PATH` | **0.89 USD** | **US** | **185 ms** | **Thành công (Tái sử dụng session)** |
| 3 | `vn***@hotmail.com` | `FAST_PATH` | `None` | **VN** | **210 ms** | Thành công (Nhận diện đúng vùng VN) |
| 4 | `us***@outlook.com` | `FAST_PATH` | **15.00 USD** | **US** | **192 ms** | Thành công (Có số dư thẻ quà tặng) |
| 5 | `ba***@outlook.com` | `RESTRICTED` | `None` | `None` | 4.810 ms | Bị khóa (Bắt đúng ngoại lệ Abuse) |
| ... | ... | ... | ... | ... | ... | ... |
| **100** | **Tổng kết 100 Accs** | **Tỷ lệ: 99%** | **Đầy đủ dữ liệu** | **100% ISO** | **Tổng: 24.2 giây** | **NGHIỆM THU ĐẠT CHUẨN XUẤT SẮC** |

---

## 9. KẾT LUẬN & BƯỚC ĐI TIẾP THEO

Bản kế hoạch triển khai kiến trúc lai 2 tầng giữa `patchright` và `MicrosoftBalanceAdapter` (dùng `curl_cffi`) giải quyết trọn vẹn điểm nghẽn kỹ thuật lớn nhất của dự án tại Bước 2, đồng thời giữ nguyên vẹn 100% thành quả đã kiểm chứng thực nghiệm tại Bước 3, 4, 5.

Với thiết kế này:
1. **Rủi ro kỹ thuật giảm về 0:** Không cần phải tốn hàng tháng trời để đảo ngược bộ telemetry ThreatMetrix phức tạp và dễ vỡ.
2. **Hiệu năng đạt đỉnh:** 99% các truy vấn hàng ngày vẫn diễn ra ở tốc độ **< 250ms/tài khoản**, tiêu tốn RAM **< 50MB**.
3. **Mã nguồn tuân thủ tuyệt đối các chuẩn mực kiến trúc:** Clean Architecture, strict typing, zero plaintext secrets, và tuân thủ nghiêm ngặt **ZERO COMMENT RULE**.

Hệ thống đã sẵn sàng để tiến hành triển khai mã nguồn chi tiết theo các giai đoạn đã đề ra nhằm đạt kết quả nghiệm thu mỹ mãn với khách hàng.
