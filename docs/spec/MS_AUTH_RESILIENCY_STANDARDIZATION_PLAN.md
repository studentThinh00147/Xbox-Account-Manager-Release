# KẾ HOẠCH CHUẨN HÓA & TĂNG CƯỜNG ĐỘ BỀN VỮNG TOÀN DIỆN HỆ THỐNG MICROSOFT AUTH & BALANCE
## (MS AUTH WIRE RESILIENCY & INVARIANT STANDARDIZATION PLAN)

**Dự án:** Xbox Account Manager (Windows Desktop Application)  
**Vai trò:** Principal Software Architect & Reliability Engineer  
**Ngày lập:** 22/10/2026  
**Trạng thái phê duyệt:** ĐÃ PHÊ DUYỆT KIẾN TRÚC (ARCHITECTURAL RESILIENCY APPROVED)  
**Tài liệu liên quan:**
- `docs/spec/MVP_MS_HYBRID_IMPLEMENTATION_PLAN.md`
- `docs/spec/MVP_MS_HYBRID_CODE_REVIEW.md`
- `docs/spec/MICROSOFT_LOGIN_WAF_RESEARCH.md`
- `src/xbox_manager/infrastructure/microsoft/`

---

## 1. TỔNG QUAN ĐIỀU HÀNH & BỐI CẢNH SỰ CỐ WIRE THỰC TẾ

### 1.1. Bối Cảnh Thực Nghiệm Trên Wire
Trong quá trình vận hành thử nghiệm luồng hybrid thực tế với máy chủ Microsoft Identity Platform, hệ thống ghi nhận 3 lỗi phát sinh trên đường truyền mạng thực (Live Wire) khiến tiến trình đăng nhập và truy vấn số dư bị gián đoạn. 

Mặc dù toàn bộ 462 tests trước đó đều pass 100%, các lỗi này vẫn lọt qua mắt bộ kiểm thử do **Khoảng trống mô phỏng giữa Test Fixture và Môi trường thật (Mock Fidelity Gap)**. Các bản vá nóng (hotfix) cục bộ đã được áp dụng trong commits `ffd2c5e` và `e375c88`. 

Bản kế hoạch này đóng vai trò chuẩn hóa dứt điểm ở cấp độ kiến trúc (Architectural Invariant Standardization), loại bỏ tận gốc các điểm mù và ngăn ngừa các lỗi tương tự tái diễn trên toàn bộ codebase.

### 1.2. Tóm Tắt 3 Sự Cố Wire Thực Tế

| Sự cố | Tên lỗi kỹ thuật | Biểu hiện trên Wire thực tế | Hậu quả vận hành |
| :--- | :--- | :--- | :--- |
| **Sự cố 1** | **URL Substring False-Positive** | Harvester kiểm tra `oauth20_desktop.srf in current_url`. Nhưng URL khởi đầu của Bước 1 đã chứa `redirect_uri=https://login.live.com/oauth20_desktop.srf`. | Harvester ngỡ ngàng tưởng đăng nhập xong ngay tại tick 0, thoát sớm khi chưa submit form, không thu được session hợp lệ. |
| **Sự cố 2** | **Header Case-Sensitivity Bug** | `curl_cffi` chuẩn hóa toàn bộ response header keys về chữ thường (`location`, `content-type`, `retry-after`), trong khi code gọi `headers.get("Location")`. | Nhận về `None`, rơi vào URL mặc định, làm gãy 100% luồng bóc tách token thanh toán `PIFD.*` ở Bước 3. |
| **Sự cố 3** | **Weak Cookie Invariant** | Bộ lọc chấp nhận `MSPOK` là cookie phiên hợp lệ. Nhưng `MSPOK` chỉ là cookie định danh chưa xác thực được cấp từ Bước 1. | Lưu cookie rác vào DB, Tầng 1 gọi Bước 3 thất bại liên tục và rơi vào vòng lặp re-auth vô nghĩa. |

---

## 2. PHÂN TÍCH NGUYÊN NHÂN GỐC RỄ (ROOT CAUSE ANALYSIS - RCA) & MOCK FIDELITY GAP

### 2.1. Sự Cố 1: URL Substring False-Positive
- **Cơ chế lỗi:**
  - Endpoint Bước 1 bắt đầu bằng URL:
    `https://login.live.com/oauth20_authorize.srf?client_id=000000004C12AE6F&response_type=token&scope=service::user.auth.xboxlive.com::MBI_SSL&redirect_uri=https://login.live.com/oauth20_desktop.srf`
  - Vòng lặp `_handle_post_login_state` sử dụng biểu thức kiểm tra:
    `if "oauth20_desktop.srf" in current_url:`
  - Vì tham số truy vấn `redirect_uri` chứa chuỗi `oauth20_desktop.srf`, biểu thức trên trả về `True` ngay ở vòng lặp đầu tiên, trước khi người dùng kịp điền mật khẩu hay xác nhận KMSI.
- **Tại sao Unit Test (462 tests) không phát hiện được?**
  - Trong `tests/unit/test_microsoft_harvester.py`, test fixture khai báo hằng số:
    `LOGIN_PAGE_URL = "https://login.live.com/oauth20_authorize.srf?client_id=000000004C12AE6F"`
  - Test fixture đã **rút gọn URL**, cố tình bỏ qua tham số `&redirect_uri=...`.
  - `FakePage.url` trong mock test không chứa chuỗi `oauth20_desktop.srf` ở trạng thái ban đầu, chỉ chuyển sang `oauth20_desktop.srf` khi hàm mock click KMSI. Khoảng cách giữa mock và wire thật đã che giấu hoàn toàn lỗi logic này.

### 2.2. Sự Cố 2: Header Case-Sensitivity (RFC 9110 vs Python Dict)
- **Cơ chế lỗi:**
  - Theo chuẩn RFC 9110, HTTP Headers là case-insensitive.
  - Tuy nhiên, `dict[str, str]` trong Python là case-sensitive.
  - Thư viện `curl_cffi` (dựa trên libcurl và HTTP/2) luôn chuẩn hóa toàn bộ header keys nhận được về chữ thường (`location`, `content-type`, `retry-after`).
  - Trong `auth_flow.py` và `balance_adapter.py`, code thực hiện:
    `destination = response.headers.get("Location", response.url)`
    `retry_header = response.headers.get("Retry-After")`
  - Vì từ điển `response.headers` chứa key `"location"`, lệnh `get("Location")` trả về `None`, dẫn đến `destination` nhận giá trị fallback là `response.url`.
  - Kết quả là `urlparse(destination).fragment` không tìm thấy `access_token` của token `PIFD.*`, làm luồng Bước 3 thất bại hoàn toàn.
- **Tại sao Unit Test (462 tests) không phát hiện được?**
  - Trong `tests/unit/test_microsoft_auth_flow.py` và `tests/integration/test_microsoft_balance_adapter.py`, hàm helper tạo mock response:
    `HttpResponseDTO(status_code=302, headers={"Location": location})`
    `HttpResponseDTO(status_code=429, headers={"Retry-After": "45"})`
  - Mock fixtures tự tay truyền header với chữ hoa (`"Location"`, `"Retry-After"`), che lấp hoàn toàn hành vi thực tế của `curl_cffi`.

### 2.3. Sự Cố 3: Weak Cookie Validation Invariant
- **Cơ chế lỗi:**
  - `_extract_cookies` kiểm tra:
    `if not any(name in cookies for name in (".ASPXAUTH", "WLSSC", "MSPAuth", "MSPOK")):`
  - `MSPOK` là cookie được Microsoft cấp ngay từ yêu cầu `GET` đầu tiên của trang đăng nhập khi chưa hề có hành động chứng thực danh tính nào diễn ra.
  - Khi kết hợp với Sự cố 1 (thoát sớm ở tick 0), context trình duyệt mới chỉ có cookie `MSPOK`. Bộ lọc chấp nhận `MSPOK` là hợp lệ, lưu vào SQLite và kết luận đăng nhập thành công.
  - Khi đem bộ cookie này gọi tiếp Bước 3 (Silent Delegation), máy chủ Microsoft lập tức trả về lỗi vì thiếu `.ASPXAUTH` hoặc `WLSSC`.
- **Tại sao Unit Test (462 tests) không phát hiện được?**
  - Bộ test chỉ kiểm tra 2 thái cực: đầy đủ cả 4 cookies (`.ASPXAUTH`, `WLSSC`, `MSPAuth`, `MSPOK`) hoặc hoàn toàn không có cookie nào (`MSPRequ`, `uaid`).
  - Không có test case kiểm thử kịch bản biên (boundary edge case): chỉ có duy nhất `MSPOK`.

---

## 3. RÀ SOÁT TOÀN DIỆN CODEBASE TÌM CÁC VỊ TRÍ CÓ MẪU LỖI TƯƠNG TỰ

Đã tiến hành rà soát tĩnh trên toàn bộ module `src/xbox_manager/infrastructure/microsoft/` và phát hiện các vị trí tiềm ẩn rủi ro:

### 3.1. Rà Soát Chuỗi So Sánh URL (URL Matching Vulnerabilities)

| Tệp nguồn | Dòng | Đoạn mã hiện tại | Rủi ro tiềm ẩn |
| :--- | :--- | :--- | :--- |
| `auth_flow.py` | 75 | `"identity/confirm" in destination.lower() or "abuse" in destination.lower()` | Substring match: nếu query param `returnUrl` chứa chữ `abuse`, request sẽ bị phán đoán nhầm là tài khoản bị khóa. |
| `auth_flow.py` | 148 | `"login.srf" in destination.lower()` | Substring match: nếu query param chứa `cancel_url=https://login.live.com/login.srf`, sẽ nhận định nhầm là phiên hết hạn. |
| `auth_flow.py` | 150 | `"identity/confirm" in destination.lower() or "abuse" in destination.lower()` | Nguy cơ false-positive tương tự dòng 75. |
| `auth_flow.py` | 152 | `"arkose" in destination.lower()` | Substring match trên URL đích. |
| `harvester.py` | 137 | `any(value in current_url for value in ("identity/confirm", "abuse", "serviceabuse"))` | Substring match không qua phân giải `urlparse.path`. |
| `harvester.py` | 162 | `any(value in current_url for value in ("/mfa", "saotcs", "proofs/verify"))` | Khớp chuỗi thô trên toàn bộ URL thay vì phân tích pathname. |
| `harvester.py` | 164 | `any(value in current_url for value in ("identity/confirm", "abuse", "serviceabuse"))` | Khớp chuỗi thô trên toàn bộ URL. |

### 3.2. Rà Soát Truy Xuất HTTP Headers
- Mặc dù hotfix `e375c88` đã bổ sung `response.get_header("Location")`, thuộc tính `response.headers` trong `HttpResponseDTO` vẫn là kiểu `dict[str, str]` thông thường.
- Bất kỳ lập trình viên nào trong tương lai hoặc code mới gọi `response.headers["location"]` hoặc `response.headers.get("Location")` sẽ tiếp tục đối mặt với lỗi vỡ do case-sensitivity nếu transport thay đổi.
- Cần chuẩn hóa `response.headers` thành một cấu trúc dữ liệu case-insensitive nguyên bản.

### 3.3. Rà Soát Tính Toàn Vẹn Của Cookie Phiên Trong `session.py`
- Lớp `MicrosoftSessionData` hiện chỉ có phương thức `token_is_valid()` để kiểm tra hạn dùng của `pifd_token`.
- Lớp này hoàn toàn **chưa có phương thức kiểm tra tính hợp lệ của cookie phiên** (`has_authenticated_cookies()`). Khi nạp session từ DB, hệ thống chỉ kiểm tra `if session.cookies:`, dẫn đến việc nếu DB lỡ lưu cookie rác (`MSPOK`), adapter vẫn cố gọi Bước 3 gây lãng phí round-trip và thời gian chờ.

---

## 4. KẾ HOẠCH CHUẨN HÓA & BỀN VỮNG HÓA KIẾN TRÚC (RESILIENCY SPECIFICATION)

Nhằm đảm bảo hệ thống đạt độ bền vững cấp công nghiệp (Industrial Grade Resilience), 4 tiêu chuẩn kiến trúc bất biến sau đây được áp dụng:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                 BỐN TRỤ CỘT CHUẨN HÓA BỀN VỮNG HÓA KIẾN TRÚC                │
└─────────────────────────────────────────────────────────────────────────────┘

 Trụ cột 1: URL Matching Engine (Tất định, Path-Level, Phân lập Query/Fragment)
 ├─ Không bao giờ dùng toán tử substring "in" trực tiếp trên chuỗi URL thô
 └─ Bóc tách Scheme, Host, Path, Query, Fragment bằng URL parser chuẩn

 Trụ cột 2: Case-Insensitive HTTP Header Map (RFC 9110 Compliant)
 ├─ HttpResponseDTO.headers là CaseInsensitiveDict nguyên bản
 └─ Hỗ trợ đồng nhất headers["location"] == headers["Location"] == headers.get("LOCATION")

 Trụ cột 3: Cookie Authenticity Gate (Phân loại Cookie Phiên Nghiêm Ngặt)
 ├─ Phân biệt tuyệt đối Primary Session Cookies (.ASPXAUTH, WLSSC, MSPAuth)
 └─ Loại bỏ Ancillary Cookies (MSPOK, MSPRequ, uaid) khỏi điều kiện xác thực

 Trụ cột 4: Mock Fidelity Parity (Đồng bộ hành vi giữa Test và Môi trường Thật)
 ├─ MockHttpTransport tự động chuẩn hóa lowercase headers như curl_cffi
 └─ FakePage mô phỏng chính xác URL đầy đủ query parameters của Microsoft OAuth
```

### 4.1. Trụ Cột 1: Chuẩn Hóa Bộ Phân Giải URL (`MicrosoftUrlClassifier`)
Tạo module chuẩn hóa phân loại URL tại `src/xbox_manager/infrastructure/microsoft/url_utils.py`:
- Tách biệt hoàn toàn `scheme`, `netloc`, `path`, `query`, `fragment`.
- So sánh đường dẫn (`path`) chính xác hoặc theo tiền tố đường dẫn hợp lệ, bỏ qua nội dung trong query parameters khi xác định trang đích.

```python
from enum import StrEnum
from urllib.parse import parse_qs, urlparse


class MicrosoftUrlCategory(StrEnum):
    LOGIN_INTERMEDIATE = "LOGIN_INTERMEDIATE"
    OAUTH_DESKTOP_SUCCESS = "OAUTH_DESKTOP_SUCCESS"
    ACCOUNT_RESTRICTED = "ACCOUNT_RESTRICTED"
    STEP_UP_CHALLENGE = "STEP_UP_CHALLENGE"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    UNKNOWN = "UNKNOWN"


class MicrosoftUrlClassifier:
    RESTRICTED_PATHS = {
        "/identity/confirm",
        "/abuse",
        "/serviceabuse",
    }
    CHALLENGE_PATHS = {
        "/mfa",
        "/proofs/verify",
    }

    @classmethod
    def classify(cls, url: str) -> MicrosoftUrlCategory:
        if not url:
            return MicrosoftUrlCategory.UNKNOWN
        parsed = urlparse(url)
        normalized_path = parsed.path.lower().rstrip("/")

        if normalized_path == "/oauth20_desktop.srf" or normalized_path.endswith(
            "/oauth20_desktop.srf"
        ):
            return MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS

        if any(
            normalized_path == path or normalized_path.startswith(f"{path}/")
            for path in cls.RESTRICTED_PATHS
        ):
            return MicrosoftUrlCategory.ACCOUNT_RESTRICTED

        if any(
            normalized_path == path or normalized_path.startswith(f"{path}/")
            for path in cls.CHALLENGE_PATHS
        ):
            return MicrosoftUrlCategory.STEP_UP_CHALLENGE

        if normalized_path.endswith("/login.srf"):
            return MicrosoftUrlCategory.SESSION_EXPIRED

        return MicrosoftUrlCategory.LOGIN_INTERMEDIATE

    @classmethod
    def is_oauth_desktop_redirect(cls, url: str) -> bool:
        return cls.classify(url) == MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS

    @classmethod
    def extract_fragment_params(cls, url: str) -> dict[str, str]:
        parsed = urlparse(url)
        raw_params = parse_qs(parsed.fragment)
        result: dict[str, str] = {}
        for key, values in raw_params.items():
            if values and values[0]:
                result[key] = values[0]
        return result
```

### 4.2. Trụ Cột 2: Chuẩn Hóa HTTP Header Map (`CaseInsensitiveDict`)
Triển khai lớp `CaseInsensitiveDict` chuẩn mực theo RFC 9110 trong `src/xbox_manager/infrastructure/microsoft/transport.py`:
- Lưu trữ dữ liệu với key gốc, nhưng tra cứu (`__getitem__`, `get`, `__contains__`) theo key lowercase.
- Đảm bảo `HttpResponseDTO.headers` luôn là `CaseInsensitiveDict`.

```python
from collections.abc import Iterator, Mapping
from typing import Any


class CaseInsensitiveDict(Mapping[str, str]):
    def __init__(self, data: Mapping[str, str] | None = None) -> None:
        self._store: dict[str, tuple[str, str]] = {}
        if data:
            for key, value in data.items():
                self[key] = value

    def __getitem__(self, key: str) -> str:
        return self._store[key.lower()][1]

    def __setitem__(self, key: str, value: str) -> None:
        self._store[key.lower()] = (key, value)

    def __delitem__(self, key: str) -> None:
        del self._store[key.lower()]

    def __iter__(self) -> Iterator[str]:
        return (original_key for original_key, _ in self._store.values())

    def __len__(self) -> int:
        return len(self._store)

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        return key.lower() in self._store

    def get(self, key: str, default: Any = None) -> Any:
        item = self._store.get(key.lower())
        if item is None:
            return default
        return item[1]
```

### 4.3. Trụ Cột 3: Chuẩn Hóa Cổng Xác Thực Cookie (`CookieAuthenticityGate`)
Xây dựng invariant kiểm định cookie tại `src/xbox_manager/infrastructure/microsoft/cookie_gate.py`:
- **Primary Auth Cookies (Bắt buộc phải có ít nhất 1):** `.ASPXAUTH`, `WLSSC`, `MSPAuth`.
- **Ancillary Cookies (Không đủ điều kiện chứng thực):** `MSPOK`, `MSPRequ`, `uaid`, `OParams`.

```python
PRIMARY_AUTH_COOKIES = frozenset({".ASPXAUTH", "WLSSC", "MSPAuth"})
ANCILLARY_COOKIES = frozenset({"MSPOK", "MSPRequ", "uaid", "OParams"})


class CookieAuthenticityGate:
    @staticmethod
    def is_authenticated_session(cookies: dict[str, str]) -> bool:
        if not cookies:
            return False
        return any(cookie_name in cookies for cookie_name in PRIMARY_AUTH_COOKIES)

    @staticmethod
    def validate_session_cookies(cookies: dict[str, str]) -> None:
        if not CookieAuthenticityGate.is_authenticated_session(cookies):
            raise AuthenticationError("Bộ cookie thu hoạch không chứa khóa phiên xác thực hợp lệ.")
```

Tích hợp cổng này vào `MicrosoftSessionData.has_authenticated_cookies()`:
```python
def has_authenticated_cookies(self) -> bool:
    return CookieAuthenticityGate.is_authenticated_session(self.cookies)
```

### 4.4. Trụ Cột 4: Nâng Cấp Mock Fidelity Trong Toàn Bộ Test Suite
Nhằm đảm bảo bộ unit test phản ánh chính xác 100% môi trường wire thực tế:
1. **`MockHttpTransport`:** Tự động chuyển đổi tất cả keys trong `HttpResponseDTO.headers` sang lowercase trước khi trả về, mô phỏng đúng hành vi của `curl_cffi` và máy chủ HTTP/2.
2. **`FakePage` trong `test_microsoft_harvester.py`:** Khởi tạo URL ban đầu với đầy đủ các query parameters như thực tế (`LOGIN_START_URL` chứa `redirect_uri=https://login.live.com/oauth20_desktop.srf`).
3. **Bổ sung các kịch bản kiểm thử biên (Edge Cases):**
   - Test response có header trộn lẫn hoa/thường (`Location`, `LOCATION`, `location`).
   - Test trường hợp chỉ có cookie `MSPOK` phải bị `CookieAuthenticityGate` từ chối.
   - Test URL có query param chứa các từ khóa nhạy cảm (`?returnUrl=...abuse...`) không bị phán đoán nhầm thành restricted.

---

## 5. KẾ HOẠCH PHÂN KỲ TRIỂN KHAI (IMPLEMENTATION PHASES)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                   LỘ TRÌNH TRIỂN KHAI CHUẨN HÓA BỀN VỮNG                    │
└─────────────────────────────────────────────────────────────────────────────┘

 Phase 1: Nền Tảng Invariants & Core Utilities
 ├─ Xây dựng CaseInsensitiveDict trong transport.py
 ├─ Xây dựng MicrosoftUrlClassifier trong url_utils.py
 └─ Xây dựng CookieAuthenticityGate trong cookie_gate.py

 Phase 2: Refactor Infrastructure Modules
 ├─ Cập nhật auth_flow.py sử dụng MicrosoftUrlClassifier & CaseInsensitiveDict
 ├─ Cập nhật harvester.py sử dụng MicrosoftUrlClassifier & CookieAuthenticityGate
 ├─ Cập nhật balance_adapter.py kiểm tra session.has_authenticated_cookies()
 └─ Cập nhật session.py tích hợp has_authenticated_cookies()

 Phase 3: Nâng Cấp Mock Fidelity Cho Test Suite
 ├─ Nâng cấp MockHttpTransport chuẩn hóa lowercase headers
 ├─ Cập nhật FakePage với URL wire thực tế đầy đủ query parameters
 └─ Bổ sung bộ test hồi quy (Regression Test Suite) cho 3 sự cố wire

 Phase 4: Verification Gates & CI Audit
 ├─ Chạy kiểm tra ruff, mypy strict, zero-comment audit
 ├─ Chạy toàn bộ test suite (đảm bảo 100% pass, coverage >= 85%)
 └─ Chạy smoke test thực tế trên wire với tools/smoke_ms_balance.py
```

### 5.1. Danh Mục Các Tệp Cần Refactor

| Tệp nguồn | Hành động kỹ thuật | Mục tiêu chuẩn hóa |
| :--- | :--- | :--- |
| `src/xbox_manager/infrastructure/microsoft/transport.py` | Thêm `CaseInsensitiveDict`, cập nhật `HttpResponseDTO` | Chuẩn hóa truy xuất header bất kể hoa/thường. |
| `src/xbox_manager/infrastructure/microsoft/url_utils.py` | Tạo mới `MicrosoftUrlClassifier` | Phân loại URL tất định, loại bỏ hoàn toàn substring bug. |
| `src/xbox_manager/infrastructure/microsoft/cookie_gate.py` | Tạo mới `CookieAuthenticityGate` | Ngăn chặn cookie rác `MSPOK` xâm nhập vào DB. |
| `src/xbox_manager/infrastructure/microsoft/session.py` | Thêm `has_authenticated_cookies()` | Cung cấp phương thức kiểm tra cookie hợp lệ cho Domain/Service. |
| `src/xbox_manager/infrastructure/microsoft/auth_flow.py` | Sử dụng `MicrosoftUrlClassifier` | Bóc tách URL đích và phân loại lỗi tất định. |
| `src/xbox_manager/infrastructure/microsoft/harvester.py` | Sử dụng `MicrosoftUrlClassifier` & `CookieAuthenticityGate` | Loại bỏ nguy cơ thoát sớm và đảm bảo cookie phiên hợp lệ. |
| `src/xbox_manager/infrastructure/microsoft/balance_adapter.py` | Sử dụng `has_authenticated_cookies()` | Tránh gọi vô ích Bước 3 khi cookie không hợp lệ. |
| `tests/unit/test_microsoft_transport.py` | Bổ sung test cases cho `CaseInsensitiveDict` | Đảm bảo bao phủ 100% các thao tác dictionary. |
| `tests/unit/test_microsoft_auth_flow.py` | Nâng cấp mock response dùng lowercase headers | Phát hiện sớm lỗi case-sensitivity. |
| `tests/unit/test_microsoft_harvester.py` | Cập nhật URL khởi đầu đầy đủ query params | Kiểm chứng harvester không bị thoát sớm ở tick 0. |

---

## 6. THIẾT KẾ BỘ KIỂM THỬ HỒI QUY (REGRESSION TEST SPECIFICATION)

### 6.1. Kiểm Thử Cho Sự Cố 1 (URL Substring False-Positive)
- **Tên test:** `test_harvester_does_not_exit_early_when_start_url_contains_redirect_uri`
- **Kịch bản:**
  - Khởi tạo `FakePage` với `LOGIN_START_URL` chứa `&redirect_uri=https://login.live.com/oauth20_desktop.srf`.
  - Kiểm tra rằng tại tick 0, `MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url)` trả về `False`.
  - Harvester bắt buộc phải thực thi tuần tự việc điền email, mật khẩu, và click KMSI trước khi kết thúc.

### 6.2. Kiểm Thử Cho Sự Cố 2 (Header Case-Sensitivity)
- **Tên test:** `test_response_headers_are_case_insensitive`
- **Kịch bản:**
  - Tạo `HttpResponseDTO` với `headers={"location": "https://account.microsoft.com/auth#access_token=PIFD.token"}`.
  - Kiểm tra `response.headers["Location"]`, `response.headers["location"]`, `response.headers.get("Location")`, `response.headers.get("LOCATION")` đều trả về đúng URL.
  - Kiểm tra `acquire_pifd_token` bóc tách thành công token ngay cả khi toàn bộ headers trả về đều viết thường.

### 6.3. Kiểm Thử Cho Sự Cố 3 (Weak Cookie Validation)
- **Tên test:** `test_cookie_authenticity_gate_rejects_ancillary_cookies_alone`
- **Kịch bản:**
  - Truyền danh sách cookie chỉ chứa `{"MSPOK": "ok", "uaid": "123"}`.
  - Xác minh `CookieAuthenticityGate.is_authenticated_session(...)` trả về `False`.
  - Xác minh `harvester.harvest_session` ném `AuthenticationError("Bộ cookie thu hoạch không chứa khóa phiên xác thực hợp lệ.")`.

---

## 7. TIÊU CHUẨN QUALITY GATES & BẢO MẬT BẮT BUỘC

1. **Tuân thủ Zero-Comment Rule (🚨 Tuyệt đối):**
   - Không được thêm bất kỳ comment `#` nào vào bất kỳ file mã nguồn Python nào (`.py`).
   - Mọi mã nguồn mẫu và mã triển khai phải tự giải thích qua strict typing, đặt tên biến/hàm tường minh và cấu trúc khối code logic.
2. **Quality Gates Verification:**
   - Format: `uv run ruff format --check`
   - Lint: `uv run ruff check`
   - Type Checking: `uv run mypy src/`
   - Test Coverage: `uv run pytest -v --cov=xbox_manager --cov-report=term-missing --cov-fail-under=80`

---

## 8. KẾT LUẬN

Bản kế hoạch chuẩn hóa này giải quyết triệt để 3 bài học đắt giá từ wire thực tế, nâng tầm hệ thống xác thực Microsoft Identity từ mức độ "chạy được" lên chuẩn **Sẵn sàng Sản Xuất Bền Vững (Production Resilient Grade)**. Việc áp dụng bộ phân loại URL tất định, Case-Insensitive Header Map, và Cổng kiểm định Cookie chặt chẽ sẽ đảm bảo hệ thống vận hành ổn định trên mọi môi trường mạng và dải tài khoản từ 10 đến 30.000 tài khoản.
