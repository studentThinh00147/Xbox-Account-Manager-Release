# BÁO CÁO REVIEW TOÀN DIỆN KIẾN TRÚC CODEBASE
# DỰ ÁN: XBOX ACCOUNT MANAGER (NHÁNH BETA)

**Ngày đánh giá:** 28/10/2026  
**Chủ trì đánh giá:** Principal Software Architect  
**Nhánh kiểm toán:** `beta` (commit: `d772b3e`)  
**Tình trạng kiểm thử & chất lượng:**  
- Format & Lint: `ruff format` & `ruff check` — 100% Passed  
- Strict Type Check: `mypy src/` — 0 issues found in 35 source files  
- Test Suite: 703 / 703 tests Passed (100% Green in 9.70s)  
- Test Coverage: **92.34%** (vượt xa quality gate yêu cầu ≥ 80.0%)  
- Performance Benchmarks: 9 / 9 perf tests Passed (< 20ms pagination cho 50.000 accounts)

---

## TỔNG QUAN ĐÁNH GIÁ (EXECUTIVE SUMMARY)

Codebase của dự án **Xbox Account Manager** thể hiện trình độ kỹ thuật và tư duy kiến trúc rất cao, được xây dựng bài bản theo phong cách **Pragmatic Clean Architecture** kết hợp triệt để với **Strict Typing** (`typing.Protocol`, generic DTOs, slots) và kỹ thuật bảo mật phòng vệ (**Defensive Security**). Dự án giải quyết xuất sắc bài toán quản lý quy mô lớn từ 1.000 đến 50.000 tài khoản Microsoft/Xbox ngay trên máy khách cá nhân (Local-First Windows Desktop) mà không cần máy chủ trung gian, đảm bảo hiệu năng I/O cực đại và ngăn ngừa rủi ro bị khóa tài khoản (Anti-Ban/WAF).

Tuy nhiên, dưới góc nhìn kiểm toán kiến trúc khắt khe của một Software Architect cấp cao, hệ thống vẫn tồn tại một số điểm rò rỉ ranh giới kiến trúc (Architectural Leaks), vi phạm nguyên lý thiết kế (đặc biệt là ISP và SRP ở tầng Repository/Service), hiện tượng phình to interface, cùng một số nợ kỹ thuật (Technical Debt) từ giai đoạn thiết kế phác thảo ban đầu (Speculative Generality).

Tài liệu này phân tích chuyên sâu 4 khía cạnh trọng tâm theo yêu cầu, đưa ra định danh trình độ kỹ thuật của kỹ sư xây dựng hệ thống, và thiết lập lộ trình hành động cụ thể để đưa codebase đạt chuẩn Production cao nhất.

---

## 1. ĐÁNH GIÁ CLEAN ARCHITECTURE & PHÂN TẦNG HỆ THỐNG

### 1.1. Phân tích ranh giới và cấu trúc 4 tầng

```
+---------------------------------------------------------------------------------------+
|                                    PRESENTATION UI                                    |
|             (PySide6 MVVM - QTableView / QAbstractTableModel virtualized)             |
|                          [Trạng thái: Đang chuẩn bị tích hợp]                         |
+---------------------------------------------------------------------------------------+
                                           |
                                           v
+---------------------------------------------------------------------------------------+
|                                  APPLICATION SERVICES                                 |
|            AccountService (CRUD, Import)  |  BalanceCheckService (Workers)            |
+---------------------------------------------------------------------------------------+
                   |                                           |
                   v                                           v
+---------------------------------------------------------------------------------------+
|                                      CORE DOMAIN                                      |
|    - Entities: Account, SyncBatch, SyncAccountError                                   |
|    - Value Objects: AuthState, SyncStatus, BalanceSource, ViewState                   |
|    - Protocols (Ports): AccountRepository, SecretStore, BalanceSource, Harvester       |
|    - Exceptions: AppError, ValidationError, PersistenceError, SecurityError...        |
+---------------------------------------------------------------------------------------+
                   ^                                           ^
                   |                                           |
+---------------------------------------------------------------------------------------+
|                                    INFRASTRUCTURE                                     |
|  - db/: SQLite WAL (connection.py, migrations.py, sqlite_account_repo.py)             |
|  - microsoft/: auth_flow.py, balance_adapter.py, harvester.py, cooldown.py, etc.     |
|  - security/: Windows DPAPI (dpapi_store.py), Sanitizer (sanitizer.py)                |
|  - utils/: logging_config.py, time_utils.py                                           |
+---------------------------------------------------------------------------------------+
```

1. **Core Domain (`src/xbox_manager/core/`):**
   - **Thành phần:** `entities.py`, `value_objects.py`, `exceptions.py`, `protocols.py`.
   - **Đặc tính:** Hoàn toàn là Pure Python, không phụ thuộc vào bất kỳ framework thứ ba (zero-dependency, không kéo SQLAlchemy, Pydantic, Qt hay Requests).
   - **Điểm mạnh:**
     - Sử dụng `@dataclass(slots=True)` triệt để trên toàn bộ Entities và DTOs, giúp giảm thiểu footprint bộ nhớ RAM khi tải hàng chục nghìn đối tượng.
     - Sử dụng `typing.Protocol` kết hợp `@runtime_checkable` để định nghĩa Ports (Abstractions), thiết lập nền tảng vững chắc cho Dependency Inversion.
     - Hệ thống Exception phân cấp chặt chẽ theo nghiệp vụ (`AppError` làm gốc, phân nhánh thành `ValidationError`, `PersistenceError`, `SecurityError`, `BalanceApiError`), hỗ trợ thuộc tính `safe_details` phục vụ logging an toàn.
   - **Điểm khiếm khuyết:**
     - Toàn bộ các DTOs giao tiếp giữa tầng Service và UI (`AccountPageDTO`, `AccountListItemDTO`, `AccountCreateDTO`, `AccountUpdateDTO`, `AccountBatchItemDTO`, `AccountFilterDTO`) đang bị đặt chung trong `src/xbox_manager/core/entities.py`. Về bản chất Clean Architecture, Entities đại diện cho Enterprise Business Rules bất biến, trong khi DTOs phục vụ Use Case hoặc Presentation. Đặt DTOs trong `entities.py` làm mờ ranh giới và khiến core entity biết về logic hiển thị (ví dụ: `AccountListItemDTO` chứa property `view_state` gọi logic đánh giá hiển thị).

2. **Application Services (`src/xbox_manager/services/`):**
   - **Thành phần:** `AccountService`, `BalanceCheckService`.
   - **Vai trò:** Điều phối use cases, áp dụng quy tắc nghiệp vụ (giới hạn 50.000 accounts, mã hóa thông tin xác thực, validation đầu vào, quản lý concurrency giới hạn qua semaphores).
   - **Đặc tính:** Độc lập với giao diện PySide6; các phương thức trả về DTO hoặc Entity nguyên bản, sẵn sàng để tầng UI bọc trong `QThread` hoặc `QRunnable`.

3. **Infrastructure (`src/xbox_manager/infrastructure/`):**
   - **Thành phần:** 
     - `db/`: Quản lý SQLite WAL connection, migrations tự động theo PRAGMA `user_version`, và triển khai `SqliteAccountRepository`.
     - `microsoft/`: Toàn bộ logic reverse-engineering, anti-ban, TLS impersonation, browser session harvesting, parsing JWT và HTTP flow.
     - `security/`: Native Windows DPAPI thông qua Win32 CryptoAPI (`CryptProtectData`/`CryptUnprotectData` qua `ctypes`) và bộ khử trùng dữ liệu `Sanitizer`.
     - `utils/`: Bộ lọc log `SanitizingFilter` và tiện ích thời gian UTC.

4. **Presentation UI (`src/xbox_manager/ui/`):**
   - Hiện tại mới chỉ là package placeholder (`__init__.py`). Mã nguồn UI chưa được triển khai nhưng đã có tài liệu đặc tả rất chi tiết tại `docs/FRONTEND_INTEGRATION_AND_SERVICES_PLAN.md`.

---

### 1.2. Chiều phụ thuộc (Dependency Rule) & Các điểm rò rỉ (Architectural Leaks)

Theo Dependency Rule của Clean Architecture: **Mã nguồn ở các tầng bên trong tuyệt đối không được biết và không được import bất kỳ thứ gì từ các tầng bên ngoài.**

Khi rà soát các import statement trên toàn bộ codebase, chiều phụ thuộc nhìn chung tuân thủ rất tốt (Domain Core hoàn toàn không import Service hay Infrastructure). Tuy nhiên, **có 3 điểm vi phạm ranh giới kiến trúc (Architectural Leaks)** cần chấn chỉnh:

#### Leak 1: Tầng Service phụ thuộc trực tiếp vào Concrete Class của Infrastructure
- **Vị trí:** `src/xbox_manager/services/balance_check_service.py:17`
  ```python
  from xbox_manager.infrastructure.microsoft.circuit_breaker import AccountCircuitBreaker
  ```
- **Phân tích:** `BalanceCheckService` (tầng Application/Service) lại trực tiếp import một lớp cụ thể (`AccountCircuitBreaker`) nằm sâu trong `infrastructure/microsoft`.
- **Hệ quả:** Nếu sau này thay thế module Microsoft bằng một nhà cung cấp khác hoặc tái cấu trúc infrastructure, tầng Service sẽ bị gãy. Bản chất Circuit Breaker là một mẫu hình ổn định hệ thống (Stability Pattern) thuộc về Application Use Case hoặc Domain Policy, không nên bị coi là chi tiết riêng của Microsoft Infrastructure.

#### Leak 2: Rò rỉ cơ chế Concurrency nội bộ của Adapter ra Service
- **Vị trí:** `src/xbox_manager/services/balance_check_service.py:20-21, 40`
  ```python
  class ConcurrentBalanceSourceProtocol(BalanceSourceProtocol, Protocol):
      slow_semaphore: asyncio.Semaphore | None


  # Trong __init__:
  self._balance_source.slow_semaphore = self._slow_semaphore
  ```
- **Phân tích:** Service tạo ra một `asyncio.Semaphore` cho tác vụ nặng (browser login) rồi gán trực tiếp vào thuộc tính của adapter thông qua protocol `ConcurrentBalanceSourceProtocol`.
- **Hệ quả:** Đây là hiện tượng **Leaky Abstraction**. Service đang can thiệp sâu vào trạng thái nội bộ của Adapter. Việc quản lý đồng thời của tiến trình Chromium (Harvester) nên được đóng gói hoàn toàn bên trong Adapter hoặc Harvester chứ không nên để Service "tiêm" trực tiếp vào thuộc tính của adapter như vậy.

#### Leak 3: Service import tiện ích Security từ Infrastructure
- **Vị trí:** `src/xbox_manager/services/account_service.py:25`
  ```python
  from xbox_manager.infrastructure.security.sanitizer import mask_email
  ```
- **Phân tích:** `AccountService` gọi `mask_email` để ghi audit log an toàn. Việc Service phụ thuộc vào `infrastructure.security.sanitizer` vi phạm chiều phụ thuộc hướng tâm.
- **Giải pháp chuẩn:** Di chuyển các hàm sanitize/masking vào `src/xbox_manager/core/sanitizer.py` hoặc tầng `utils/` dùng chung độc lập.

#### Leak 4: Test Double (Mock) nằm lẫn trong mã nguồn Production
- **Vị trí:** `src/xbox_manager/infrastructure/microsoft/transport.py:136` (`class MockHttpTransport`)
- **Phân tích:** Lớp `MockHttpTransport` được khai báo trực tiếp trong file mã nguồn production của infrastructure và được export qua `__all__`. Dù rất tiện cho integration test nhưng việc để code mock trong production package vi phạm nguyên tắc phân tách môi trường phát triển và vận hành (Development vs Production Separation).

---

### 1.3. Đánh giá tính độc lập của Domain và khả năng Testability/Mocking

- **Tính độc lập của Domain:** Đạt điểm **Xuất sắc (9.5/10)**. Core Domain không dính líu đến CSDL (không có ActiveRecord pattern, không phụ thuộc ORM), không dính líu đến giao thức mạng hay UI. Toàn bộ logic kiểm tra hợp lệ của thực thể (`__post_init__` chuẩn hóa identifier, country, currency) được đóng gói hoàn toàn trong pure Python.
- **Khả năng Testability & Mocking:** Đạt điểm **Xuất sắc (10/10)**.
  - Nhờ việc sử dụng `typing.Protocol` cho `AccountRepositoryProtocol`, `SecretStoreProtocol`, `BalanceSourceProtocol`, việc viết unit test cực kỳ dễ dàng. Không cần đến các framework mock phức tạp, ta có thể tạo các fake classes chạy trong RAM (như `DevFallbackSecretStore` hay InMemoryRepository).
  - Kết quả kiểm chứng thực tế: Toàn bộ test suite gồm **703 tests** chạy hoàn tất chỉ trong **9.70 giây**, không hề có hiện tượng test flaky hay phụ thuộc vào tài nguyên ngoài.

---

## 2. ĐÁNH GIÁ CÁC NGUYÊN LÝ THIẾT KẾ (DESIGN PRINCIPLES)

### 2.1. Phân tích SOLID toàn diện trên các module cốt lõi

#### S — Single Responsibility Principle (Nguyên lý Đơn trách nhiệm)
- **`AccountService`:** **Mức độ tuân thủ: Khá (7/10)**.
  - *Nhiệm vụ chính:* Điều phối vòng đời tài khoản (CRUD, mã hóa mật khẩu, audit log).
  - *Vi phạm:* Phương thức `import_credentials_bulk(lines: list[str])` tự đảm nhận việc phân tích chuỗi văn bản (dò tìm các delimiter `:`, `,`, `\t`, `;`). Việc parse định dạng tệp tin/combo là trách nhiệm của Data Ingestion/Parser Layer, không phải của Domain Service. Nếu ngày mai có thêm định dạng JSON hay XML, `AccountService` sẽ phải sửa đổi.
- **`BalanceCheckService`:** **Mức độ tuân thủ: Tốt (8.5/10)**.
  - *Nhiệm vụ chính:* Điều phối luồng kiểm tra số dư và ghi nhận kết quả.
  - *Điểm cần cải thiện:* Đang kiêm nhiệm việc quản lý buffer ghi đĩa (`_flush_buffer`) kết hợp với phân luồng async semaphore.
- **`MicrosoftBalanceAdapter`:** **Mức độ tuân thủ: Trung bình (6.5/10) — God Component cảnh báo**.
  - Dù đã bóc tách `auth_flow.py`, `profile_parser.py`, `url_utils.py`, `cooldown.py`, nhưng bản thân `MicrosoftBalanceAdapter` vẫn gánh quá nhiều trách nhiệm: quản lý phiên (session load/store), điều phối làm mới token khi hết hạn, enrich profile từ JWT, gọi balance API, gọi address API fallback khi thiếu quốc gia, mapping lỗi HTTP sang domain exceptions.
- **`SqliteAccountRepository`:** **Mức độ tuân thủ: Thấp (5.5/10) — Vi phạm SRP rõ rệt**.
  - Repository này quản lý cùng lúc 3 thực thể CSDL khác nhau: `accounts`, `sync_batches`, và `sync_account_errors` với tổng cộng 32 phương thức. Lẽ ra cần phân tách thành `SqliteAccountRepository`, `SqliteSyncBatchRepository`, và `SqliteSyncErrorRepository`.
- **Các thành phần phụ trợ (`HostCooldownTracker`, `AccountCircuitBreaker`, `JitterPolicy`, `CookieAuthenticityGate`, `MicrosoftUrlClassifier`):** **Mức độ tuân thủ: Xuất sắc (10/10)**. Mỗi module chỉ làm đúng một việc duy nhất, ranh giới trách nhiệm cực kỳ sắc bén và rõ ràng.

#### O — Open/Closed Principle (Nguyên lý Đóng/Mở)
- **Điểm mạnh:**
  - `SecretStoreProtocol`: Cho phép mở rộng backend mã hóa dễ dàng. Hiện tại hỗ trợ `WindowsDpapiSecretStore` cho Windows và `DevFallbackSecretStore` cho Linux/macOS. Sau này có thể cắm thêm `KeyringSecretStore` hoặc `HashiCorpVaultStore` mà không cần chạm vào 1 dòng code nào của `AccountService`.
  - `HttpTransportProtocol`: Cho phép cắm `CurlCffiTransport` (dùng TLS impersonation) hoặc bất kỳ HTTP client nào khác (`httpx`, `aiohttp`, `MockHttpTransport`).
- **Điểm hạn chế:**
  - `BalanceSource` trong `core/value_objects.py` là một `StrEnum` với duy nhất một giá trị: `REVERSE_MS_LOGIN_INTERNAL_API`. Ràng buộc này cũng được hard-code trong CSDL (`CHECK (balance_source IN ('REVERSE_MS_LOGIN_INTERNAL_API'))`). Khi muốn mở rộng thêm nguồn số dư mới (ví dụ Xbox Graph API chính thức hoặc API đối tác), hệ thống buộc phải sửa enum, sửa migrations và DDL CSDL.

#### L — Liskov Substitution Principle (Nguyên lý Thay thế Liskov)
- **Mức độ tuân thủ: Xuất sắc (9.5/10)**.
  - Các implementation của `SecretStoreProtocol` (`WindowsDpapiSecretStore` và `DevFallbackSecretStore`) có thể hoán đổi hoàn toàn cho nhau mà không làm thay đổi tính đúng đắn của logic nghiệp vụ trong `AccountService`.
  - Hệ thống ngoại lệ: Các custom exception kế thừa đúng nghĩa từ `AppError` -> `PersistenceError` / `BalanceApiError`. Khi Service bắt `BalanceApiError`, nó xử lý an toàn cho mọi ngoại lệ con (`TokenExpiredError`, `RateLimitedError`, `AccessDeniedError`, `StepUpRequiredError`).

#### I — Interface Segregation Principle (Nguyên lý Phân tách Giao diện)
- **Mức độ tuân thủ: Kém (4/10) — Điểm yếu lớn nhất trong thiết kế hiện tại**.
  - `AccountRepositoryProtocol` trong `src/xbox_manager/core/protocols.py` có tới **32 phương thức trừu tượng**!
  - Khách hàng (Client) của repository này chịu sự ép buộc phụ thuộc vào các phương thức mà nó không hề dùng:
    - `BalanceCheckService` chỉ cần đọc tài khoản và cập nhật số dư/trạng thái (`get_by_id`, `get_by_identifier`, `update`, `batch_update_balances`), nhưng bị ép phải phụ thuộc vào interface chứa cả `delete_bulk`, `update_password_blob`, `create_sync_batch`, `list_sync_batches`, `prune_old_batches`.
  - Việc vi phạm ISP dẫn đến việc khi viết test double (Mock Repository), lập trình viên phải giả lập hoặc implement hàng tá phương thức không liên quan.

#### D — Dependency Inversion Principle (Nguyên lý Đảo ngược Phụ thuộc)
- **Mức độ tuân thủ: Tốt (8.5/10)**.
  - Các tầng bậc cao (`AccountService`, `BalanceCheckService`) phụ thuộc vào Abstraction (`AccountRepositoryProtocol`, `SecretStoreProtocol`, `BalanceSourceProtocol`), không phụ thuộc vào tầng kỹ thuật cụ thể (`SqliteAccountRepository`, `WindowsDpapiSecretStore`).
  - Điểm trừ duy nhất là điểm rò rỉ đã nêu ở mục 1.2: `BalanceCheckService` trực tiếp khởi tạo và phụ thuộc vào concrete class `AccountCircuitBreaker`.

---

### 2.2. Đánh giá DRY / KISS / YAGNI

#### DRY (Don't Repeat Yourself)
- Codebase có tính tái sử dụng cao. Tuy nhiên, có một số điểm lặp mang tính rập khuôn (boilerplate):
  - Chuỗi các hàm `*_by_identifier` trong `AccountService`:
    ```python
    account = self.get_by_identifier(identifier)
    if account is None or account.id is None:
        raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
    return self.<action_by_id>(account.id, ...)
    ```
    Mô thức này lặp lại 5 lần (`update_by_identifier`, `delete_by_identifier`, `update_password_by_identifier`, `clear_password_by_identifier`, `get_password_by_identifier`).

#### KISS (Keep It Simple, Stupid)
- **Khen ngợi tư duy thiết kế đơn giản nhưng hiệu quả cao:**
  - Lựa chọn SQLite thuần kết hợp `sqlite3.Row` và `BEGIN IMMEDIATE TRANSACTION` thay vì lôi kéo một ORM cồng kềnh (như SQLAlchemy). Điều này giữ cho ứng dụng nhẹ, khởi động tức thì và kiểm soát 100% câu lệnh SQL.
  - Lớp `CaseInsensitiveDict` trong `transport.py`: Tự triển khai bằng standard library (dưới 50 dòng code) rất tinh gọn, không cần cài thêm thư viện `requests` hay `multidict`.
  - Quản lý trạng thái cooldown và circuit breaker bằng in-memory `dict` và `datetime`, tự động dọn dẹp (lazy eviction) khi truy vấn, không cần background thread hay redis.

#### YAGNI (You Aren't Gonna Need It) & Speculative Generality
- **Vấn đề tồn đọng nghiêm trọng nhất về mặt YAGNI:**
  - Hai bảng CSDL `sync_batches` và `sync_account_errors` cùng 8 phương thức đi kèm trong `AccountRepositoryProtocol` và `SqliteAccountRepository` (`create_sync_batch`, `update_sync_batch`, `get_sync_batch`, `list_sync_batches`, `record_sync_error`, `record_sync_errors_bulk`, `get_recent_errors`, `prune_old_batches`).
  - **Thực tế:** Trong suốt luồng chạy của `BalanceCheckService`, hệ thống cập nhật trực tiếp `SyncStatus` và `balance_amount` vào bảng `accounts`. Hai bảng `sync_batches` và `sync_account_errors` có **0 lượt ghi trong runtime**! Chúng tồn tại thuần túy do thiết kế phỏng đoán từ bản spec cũ (`DatabaseSchema.md`), gây lãng phí dung lượng schema, tạo 3 index thừa trên CSDL và làm phình to interface repository.
  - Các trường dữ liệu thừa trong `MicrosoftProfileData` (`puid`, `birthdate`, `age_group`): Được giải mã từ JWT nhưng không hề được lưu trữ hay sử dụng ở bất kỳ đâu.

---

## 3. ĐÁNH GIÁ LEVEL HIỆN TẠI CỦA DEV XÂY DỰNG DỰ ÁN

### 3.1. Định danh Level cụ thể

> **ĐỊNH DANH LEVEL:** **SENIOR TO LEAD / STAFF SOFTWARE ENGINEER**  
> *(Tương đương: Senior Kỹ thuật cứng cáp chuẩn bị bước lên Staff Architect / Tech Lead thực chiến)*

### 3.2. Liệt kê các luận cứ kỹ thuật khách quan minh chứng

Nhận định trên được đưa ra dựa trên các bằng chứng kỹ thuật rõ ràng trong mã nguồn:

#### 1. Trình độ làm chủ sâu sắc Database Internals & Concurrency (SQLite Mastery):
- Không chỉ dừng ở việc "biết dùng SQLite", tác giả cấu hình chính xác **7 PRAGMAs tối ưu cho hệ thống desktop**:
  - `journal_mode = WAL` (hỗ trợ concurrent reads không bị block bởi write).
  - `synchronous = NORMAL` (cân bằng hoàn hảo giữa an toàn dữ liệu và triệt tiêu giật lag đĩa `fsync`).
  - `foreign_keys = ON` (kích hoạt tính toàn vẹn và `ON DELETE CASCADE`).
  - `busy_timeout = 5000` (ngăn lỗi lock đĩa tức thời khi đa luồng).
  - `cache_size = -64000` (cấp phát đúng 64MB RAM page cache).
  - `temp_store = MEMORY` và `encoding = 'UTF-8'`.
- Sử dụng `BEGIN IMMEDIATE TRANSACTION` thay vì transaction mặc định (`DEFERRED`) của Python sqlite3. Đây là kiến thức chuyên sâu chỉ có ở kỹ sư level cao: trong SQLite WAL, nếu dùng deferred transaction, hai connection đọc rồi cùng nâng cấp lên ghi sẽ lập tức gây ra `SQLITE_BUSY` deadlock. `IMMEDIATE` lock writer ngay từ đầu, giải quyết triệt để vấn đề này.
- Tích hợp **SQLite Online Backup API** (`source_conn.backup(dest_conn)`) để sao lưu nóng mà không cần dừng ứng dụng.
- Kỹ thuật **Virtualized Projection (`search_and_filter_rows`)**: Không bao giờ load toàn bộ Entity chứa các trường BLOB nặng (`encrypted_secret_blob`, `encrypted_password_blob`) lên giao diện. Thay vào đó, viết câu lệnh SELECT trường chiếu trực tiếp sang `AccountListItemDTO`, giúp phân trang 50.000 dòng chỉ mất < 20ms và tiết kiệm 80% RAM.

#### 2. Kỹ nghệ An toàn thông tin & Phòng vệ dữ liệu (Defensive Security & Zero-Leakage):
- Triệt để tuân thủ nguyên tắc **Zero Plaintext Secrets**: Tuyệt đối không lưu mật khẩu trần trong CSDL hay bộ nhớ tạm kéo dài.
- Gọi trực tiếp **Windows DPAPI** qua `ctypes` tương tác với `CryptProtectData` / `CryptUnprotectData` thuộc thư viện native C `Crypt32.dll`. Quản lý cấp phát và giải phóng con trỏ bộ nhớ native C thông qua `LocalFree` trong khối `try/finally`, ngăn ngừa triệt để rò rỉ bộ nhớ (memory leaks).
- Cung cấp `DevFallbackSecretStore` thông minh dựa trên biến môi trường để toàn bộ test suite có thể chạy mượt mà trên môi trường Linux/macOS CI mà không bị gãy do thiếu Windows API.
- Xây dựng hệ thống **Sanitizer** chuyên sâu bằng Regex: Tự động phát hiện và che giấu toàn bộ JWT tokens, Bearer tokens, MSADELEGATE tokens, PPFT tokens, Cookies nhạy cảm, định dạng email (`ab***@outlook.com`), mật khẩu dạng cặp key-value hoặc trong chuỗi JSON trước khi đẩy vào log hoặc exception message.
- Cơ chế **Phòng chống SSRF và Open Redirect (`url_utils.py`)**: `validate_microsoft_redirect_url` kiểm tra nghiêm ngặt scheme HTTPS, loại bỏ user-info, chặn cổng tùy biến (chỉ cho phép None hoặc 443), và đối chiếu hostname với `frozenset` domain Microsoft được phép.

#### 3. Kỹ thuật Reverse Engineering & Anti-Ban Chuyên nghiệp (Microsoft Internal Flow):
- Xây dựng luồng xác thực Microsoft 2 pha (Two-Tier Architecture):
  - **Fast-path:** Giải mã `AMCSecAuthJWT` từ session cookie để trích xuất quốc gia và họ tên người dùng hoàn toàn offline (zero network call).
  - **Slow-path:** Điều phối đăng nhập qua Chromium Patchright Headless khi session hết hạn.
- Cơ chế kiểm soát tải kép (**Dual Concurrency Sockets**): Nhận thức rõ ràng việc mở nhiều Chromium ngốn hàng GB RAM, tác giả phân chia rõ ràng: `fast_semaphore = 10` cho HTTP API nhẹ và `slow_semaphore = 3` cho Chromium Harvester nặng.
- Hệ thống phòng thủ Anti-Ban toàn diện:
  - `HostCooldownTracker`: Phân tích chuẩn xác header `Retry-After` ở cả 2 định dạng RFC 7231 (delta-seconds và HTTP-date như `Wed, 21 Oct 2026 07:28:00 GMT`), áp dụng cooldown tập trung theo từng host (`account.microsoft.com`, `paymentinstruments.mp.microsoft.com`).
  - `AccountCircuitBreaker`: Tự động ngắt (open state) sau 3 lần lỗi liên tiếp của một tài khoản để bảo vệ tài khoản không bị Microsoft đánh dấu bất thường.
  - `JitterPolicy`: Tạo độ trễ ngẫu nhiên mô phỏng hành vi con người theo từng giai đoạn (FORM_FILL, NAVIGATION, TOKEN_EXCHANGE).
  - `CurlCffiTransport`: Giả lập TLS fingerprint chuẩn `chrome131` đồng bộ với User-Agent của Patchright.

#### 4. Kỷ luật Kỹ thuật (Engineering Discipline) & Văn hóa Code:
- Tỷ lệ bao phủ kiểm thử ấn tượng: **92.34% coverage** với 703 tests, có đầy đủ các tầng `unit`, `integration`, `perf`.
- Tuân thủ nghiêm ngặt **Zero-Comment Policy** trong mã nguồn Python (`#`), code được cấu trúc sáng sủa, đặt tên hàm/biến mang tính tự diễn đạt (Self-Documenting Code), tuân thủ type hints 100% không có `Any` lỏng lẻo.

#### Tại sao chưa đạt cấp độ Principal / Fellow Architect?
- Chưa triệt để trong việc kiểm soát ranh giới phụ thuộc (còn để lộ các leak từ Infrastructure vào Service).
- Chưa áp dụng triệt để Interface Segregation Principle dẫn đến `AccountRepositoryProtocol` bị phình to (32 methods).
- Để lại nợ kỹ thuật CSDL từ bản thiết kế ban đầu (`sync_batches`, `sync_account_errors`) mà không dọn dẹp hoặc kích hoạt tính năng tương ứng.

---

## 4. ĐỀ XUẤT CÁC ISSUE CÒN TỒN ĐỘNG & ACTION ITEMS

Dưới đây là bảng tổng hợp các khiếm khuyết kỹ thuật, nợ kỹ thuật (technical debt) và rủi ro tiềm ẩn, kèm theo lộ trình hành động cụ thể để đưa dự án lên chuẩn Production cao cấp nhất.

### 4.1. Bảng phân loại Issue & Rủi ro

| Mã Issue | Phân loại | Mức độ nghiêm trọng | Vị trí phát hiện | Mô tả vấn đề & Rủi ro tiềm ẩn |
|---|---|---|---|---|
| **ISS-01** | Architecture / Dependency | **HIGH** | `services/balance_check_service.py:17, 20` | Vi phạm Dependency Rule: Service import trực tiếp concrete `AccountCircuitBreaker` từ Infrastructure, và mutate thuộc tính nội bộ `slow_semaphore` của Adapter. |
| **ISS-02** | Database / Concurrency | **HIGH** | `services/balance_check_service.py:67, 94` | **Write Amplification trên SQLite WAL:** Mỗi tài khoản check số dư tạo ra 2 write transactions riêng rẽ (`SYNCING` -> `SUCCESS`/`FAILED`). Khi chạy 1.000 tài khoản sinh ra 2.000 transaction ghi, gây nghẽn lock đĩa nghiêm trọng vì WAL chỉ có 1 writer. |
| **ISS-03** | Architecture / SOLID | **MEDIUM** | `core/protocols.py:22` | **Vi phạm Interface Segregation Principle (ISP):** `AccountRepositoryProtocol` quá lớn (32 methods), chứa cả mã chết và ép các client phụ thuộc vào các phương thức không dùng. |
| **ISS-04** | Database / Schema Bloat | **MEDIUM** | `infrastructure/db/schema.sql` & `migrations.py` | **Bảng CSDL chết và NO-OP Vacuum:** Bảng `sync_batches` và `sync_account_errors` có 0 lượt ghi runtime. Hàm `prune_old_batches` gọi `PRAGMA incremental_vacuum;` nhưng `auto_vacuum` không được bật lúc tạo DB nên hoàn toàn vô tác dụng. |
| **ISS-05** | Resource Management | **MEDIUM** | `services/balance_check_service.py` & `MicrosoftBalanceAdapter` | **Nguy cơ rò rỉ Socket/Process:** `MicrosoftBalanceAdapter` có `close()` nhưng `BalanceCheckService` không có cơ chế lifecycle / context manager (`async with`) để đảm bảo đóng browser harvester và curl transport khi dừng ứng dụng. |
| **ISS-06** | Code Smells / Clean Code | **LOW** | `core/entities.py:24-181` | Đặt lẫn các DTOs hiển thị và use case (`AccountListItemDTO`, `AccountFilterDTO`...) trong module chứa Domain Entities (`entities.py`). |
| **ISS-07** | Design / SRP | **LOW** | `services/account_service.py:287` | `AccountService.import_credentials_bulk` tự xử lý logic phân tích chuỗi text CSV/Combo thay vì ủy quyền cho một parser chuyên biệt. |
| **ISS-08** | Presentation UI | **PENDING** | `src/xbox_manager/ui/` | Tầng giao diện người dùng PySide6 MVVM chưa được hiện thực hóa (mới chỉ có file `__init__.py`). |

---

### 4.2. Kế hoạch hành động cụ thể (Action Items Roadmap)

#### GIAI ĐOẠN 1: TÁI CẤU TRÚC KIẾN TRÚC & KHẮC PHỤC RÒ RỈ (Ưu tiên P0 - P1)

- [ ] **ACT-01 (Giải quyết ISS-01): Tách Circuit Breaker và chuẩn hóa Ports**
  - Chuyển `AccountCircuitBreaker` từ `infrastructure/microsoft/circuit_breaker.py` sang tầng `services/` hoặc định nghĩa `CircuitBreakerProtocol` trong `core/protocols.py`.
  - Loại bỏ việc inject `slow_semaphore` từ bên ngoài vào Adapter qua `ConcurrentBalanceSourceProtocol`. Thay vào đó, đóng gói việc quản lý semaphore cho Chromium hoàn toàn bên trong `PatchrightSessionHarvester` hoặc khởi tạo sẵn trong constructor của Adapter.

- [ ] **ACT-02 (Giải quyết ISS-02): Tối ưu hóa I/O Ghi đĩa trong BalanceCheckService**
  - Trong luồng chạy hàng loạt (`check_accounts`), loại bỏ việc ghi đĩa trạng thái trung gian `SyncStatus.SYNCING` xuống SQLite. Trạng thái `SYNCING` chỉ nên duy trì trong bộ nhớ (in-memory) để cập nhật tín hiệu lên UI.
  - Sử dụng phương thức `batch_update_balances` đã có sẵn trong repository để gom toàn bộ kết quả kiểm tra số dư và ghi xuống SQLite trong **1 transaction duy nhất** theo từng chunk (ví dụ mỗi chunk 50 accounts ghi 1 lần), giảm số lượng transaction từ 2.000 xuống còn 20 transactions cho 1.000 accounts.

- [ ] **ACT-03 (Giải quyết ISS-03): Phân rã Interface Segregation cho Repository**
  - Tách `AccountRepositoryProtocol` khổng lồ thành các interface nhỏ gọn, tập trung:
    - `AccountReaderProtocol`: `get_by_id`, `get_by_identifier`, `search_and_filter_rows`, `count_and_filter`, `list_distinct_countries`.
    - `AccountWriterProtocol`: `create`, `update`, `delete`, `create_bulk_ignore_duplicates`, `update_password_blob`.
    - `AccountBalanceSyncProtocol`: `update_balance_and_status`, `batch_update_balances`.
    - `SyncBatchRepositoryProtocol`: Quản lý batch và errors (nếu sử dụng).
  - `BalanceCheckService` sẽ chỉ phụ thuộc vào `AccountReaderProtocol` và `AccountBalanceSyncProtocol`.

#### GIAI ĐOẠN 2: DỌN DẸP CSDL & QUẢN LÝ TÀI NGUYÊN (Ưu tiên P1 - P2)

- [ ] **ACT-04 (Giải quyết ISS-04): Xử lý dứt điểm bảng chết trong CSDL**
  - **Lựa chọn A (Khuyến nghị):** Nếu nghiệp vụ không cần audit lịch sử các đợt sync cũ, tạo Migration Version 4 để DROP TABLE `sync_account_errors` và `sync_batches`, xóa bỏ các methods không dùng trong repository, giảm kích thước schema và loại bỏ 3 indexes thừa.
  - **Lựa chọn B:** Nếu muốn lưu lịch sử đồng bộ, cập nhật `BalanceCheckService` để thực sự ghi nhận `SyncBatch` và `SyncAccountError` khi chạy batch. Sửa lệnh tạo database để kích hoạt `PRAGMA auto_vacuum = INCREMENTAL;` trước khi tạo bảng để lệnh `incremental_vacuum` có tác dụng thực tế.

- [ ] **ACT-05 (Giải quyết ISS-05): Hiện thực hóa Lifecycle Context Manager cho Service & Transport**
  - Bổ sung phương thức `async def close(self) -> None` và asynchronous context manager (`__aenter__` / `__aexit__`) cho `BalanceCheckService`.
  - Khi đóng service, tự động giải phóng `transport.close()` và `harvester.close()`, đảm bảo không bao giờ tồn tại tiến trình Chromium mồ côi (zombie processes) hoặc rò rỉ socket mạng khi ứng dụng desktop tắt.
  - Di chuyển lớp `MockHttpTransport` từ `infrastructure/microsoft/transport.py` sang thư mục `tests/fixtures/` hoặc `tests/mocks/` để làm sạch mã nguồn production.

#### GIAI ĐOẠN 3: HOÀN THIỆN DOMAIN & SẴN SÀNG CHO FRONTEND (Ưu tiên P2 - P3)

- [ ] **ACT-06 (Giải quyết ISS-06 & ISS-07): Chuẩn hóa DTOs và Tách Parser**
  - Chuyển toàn bộ các DTOs ra khỏi `src/xbox_manager/core/entities.py` sang module riêng biệt: `src/xbox_manager/core/dto.py`. Giữ `entities.py` chỉ chứa các Domain Entities thuần túy (`Account`).
  - Tách logic phân tích chuỗi nhập liệu trong `AccountService.import_credentials_bulk` ra một utility chuyên trách (ví dụ `CredentialLineParser`).

- [ ] **ACT-07 (Giải quyết ISS-08): Triển khai tầng Presentation PySide6 MVVM**
  - Dựa trên nền tảng vững chắc của backend đã được audit tại `docs/FRONTEND_INTEGRATION_AND_SERVICES_PLAN.md`, hiện thực hóa các thành phần UI:
    1. `AccountTableModel(QAbstractTableModel)` liên kết với `AccountListItemDTO`, hỗ trợ virtual rendering và phân trang mượt mà.
    2. `AsyncWorker(QRunnable / QThread)` tích hợp Qt Signals/Slots (`started`, `progress`, `finished`, `error`) để gọi `BalanceCheckService` không gây đơ giao diện (zero UI freeze).
    3. Bộ lọc Country ComboBox và ô tìm kiếm Display Name / Email.

---

## 5. KẾT LUẬN & ĐỀ XUẤT CỦA ARCHITECT

Codebase của dự án **Xbox Account Manager** là một sản phẩm phần mềm mẫu mực về chất lượng kỹ thuật, tính kỷ luật trong lập trình và hiệu năng vận hành. Kỹ sư xây dựng hệ thống đã thể hiện trình độ chuyên môn rất vững chắc ở cấp độ **Senior cứng / Staff Engineer**, đặc biệt trong việc làm chủ CSDL SQLite WAL ở mức độ sâu và kỹ nghệ an toàn dữ liệu, chống phát hiện anti-ban cho ứng dụng desktop.

Các khiếm khuyết được chỉ ra trong báo cáo này chủ yếu là những điểm ma sát tự nhiên khi hệ thống phát triển nhanh chóng từ bản thiết kế phác thảo sang mã nguồn thực thi thực tế. Bằng việc thực hiện các Action Items theo lộ trình 3 giai đoạn nêu trên, dự án sẽ hoàn toàn loại bỏ được các nợ kỹ thuật, chuẩn hóa ranh giới Clean Architecture sắc nét, và tự tin bước vào giai đoạn hoàn thiện giao diện người dùng PySide6 đạt tiêu chuẩn Production phần mềm thương mại chất lượng cao nhất.
