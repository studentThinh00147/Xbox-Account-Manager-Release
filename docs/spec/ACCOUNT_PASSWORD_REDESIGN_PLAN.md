# KẾ HOẠCH THIẾT KẾ LẠI CƠ CHẾ QUẢN LÝ TÀI KHOẢN & MẬT KHẨU
## (ACCOUNT CREDENTIALS & PASSWORD MANAGEMENT REDESIGN PLAN)

**Dự án:** Xbox Account Manager (Windows Desktop)  
**Tác giả:** Software Architect (Claude Code / Herdr Multi-Agent Pipeline)  
**Ngày lập:** 21/10/2026  
**Trạng thái:** Bản thiết kế kiến trúc phê duyệt (Architecture Specification Approved)  
**Tài liệu tham chiếu:** `docs/PRD.md`, `docs/TechSpec.md`, `docs/Architecture.md`, `docs/DatabaseSchema.md`, `docs/spec/ACCOUNT_CRUD_PLAN.md`

---

## 1. TỔNG QUAN & BỐI CẢNH THIẾT KẾ LẠI (EXECUTIVE SUMMARY & CONTEXT)

### 1.1. Bối cảnh & Điểm nghẽn của Cơ chế Cũ
Trong thiết kế ban đầu (PRD v0.2, TechSpec v1.0), ứng dụng áp dụng chính sách:
- **Nguyên tắc "Zero Plaintext Password" cực đoan:** Ứng dụng hoàn toàn từ chối nhận, xử lý hoặc lưu trữ mật khẩu Microsoft của người dùng.
- **Xác thực hoàn toàn thủ công:** Người dùng phải tự bấm đăng nhập thủ công từng tài khoản qua WebView/OAuth popup để trích xuất token lưu vào `encrypted_secret_blob`.
- **Giới hạn số lượng tài khoản:** Thiết kế chỉ nhắm đến quy mô MVP tối đa 1.000 tài khoản (`MAX_ACCOUNT_LIMIT = 1000`).

### 1.2. Lý do Thay đổi & Yêu cầu Mới từ User
Khi quy mô quản lý tài khoản tăng vọt lên **hàng chục nghìn tài khoản (ví dụ: 30.000 accounts)**:
1. **Tính bất khả thi của luồng thủ công:** Người dùng không thể thực hiện thao tác đăng nhập thủ công 30.000 lần trên giao diện.
2. **Nhu cầu tự động hóa đăng nhập (Automated Headless / API Login):** Để hệ thống background worker có thể định kỳ tự động lấy token, làm mới phiên (refresh session) và gọi Internal API lấy số dư/thông tin tài khoản, hệ thống **bắt buộc phải lưu trữ EMAIL (identifier) và PASSWORD của tài khoản**.
3. **Cơ chế nạp dữ liệu phân kỳ (Enrichment-after-Login):** Người dùng ban đầu chỉ cần nhập danh sách tài khoản gồm `Email` và `Password`. Các trường metadata như `display_name`, `gamertag`, `note`, `tags`, `balance_amount`, `balance_currency` hoàn toàn có thể được nạp dần (lazy enrich) sau khi tiến trình tự động đăng nhập trích xuất token thành công.

### 1.3. Mục tiêu Thiết kế Kiến trúc Mới
1. **Lưu trữ Mật khẩu An toàn Tuyệt đối:**
   - Mật khẩu chỉ được tiếp nhận ở dạng plaintext trong bộ nhớ RAM trong thời gian tối thiểu (ephemeral).
   - Trước khi ghi xuống cơ sở dữ liệu SQLite, mật khẩu **bắt buộc phải được mã hóa** thông qua **Windows DPAPI (CurrentUser scope)** hoặc chuẩn mã hóa authenticated encryption (AES-256-GCM).
   - Tuyệt đối không lưu mật khẩu dạng plaintext trong CSDL, file cấu hình, registry, crash dump hay bộ nhớ đệm.
2. **Zero Password Leakage in Logs & Telemetry:**
   - Tầng Sanitizer và Safe Logging Filter phải triệt tiêu 100% khả năng rò rỉ mật khẩu vào file log hoặc console, bất kể dữ liệu đầu vào ở định dạng nào (`email:password`, JSON, query param, exception stack trace).
3. **Khả năng Scale Up 30.000+ Tài khoản:**
   - Nâng cấp schema và SQLite repository để hỗ trợ import/chèn hàng loạt (Bulk Insert) 30.000 tài khoản trong thời gian dưới 5 giây.
   - Tối ưu hóa bộ nhớ (`slots=True` trên Python dataclasses) để duy trì memory footprint dưới 100 MB RAM khi quản lý 30.000 tài khoản.
4. **Quy tắc Dự án Bất biến (Critical Rule):**
   - **Tuyệt đối KHÔNG comment (`#`) vào bất kỳ file code Python nào khi hiện thực hóa.** Mọi mã nguồn phải tự giải thích thông qua cấu trúc phân tầng rõ ràng, strict typing, và naming conventions tường minh.

---

## 2. PHÂN TÍCH SO SÁNH PHƯƠNG ÁN KIẾN TRÚC (ARCHITECTURAL TRADE-OFF ANALYSIS)

### 2.1. Vị trí Lưu trữ Mật khẩu trong Cơ sở Dữ liệu

Để lưu trữ mật khẩu đã mã hóa, hai phương án kiến trúc được đưa ra đánh giá:

| Tiêu chí | Phương án A: Tích hợp cột `encrypted_password_blob` vào bảng `accounts` | Phương án B: Tách riêng bảng `account_credentials` (Quan hệ 1-1) |
| :--- | :--- | :--- |
| **Cấu trúc DDL** | Thêm cột `encrypted_password_blob BLOB NULL` vào bảng `accounts`. | Tạo bảng mới `account_credentials (id, account_id FK, encrypted_password BLOB, encrypted_token BLOB, updated_at)`. |
| **Độ phức tạp Migration** | **Rất thấp:** Chỉ cần một lệnh `ALTER TABLE accounts ADD COLUMN encrypted_password_blob BLOB;` trong migration v1 -> v2. | **Trung bình - Cao:** Cần tạo bảng mới, di chuyển `encrypted_secret_blob` hiện tại sang bảng mới, tạo index, thiết lập foreign key constraint `ON DELETE CASCADE`. |
| **Hiệu năng Truy vấn Danh sách** | Với SQLite, kích thước ciphertext của password qua DPAPI chỉ khoảng 250 - 450 bytes. Với 30.000 dòng, tổng dung lượng BLOB chỉ khoảng 10 - 14 MB (vừa khít trong cache 64MB của PRAGMA). | Tốt hơn đôi chút khi `SELECT` các trường hiển thị UI (bỏ qua cột BLOB), nhưng phát sinh thêm chi phí `JOIN` hoặc truy vấn kép khi cần lấy credential để login. |
| **Tính tương thích ngược (Backward Compatibility)** | **100% tương thích:** Các câu lệnh query, mapper hiện hữu chỉ cần map thêm 1 trường, không làm vỡ các integration tests hiện có. | Cần tái cấu trúc toàn bộ `SqliteAccountRepository`, `entities.py`, và các test suites tích hợp. |
| **Tách biệt Vòng đời Dữ liệu** | Tách bạch rõ 2 cột trong cùng bản ghi: `encrypted_password_blob` (durable, ít thay đổi) và `encrypted_secret_blob` (ephemeral session token, thay đổi liên tục). | Tách bạch mức vật lý nhưng chi phí bảo trì logic giao dịch tăng gấp đôi. |

**Quyết định Kiến trúc (Architectural Decision):**  
**Chọn Phương án A:** Bổ sung cột `encrypted_password_blob BLOB NULL` trực tiếp vào bảng `accounts`.  
*Lý do:* Giữ kiến trúc thực dụng (Pragmatic Clean Architecture), migration v1 -> v2 an toàn, tối thiểu hóa rủi ro xung đột lock SQLite trong môi trường đa luồng, và duy trì hiệu năng vượt trội cho batch operations.

### 2.2. Chiến lược Mã hóa Mật khẩu

- **Môi trường Windows (Production):** Sử dụng `WindowsDpapiSecretStore` gọi trực tiếp `CryptProtectData` với scope `CurrentUser`.
  - Mật khẩu được mã hóa gắn chặt với tài khoản Windows đang đăng nhập của người dùng.
  - Ngay cả khi file SQLite bị sao chép sang máy khác hoặc truy cập bởi tài khoản Windows khác trên cùng máy, ciphertext hoàn toàn không thể bị giải mã.
- **Môi trường Dev / Testing (Linux/macOS CI):** Sử dụng `DevFallbackSecretStore` hoặc chuẩn hóa AES-GCM với test master key cố định để phục vụ chạy test tự động trên môi trường cross-platform mà không làm gián đoạn CI pipeline.

---

## 3. THIẾT KẾ CHI TIẾT CƠ SỞ DỮ LIỆU & SCHEMA MIGRATION V2

### 3.1. DDL Schema Phiên bản 2 (`schema.sql`)

Bảng `accounts` được cập nhật định nghĩa chính thức:

```sql
CREATE TABLE IF NOT EXISTS accounts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier              TEXT NOT NULL COLLATE NOCASE,
    display_name            TEXT NULL,
    note                    TEXT NULL,
    tags                    TEXT NULL,
    auth_state              TEXT NOT NULL DEFAULT 'NOT_AUTHENTICATED',
    encrypted_secret_blob   BLOB NULL,
    encrypted_password_blob BLOB NULL,
    balance_amount          REAL NULL,
    balance_currency        TEXT NULL,
    balance_updated_at      TEXT NULL,
    balance_source          TEXT NULL,
    last_sync_status        TEXT NOT NULL DEFAULT 'IDLE',
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CONSTRAINT uq_accounts_identifier UNIQUE (identifier),
    CONSTRAINT chk_accounts_auth_state CHECK (
        auth_state IN ('NOT_AUTHENTICATED', 'AUTHENTICATED', 'NEEDS_REAUTH')
    ),
    CONSTRAINT chk_accounts_currency_code CHECK (
        balance_currency IS NULL OR length(balance_currency) = 3
    ),
    CONSTRAINT chk_accounts_balance_source CHECK (
        balance_source IS NULL OR balance_source IN ('REVERSE_MS_LOGIN_INTERNAL_API')
    ),
    CONSTRAINT chk_accounts_sync_status CHECK (
        last_sync_status IN ('IDLE', 'SYNCING', 'SUCCESS', 'FAILED', 'CANCELLED')
    )
);
```

### 3.2. Động cơ Migration (`src/xbox_manager/infrastructure/db/migrations.py`)

- Nâng `TARGET_SCHEMA_VERSION = 2`.
- Quy trình di chuyển tuần tự:
  1. Khi DB mới tạo (`current_version == 0`): Thực thi toàn bộ DDL từ `schema.sql` (v2), sau đó gán `PRAGMA user_version = 2;`.
  2. Khi DB hiện hữu ở phiên bản 1 (`current_version == 1`):
     - Mở transaction ngay lập tức (`BEGIN IMMEDIATE TRANSACTION;`).
     - Kiểm tra nếu cột chưa tồn tại thì thực thi:
       ```sql
       ALTER TABLE accounts ADD COLUMN encrypted_password_blob BLOB NULL;
       ```
     - Cập nhật phiên bản: `PRAGMA user_version = 2;`.
     - `COMMIT` transaction.
  3. Khi `current_version > 2`: Báo lỗi `DatabaseCorruptedError`.

### 3.3. Tối ưu Hiệu năng Lưu trữ cho 30.000 Tài khoản
- **Kích thước CSDL ước tính:**
  - Metadata mỗi account: ~200 bytes.
  - `encrypted_password_blob`: ~350 bytes.
  - `encrypted_secret_blob`: ~600 bytes (khi có session token).
  - Tổng cộng mỗi bản ghi: ~1.15 KB.
  - Với 30.000 bản ghi: File database chỉ khoảng **35 MB - 45 MB**.
- **Cấu hình PRAGMA:**
  - `PRAGMA cache_size = -64000;` (64 MB RAM cache) đủ để giữ toàn bộ database 30.000 bản ghi trong RAM, đảm bảo tốc độ đọc/lọc cực nhanh (< 20ms).
  - `PRAGMA synchronous = NORMAL;` kết hợp `PRAGMA journal_mode = WAL;` loại bỏ hoàn toàn hiện tượng nghẽn I/O đĩa trên Windows.

---

## 4. THIẾT KẾ CHI TIẾT CÁC PHÂN TẦNG KIẾN TRÚC (LAYER SPECIFICATIONS)

```
+------------------------------------------------------------------------------------+
|                         4. PRESENTATION LAYER (PySide6)                            |
|       AccountTableView (Virtual 30k) | ImportDialog (Email:Password) | ViewModels  |
+------------------------------------------------------------------------------------+
                                           |
                                           v
+------------------------------------------------------------------------------------+
|                      3. APPLICATION / SERVICE LAYER (Use Cases)                    |
|   AccountService (Encrypt Passwords, Bulk Import, JIT Decrypt for Auth Worker)     |
+------------------------------------------------------------------------------------+
                         |                                           |
                         v                                           v
+-------------------------------------------------+ +--------------------------------+
|              1. CORE DOMAIN LAYER               | |    2. INFRASTRUCTURE LAYER     |
| - Account (identifier, encrypted_password_blob) | | - SqliteAccountRepository      |
| - AccountCreateDTO (identifier, password)       | |   (create_bulk, fast queries)  |
| - AccountUpdateDTO (display_name, password)     | | - WindowsDpapiSecretStore      |
| - SecretStoreProtocol                           | | - Data Sanitizer (Zero Leak)   |
| - Domain Exceptions (InvalidPasswordError)      | | - SQLite WAL Migration Engine  |
+-------------------------------------------------+ +--------------------------------+
```

### 4.1. Phân tầng Core Domain (`src/xbox_manager/core/`)

#### 4.1.1. Cập nhật Thực thể `Account` (`src/xbox_manager/core/entities.py`)
Bổ sung trường `encrypted_password_blob: bytes | None = None`:

```python
@dataclass(slots=True)
class Account:
    identifier: str
    id: int | None = None
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None
    auth_state: AuthState = AuthState.NOT_AUTHENTICATED
    encrypted_secret_blob: bytes | None = None
    encrypted_password_blob: bytes | None = None
    balance_amount: float | None = None
    balance_currency: str | None = None
    balance_updated_at: datetime | None = None
    balance_source: BalanceSource | None = None
    last_sync_status: SyncStatus = SyncStatus.IDLE
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        object.__setattr__(self, "identifier", self.identifier.strip().lower())
        if self.balance_currency is not None:
            object.__setattr__(self, "balance_currency", self.balance_currency.strip().upper())
```

#### 4.1.2. Cập nhật và Bổ sung DTOs (`src/xbox_manager/core/entities.py`)
1. **`AccountCreateDTO`:** Bổ sung trường `password: str | None = None`. Khi thêm một tài khoản đơn lẻ hoặc nhập từ luồng tự động, người dùng có thể truyền mật khẩu.
2. **`AccountUpdateDTO`:** Bổ sung trường `password: str | None = None`. Cho phép đổi mật khẩu khi người dùng thay đổi credential.
3. **`AccountBatchItemDTO`:** DTO tinh gọn dành cho nhập khẩu số lượng lớn (Bulk Import) 30.000 tài khoản:
   ```python
   @dataclass(slots=True, frozen=True)
   class AccountBatchItemDTO:
       identifier: str
       password: str | None = None
       display_name: str | None = None
       note: str | None = None
       tags: str | None = None
   ```

#### 4.1.3. Bổ sung Domain Exceptions (`src/xbox_manager/core/exceptions.py`)
- `InvalidPasswordError(ValidationError)`: Ném ra khi mật khẩu truyền vào không hợp lệ (ví dụ: chuỗi rỗng sau khi strip hoặc vượt quá độ dài tối đa 1.024 ký tự).

#### 4.1.4. Mở rộng `AccountRepositoryProtocol` (`src/xbox_manager/core/protocols.py`)
Bổ sung phương thức ghi hàng loạt để phục vụ bài toán 30.000 accounts:
```python
@runtime_checkable
class AccountRepositoryProtocol(Protocol):
    # Các method CRUD hiện có: get_by_id, get_by_identifier, list_all, create, update, delete, delete_bulk...
    
    def create_bulk(self, accounts: list[Account]) -> int:
        """Batch insert multiple accounts in a single transaction. Returns inserted count."""
        ...

    def update_password_blob(self, account_id: int, encrypted_password_blob: bytes | None) -> None:
        """Update only the encrypted password blob for a specific account."""
        ...
```

---

### 4.2. Phân tầng Infrastructure Layer (`src/xbox_manager/infrastructure/`)

#### 4.2.1. Cập nhật `SqliteAccountRepository` (`src/xbox_manager/infrastructure/db/sqlite_account_repo.py`)
1. **Mapper `_row_to_account`:** Map trường `encrypted_password_blob=row["encrypted_password_blob"]`.
2. **Phương thức `create`:** Thêm `encrypted_password_blob` vào câu lệnh `INSERT INTO accounts (...)`.
3. **Phương thức `update`:** Thêm `encrypted_password_blob = ?` vào câu lệnh `UPDATE accounts SET ...`.
4. **Phương thức `create_bulk(accounts: list[Account]) -> int`:**
   - Sử dụng `transaction(self._conn)` bọc toàn bộ danh sách.
   - Sử dụng `cursor.executemany(...)` với câu lệnh `INSERT OR IGNORE INTO accounts` hoặc chia chunk 1.000 accounts/chunk.
   - Đảm bảo chèn 30.000 bản ghi hoàn tất trong vòng 2 - 4 giây.
5. **Tối ưu hóa `search_and_filter`:**
   - Bổ sung tham số phân trang `offset: int = 0, limit: int = 1000` thay vì cố định `LIMIT 1000`, hỗ trợ UI ảo hóa duyệt danh sách lớn mượt mà.

#### 4.2.2. Bảo mật Credentials với `WindowsDpapiSecretStore` (`src/xbox_manager/infrastructure/security/dpapi_store.py`)
- Giữ nguyên giao diện chuẩn `SecretStoreProtocol`: `encrypt(plaintext: bytes) -> bytes` và `decrypt(ciphertext: bytes) -> bytes`.
- Khi mã hóa mật khẩu:
  - `password_bytes = password.encode("utf-8")` -> `encrypted_password_blob = secret_store.encrypt(password_bytes)`.
- Khi giải mã mật khẩu phục vụ đăng nhập:
  - `password_bytes = secret_store.decrypt(encrypted_password_blob)` -> `plaintext_password = password_bytes.decode("utf-8")`.
- **Nguyên tắc Just-In-Time (JIT) Memory Management:**
  - Tuyệt đối không giải mã hàng loạt 30.000 mật khẩu vào bộ nhớ RAM.
  - Worker chỉ giải mã mật khẩu của đúng tài khoản đang chuẩn bị thực hiện phiên đăng nhập.
  - Sau khi đăng nhập thành công và trích xuất token, biến chứa mật khẩu trong worker phải lập tức được gán `None` hoặc xóa khỏi context để garbage collector thu hồi.

#### 4.2.3. Tăng cường Data Sanitizer & Safe Logging (`src/xbox_manager/infrastructure/security/sanitizer.py`)
Khi ứng dụng hỗ trợ nhập mật khẩu, nguy cơ leak mật khẩu vào log tăng lên đáng kể. Cần bổ sung các bộ lọc regex nghiêm ngặt:
1. **Regex lọc chuỗi định dạng credentials phổ biến:**
   - Lọc pattern `user:password`: ví dụ `user@outlook.com:MySecretPass123!` -> `user@outlook.com:[REDACTED_PASSWORD]`.
   - Lọc JSON fields: `"password": "..."`, `"passwd": "..."`, `"pwd": "..."`.
   - Lọc URL query params: `password=...`, `pwd=...`.
2. **Quy tắc kiểm thử `test_safe_logging_audit.py`:**
   - Mở rộng test suite kiểm tra mọi tình huống log chứa mật khẩu phức tạp để đảm bảo file log vật lý hoàn toàn sạch bóng plaintext password.

---

### 4.3. Phân tầng Application / Service Layer (`src/xbox_manager/services/account_service.py`)

Cập nhật `AccountService` điều phối toàn bộ nghiệp vụ quản lý tài khoản và mật khẩu:

#### 4.3.1. Các Use Case Methods Cần Nâng Cấp & Bổ Sung
1. **Nâng cấp `create_account(dto: AccountCreateDTO) -> Account`:**
   - **Xử lý mật khẩu:**
     - Nếu `dto.password` có giá trị:
       - Kiểm tra độ dài mật khẩu: nếu vượt quá 1.024 ký tự hoặc rỗng sau khi strip thì ném `InvalidPasswordError`.
       - Mã hóa an toàn qua `self._secret_store.encrypt(dto.password.encode("utf-8"))`.
       - Gán vào `encrypted_password_blob`.
     - Nếu `dto.password is None`: `encrypted_password_blob = None`.
   - **Giới hạn số lượng tài khoản:**
     - Nâng hằng số `MAX_ACCOUNT_LIMIT` từ 1.000 lên `50_000` (hoặc loại bỏ hard check và chỉ phụ thuộc dung lượng hệ thống).
   - **Ghi log an toàn:**
     - `self._logger.info("Created account %s (has_password=%s)", mask_email(created_account.identifier), bool(dto.password))`
     - Tuyệt đối không log nội dung mật khẩu.

2. **Bổ sung `update_account_password(account_id: int, new_password: str) -> Account`:**
   - Dùng khi người dùng cập nhật hoặc đổi mật khẩu cho tài khoản đã có.
   - Validate `new_password` không rỗng và không vượt quá 1.024 ký tự.
   - Lấy account từ repository, mã hóa mật khẩu mới và cập nhật `encrypted_password_blob`.
   - Lưu vào repository và trả về account.

3. **Bổ sung `get_account_password(account_id: int) -> str | None`:**
   - **Mục đích duy nhất:** Phục vụ Automated Login Worker / Auth Service khi chạy nền.
   - Lấy account theo ID. Nếu `encrypted_password_blob is None`, trả về `None`.
   - Giải mã qua `self._secret_store.decrypt(account.encrypted_password_blob)`.
   - Decode UTF-8 và trả về chuỗi mật khẩu plaintext.

4. **Bổ sung `import_accounts_bulk(batch_dtos: list[AccountBatchItemDTO]) -> tuple[int, int, list[str]]`:**
   - Dành cho việc import danh sách lớn (hàng nghìn tới 30.000 accounts từ file text/CSV).
   - Kiểm tra trùng lặp nhanh thông qua tập hợp identifier (`set`).
   - Mã hóa mật khẩu từng tài khoản trước khi đóng gói thành entity `Account`.
   - Gọi `self._repo.create_bulk(accounts_to_create)` trong 1 transaction duy nhất.
   - Trả về tuple: `(so_luong_thanh_cong, so_luong_trung_lap, danh_sach_loi_validation)`.

5. **Giữ nguyên các luồng Token:**
   - `update_auth_credentials(account_id, token_bytes)`: Dùng khi auto-login worker đăng nhập thành công, trích xuất access token/session và lưu vào `encrypted_secret_blob`, chuyển `auth_state = AUTHENTICATED`.
   - `clear_auth_credentials(account_id)`: Thu hồi token khi session hết hạn, chuyển `auth_state = NOT_AUTHENTICATED`. Lưu ý: **Hàm này chỉ xóa token, giữ nguyên `encrypted_password_blob`** để worker có thể tự động login lại sau đó!

---

### 4.4. Tương tác với Tầng Tự động Đăng nhập & Trích xuất Token (Future Automated Auth Worker)

Sơ đồ luồng hoạt động tổng thể từ khi nhập tài khoản đến khi có số dư:

```
[ Người dùng / UI ]
       │
       ▼ (1) Nhập Email + Password (đơn lẻ hoặc bulk import 30k)
[ AccountService ]
       │
       ├─► (2) SecretStore.encrypt(password) ──► Lưu encrypted_password_blob vào SQLite
       │
[ Background Auth & Sync Coordinator ]
       │
       ▼ (3) Quét danh sách accounts có auth_state == NOT_AUTHENTICATED và có encrypted_password_blob
[ AccountService.get_account_password(account_id) ]
       │
       ▼ (4) JIT Decrypt password trong RAM của Worker
[ Headless MS Login Client / Worker ]
       │
       ├─► (5) Gửi HTTPS request đăng nhập tới Microsoft Identity Platform
       │
       ├─► (6) Nhận session tokens / cookies
       │
       ▼ (7) Lưu token: AccountService.update_auth_credentials(account_id, token_bytes)
             (auth_state chuyển thành AUTHENTICATED)
[ Balance API Worker ]
       │
       ├─► (8) Sử dụng session token gọi Xbox/MS Internal API lấy số dư & thông tin tài khoản
       │
       ▼ (9) Cập nhật balance_amount, balance_currency, display_name, sync_status = SUCCESS
[ SQLite Database & Virtualized UI TableView ]
```

---

## 5. DANH MỤC TÀI LIỆU CẦN ĐỒNG BỘ (DOCUMENTATION UPDATE MATRIX)

Để đảm bảo tính nhất quán xuyên suốt toàn bộ dự án, các tài liệu kỹ thuật sau cần được cập nhật nội dung tương ứng:

| File Tài liệu | Phần / Chương cần sửa đổi | Nội dung cũ (Baseline v0.2 / v1.0) | Nội dung mới cần cập nhật (Redesign v2.0) |
| :--- | :--- | :--- | :--- |
| **`docs/PRD.md`** | Mục 1.3: Product Goals | "Quản lý tập trung tối đa 1.000 tài khoản trong một ứng dụng." | "Quản lý tập trung từ 1.000 đến 30.000+ tài khoản trên một máy khách." |
| **`docs/PRD.md`** | Mục 3: FR-01 (Account Management) | Chỉ cho phép thêm thông tin cơ bản, không có mật khẩu. Giới hạn 1.000 accounts. | Cho phép thêm/import tài khoản kèm Email và Mật khẩu (được mã hóa). Bổ sung tính năng Bulk Import cho tệp dữ liệu lớn. |
| **`docs/PRD.md`** | Mục 3: FR-04 (Authentication) | "Không nhận, lưu hoặc xử lý mật khẩu Microsoft trong ứng dụng." | "Hỗ trợ lưu trữ thông tin đăng nhập (Email & Mật khẩu) đã được mã hóa bảo vệ qua Windows DPAPI nhằm phục vụ cơ chế tự động đăng nhập (Automated Login / Token Extraction)." |
| **`docs/PRD.md`** | Mục 4: NFR-01 (Performance) & NFR-02 (Security) | Giới hạn 1.000 tài khoản; "Không lưu bí mật dạng văn bản thuần, không lưu mật khẩu." | Đáp ứng quản lý mượt mà tới 30.000 tài khoản (Virtualization TableView, Bulk Insert). Mật khẩu và token đều được mã hóa bằng DPAPI CurrentUser; tuyệt đối zero plaintext password trên đĩa/log. |
| **`docs/PRD.md`** | Mục 5: User Flows | Chỉ có Flow thêm từng tài khoản thủ công. | Bổ sung Flow thêm tài khoản kèm mật khẩu và Flow Bulk Import danh sách `Email:Password`. |
| **`docs/TechSpec.md`** | Mục 1.1 & 1.3: Principles & Exceptions | Zero plaintext password; Không có exceptions cho mật khẩu. | Bổ sung quản lý lifecycle mật khẩu; Thêm `InvalidPasswordError(ValidationError)`. |
| **`docs/TechSpec.md`** | Mục 3.2: Token lifecycle | Cấm nhập/lưu mật khẩu, chỉ đăng nhập thủ công. | Cho phép lưu trữ mật khẩu mã hóa DPAPI; quy định nguyên tắc Just-In-Time decryption trong worker bộ nhớ ngắn hạn. |
| **`docs/TechSpec.md`** | Mục 4.1: DPAPI & Secret Storage | Chỉ bảo vệ session token qua DPAPI. | DPAPI bảo vệ cả `encrypted_password_blob` và `encrypted_secret_blob`. Tách bạch vòng đời giữa durable password và ephemeral session token. |
| **`docs/TechSpec.md`** | Mục 7.1 & 7.2: Logging & Sanitization | Che giấu JWT, Bearer token, Cookie. | Bổ sung quy tắc bắt buộc che giấu mọi biểu thức mật khẩu (`user:password`, `"password": "..."`). |
| **`docs/Architecture.md`** | Mục 1.1 & 1.2: System Nature & Scalability | Phân tích tải cho 1.000 tài khoản MVP. | Mở rộng phân tích kiến trúc cho bài toán **30.000 tài khoản**: Tối ưu Virtualization Qt, SQLite WAL Cache Size 64MB, Batch Transactions, Memory Footprint dưới 100 MB. |
| **`docs/Architecture.md`** | Mục 2.3: Phân tầng & Trách nhiệm | `AccountService` chỉ quản lý metadata và token. | `AccountService` điều phối thêm/đổi mật khẩu, mã hóa trước khi ghi DB, cung cấp JIT decryption cho Auth Worker. |
| **`docs/DatabaseSchema.md`**| Mục 2 & 4: Model & ERD | Bảng `accounts` chỉ có `encrypted_secret_blob`. | Bảng `accounts` có thêm cột `encrypted_password_blob BLOB NULL`. |
| **`docs/DatabaseSchema.md`**| Mục 5: SQLite DDL & Migrations | Schema Version 1. | Nâng cấp Schema Version 2. Đặc tả migration script `ALTER TABLE accounts ADD COLUMN encrypted_password_blob BLOB NULL;`. |

---

## 6. KẾ HOẠCH TRIỂN KHAI & MA TRẬN KIỂM THỬ (IMPLEMENTATION ROADMAP & TEST MATRIX)

### 6.1. Lộ trình Triển khai Chi tiết (Phase-by-Phase Roadmap)

#### Giai đoạn 1: Schema Migration v2 & Core Domain
1. Cập nhật `src/xbox_manager/infrastructure/db/schema.sql` (bổ sung cột `encrypted_password_blob BLOB NULL`).
2. Nâng cấp `src/xbox_manager/infrastructure/db/migrations.py`:
   - `TARGET_SCHEMA_VERSION = 2`.
   - Triển khai hàm nâng cấp từ version 1 lên version 2 an toàn trong `initialize_database`.
3. Cập nhật `src/xbox_manager/core/entities.py`:
   - Bổ sung `encrypted_password_blob` vào `Account`.
   - Bổ sung `password` vào `AccountCreateDTO`, `AccountUpdateDTO`.
   - Thêm `AccountBatchItemDTO`.
4. Cập nhật `src/xbox_manager/core/exceptions.py`:
   - Bổ sung `InvalidPasswordError`.
5. Cập nhật `src/xbox_manager/core/protocols.py`:
   - Thêm `create_bulk` vào `AccountRepositoryProtocol`.

#### Giai đoạn 2: Infrastructure Repository & Sanitizer Tăng cường
1. Cập nhật `src/xbox_manager/infrastructure/db/sqlite_account_repo.py`:
   - Bổ sung ánh xạ `encrypted_password_blob` trong `_row_to_account`, `create`, `update`.
   - Hiện thực hóa `create_bulk(accounts: list[Account]) -> int` sử dụng batch insert tối ưu.
2. Cập nhật `src/xbox_manager/infrastructure/security/sanitizer.py`:
   - Thêm regex redactor cho pattern mật khẩu dạng `email:password` và key-value.

#### Giai đoạn 3: Application Service Layer & Bulk Import
1. Cập nhật `src/xbox_manager/services/account_service.py`:
   - Nâng cấp `create_account` để mã hóa `dto.password` trước khi gọi repo.
   - Thêm use cases: `update_account_password`, `get_account_password`, `import_accounts_bulk`.
   - Nâng hạn mức `MAX_ACCOUNT_LIMIT = 50_000`.

#### Giai đoạn 4: Đồng bộ Tài liệu Kỹ thuật
- Cập nhật đồng bộ nội dung các file `docs/PRD.md`, `docs/TechSpec.md`, `docs/Architecture.md`, `docs/DatabaseSchema.md` theo ma trận tại Mục 5.

---

### 6.2. Ma trận Kiểm thử Nghiệm thu (Verification & Quality Gates)

Toàn bộ quá trình triển khai phải vượt qua 100% các tiêu chí kiểm thử sau:

| Loại Kiểm thử | File Test | Nội dung Test Case Cần Thực Thi | Tiêu chí Nghiệm thu (Pass Criteria) |
| :--- | :--- | :--- | :--- |
| **Unit Test** | `tests/unit/test_entities.py` | Kiểm tra entity `Account` khởi tạo với `encrypted_password_blob`, kiểm tra tính toàn vẹn `slots=True`. | Pass 100%, không tăng memory overhead. |
| **Unit Test** | `tests/unit/test_sanitizer.py` | Kiểm tra `mask_token_patterns` và logging filter khi nhận chuỗi `user@outlook.com:Pass123!`, chuỗi JSON chứa password. | Plaintext password bị thay thế 100% bằng `[REDACTED_PASSWORD]`. |
| **Unit Test** | `tests/unit/test_account_service.py` | - Tạo account có password -> verify password được mã hóa trước khi xuống repo.<br>- Đổi password qua `update_account_password`.<br>- Giải mã JIT qua `get_account_password`.<br>- Import bulk 100 accounts có password. | Mock SecretStore và Repository xác nhận ciphertext được truyền chuẩn xác, coverage service đạt 100%. |
| **Integration Test** | `tests/integration/test_sqlite_migrations.py` | - Tạo DB ở version 1 -> Chạy `initialize_database` -> Kiểm tra schema tự nâng cấp lên version 2.<br>- Bản ghi cũ giữ nguyên, cột mới có giá trị `NULL`. | `PRAGMA user_version == 2`, dữ liệu toàn vẹn. |
| **Integration Test** | `tests/integration/test_sqlite_account_repo.py` | - Lưu và đọc lại account có `encrypted_password_blob`.<br>- Chạy `create_bulk` 1.000 accounts trong SQLite WAL. | Round-trip bytes chính xác 100%; thời gian batch insert < 500ms. |
| **Integration Test** | `tests/integration/test_safe_logging_audit.py` | Ghi log chứa mật khẩu ở các cấp độ DEBUG, INFO, ERROR và đọc file log trên đĩa. | Tuyệt đối 0 ký tự mật khẩu xuất hiện trong file log vật lý. |
| **Integration Test** | `tests/integration/test_account_service_integration.py` | Kiểm thử vòng đời trọn vẹn: Tạo account có password -> Đăng nhập thành công cập nhật token -> Token hết hạn bị xóa nhưng password vẫn còn để auto-login lại. | Dữ liệu đồng bộ chính xác trên SQLite thật và SecretStore. |
| **Performance Benchmark** | `tests/perf/test_db_batch_insert_perf.py` | Chèn 10.000 tài khoản kèm password đã mã hóa trong 1 batch transaction. | Hoàn thành trong dưới 2,5 giây trên phần cứng tiêu chuẩn. |
| **Quality Gates** | CLI Commands | `uv run ruff format --check && uv run ruff check`<br>`uv run mypy src/`<br>`uv run pytest -v --cov=xbox_manager --cov-fail-under=80` | Pass 100%, không có lỗi type hints, code coverage ≥ 85%, **0 comment `#` trong code Python**. |

---

## 7. KẾT LUẬN & BƯỚC TIẾP THEO (NEXT STEPS)

Bản kế hoạch trên đã giải quyết triệt để nút thắt cổ chai về khả năng mở rộng của hệ thống khi nâng quy mô từ 1.000 lên hàng chục nghìn (30.000) tài khoản, đồng thời thiết lập cơ sở dữ liệu và kiến trúc an toàn cho luồng tự động đăng nhập (Automated Headless Login) trong tương lai.

**Hành động tiếp theo:**
1. Chờ User xác nhận bản kế hoạch thiết kế lại `docs/spec/ACCOUNT_PASSWORD_REDESIGN_PLAN.md`.
2. Sau khi được phê duyệt, tiến hành triển khai mã nguồn theo từng giai đoạn của Roadmap, tuân thủ nghiêm ngặt quy tắc: **TUYỆT ĐỐI KHÔNG COMMENT (`#`) VÀO BẤT KỲ FILE CODE PYTHON NÀO**.
