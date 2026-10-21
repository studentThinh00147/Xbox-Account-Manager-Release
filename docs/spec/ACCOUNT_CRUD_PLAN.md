# KẾ HOẠCH TRIỂN KHAI CHI TIẾT CRUD CHO BẢNG ACCOUNT (ACCOUNT CRUD IMPLEMENTATION PLAN)

## 1. TỔNG QUAN & MỤC TIÊU (OVERVIEW & GOALS)

Kế hoạch này đặc tả chi tiết toàn bộ các bước thiết kế và hiện thực hóa tính năng quản lý tài khoản (CRUD cho bảng `accounts`) trong dự án **Xbox Account Manager**.
Tính năng này đáp ứng trực tiếp các yêu cầu trong **PRD.md** (`FR-01: Account Management`, `US-01`, `US-05`, `US-06`, `US-08`), **Architecture.md**, **DatabaseSchema.md**, và **TechSpec.md**.

### Mục tiêu kỹ thuật cốt lõi:
1. **Pragmatic Clean Architecture**: Tách bạch nghiêm ngặt 4 phân tầng:
   - `Core Domain Layer` (`src/xbox_manager/core/`): Pure Python, không phụ thuộc framework, protocols, domain validation, DTOs, custom domain exceptions.
   - `Infrastructure Layer` (`src/xbox_manager/infrastructure/`): SQLite WAL Repository, Windows DPAPI secret store integration, sanitization, transaction management.
   - `Application / Service Layer` (`src/xbox_manager/services/`): `AccountService` điều phối use cases (thêm, sửa, xóa, truy vấn, tìm kiếm/lọc, import/export sơ bộ), thực hiện business rules.
   - `Unit & Integration Tests` (`tests/`): Đảm bảo độ bao phủ > 80% (mục tiêu > 90%), kiểm tra mọi edge case, constraint, và audit an toàn dữ liệu log.
2. **Quy tắc tuyệt đối (Critical Project Rule)**:
   - **Tuyệt đối KHÔNG comment (`#`) vào bất kỳ file code (`.py`) nào**. Mã nguồn phải tự giải thích bằng strict typing, naming convention rõ ràng và modular design.
   - Chỉ được viết tài liệu, giải thích bằng markdown trong `docs/`.
3. **SQLite & Data Invariants**:
   - `identifier` bắt buộc chuẩn hóa: `strip().lower()` và bảo toàn tính duy nhất (`COLLATE NOCASE`, `UNIQUE`).
   - `balance_amount` khi chưa có dữ liệu phải giữ nguyên `None` (`NULL`), tuyệt đối không tự suy diễn thành `0.00`.
   - `balance_currency` chuẩn ISO-4217 (3 ký tự viết hoa: `USD`, `VND`, `EUR`, ...).
   - `ON DELETE CASCADE` tự động dọn dẹp các bản ghi liên quan trong `sync_account_errors`.
   - Không lưu plaintext mật khẩu; token mã hóa qua DPAPI scope `CurrentUser`. Mọi log/exception message qua `Sanitizer`.

---

## 2. HIỆN TRẠNG MÃ NGUỒN & PHẠM VI CẦN BỔ SUNG (GAP ANALYSIS)

### 2.1. Đã có sẵn (Baseline):
- **Core Domain**:
  - `entities.py`: `Account`, `SyncBatch`, `SyncAccountError`, `AccountBalanceUpdateDTO`.
  - `value_objects.py`: `AuthState`, `SyncStatus`, `TriggerType`, `BatchStatus`, `BalanceSource`, `ViewState`.
  - `exceptions.py`: `AppError`, `ValidationError`, `AccountDuplicateError`, `PersistenceError`, `RecordNotFoundError`, `SecurityError`, `BalanceApiError`.
  - `protocols.py`: `AccountRepositoryProtocol` (khai báo các phương thức CRUD cơ bản: `get_by_id`, `get_by_identifier`, `list_all`, `create`, `update`, `delete`, `delete_bulk`).
- **Infrastructure**:
  - `sqlite_account_repo.py`: Đã có các hàm CRUD cơ bản trên `AccountRepositoryProtocol`.
  - `connection.py` & `migrations.py`: Đã thiết lập 7 PRAGMAs chuẩn SQLite WAL và khởi tạo schema version 1.
  - `sanitizer.py` & `dpapi_store.py`: Đã hỗ trợ che giấu log và mã hóa token.

### 2.2. Các khoảng trống cần bổ sung (Gaps to Implement for Complete CRUD):
1. **Core Domain**:
   - Thiếu DTOs chuyên biệt cho Use Cases:
     - `AccountCreateDTO`: DTO nhận dữ liệu đầu vào để tạo tài khoản (identifier, display_name, note, tags).
     - `AccountUpdateDTO`: DTO nhận dữ liệu đầu vào để cập nhật thông tin người dùng (display_name, note, tags).
     - `AccountFilterDTO`: DTO phục vụ tìm kiếm, lọc theo `search_query` (email/display_name), `sync_status`, `auth_state`, `tag`.
   - Cần bổ sung phương thức tìm kiếm/lọc trên `AccountRepositoryProtocol` (`search_and_filter`).
2. **Infrastructure Layer (`SqliteAccountRepository`)**:
   - Bổ sung phương thức `search_and_filter(filter_dto: AccountFilterDTO) -> list[Account]`: Thực hiện truy vấn động với parameterized SQL an toàn chống SQL Injection.
   - Bổ sung phương thức kiểm tra tồn tại `exists_by_identifier(identifier: str, exclude_id: int | None = None) -> bool`.
   - Bổ sung helper phân trang/giới hạn an toàn (tối đa 1.000 bản ghi theo PRD).
3. **Application / Service Layer (`src/xbox_manager/services/account_service.py`)**:
   - Hiện tại thư mục `src/xbox_manager/services/` chỉ có file rỗng `__init__.py`.
   - Cần xây dựng toàn diện `AccountService` điều phối các nghiệp vụ:
     - `create_account(dto: AccountCreateDTO) -> Account`: Kiểm tra validation, chuẩn hóa identifier, kiểm tra trùng lặp, gọi repository persist, sanitize log.
     - `get_account(account_id: int) -> Account`: Lấy tài khoản theo ID, ném `RecordNotFoundError` nếu không tồn tại.
     - `get_by_identifier(identifier: str) -> Account | None`: Lấy tài khoản theo identifier chuẩn hóa.
     - `list_accounts() -> list[Account]`: Lấy danh sách tất cả tài khoản.
     - `search_accounts(filter_dto: AccountFilterDTO) -> list[Account]`: Tìm kiếm và lọc danh sách tài khoản theo từ khóa, tags, trạng thái đồng bộ, trạng thái xác thực.
     - `update_account_info(account_id: int, dto: AccountUpdateDTO) -> Account`: Cập nhật thông tin quản lý (display_name, note, tags), giữ nguyên các trường bảo mật/số dư.
     - `delete_account(account_id: int) -> bool`: Xóa đơn tài khoản với cascade dọn dẹp lỗi.
     - `delete_accounts_bulk(account_ids: list[int]) -> int`: Xóa hàng loạt nhiều tài khoản an toàn trong 1 transaction.
     - `update_auth_credentials(account_id: int, token_bytes: bytes) -> Account`: Tích hợp `SecretStoreProtocol`, mã hóa token qua DPAPI và cập nhật `encrypted_secret_blob` cùng `auth_state = AUTHENTICATED`.
     - `clear_auth_credentials(account_id: int) -> Account`: Thu hồi thông tin xác thực, xóa secret blob, chuyển `auth_state = NOT_AUTHENTICATED`.
4. **Hệ thống Kiểm thử (Tests)**:
   - `tests/unit/test_account_service.py`: Kiểm thử độc lập `AccountService` với mock repository và mock secret store (đạt 100% test coverage cho service layer).
   - `tests/integration/test_account_service_integration.py`: Kiểm thử tích hợp toàn bộ luồng Use Case kết hợp SQLite WAL thật và DPAPI fallback store.
   - Bổ sung test cases tìm kiếm/lọc động trong `tests/integration/test_sqlite_account_repo.py`.

---

## 3. CHI TIẾT THIẾT KẾ CÁC THÀNH PHẦN (COMPONENT SPECIFICATION)

### 3.1. Phân tầng Core Domain (`src/xbox_manager/core/`)

#### 3.1.1. Bổ sung DTOs trong `src/xbox_manager/core/entities.py`
Xây dựng các DTOs bất biến (`frozen=True, slots=True`) để truyền dữ liệu sạch giữa tầng UI/Controller và Service:

```python
@dataclass(slots=True, frozen=True)
class AccountCreateDTO:
    identifier: str
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None


@dataclass(slots=True, frozen=True)
class AccountUpdateDTO:
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None


@dataclass(slots=True, frozen=True)
class AccountFilterDTO:
    search_query: str | None = None
    sync_status: SyncStatus | None = None
    auth_state: AuthState | None = None
    tag: str | None = None
```

#### 3.1.2. Mở rộng `AccountRepositoryProtocol` trong `src/xbox_manager/core/protocols.py`
Cập nhật interface repository để hỗ trợ tìm kiếm nâng cao:
```python
class AccountRepositoryProtocol(Protocol):
    # Các method đã có: get_by_id, get_by_identifier, list_all, create, update, delete, delete_bulk...

    def search_and_filter(self, filter_dto: AccountFilterDTO) -> list[Account]: ...

    def exists_by_identifier(self, identifier: str, exclude_id: int | None = None) -> bool: ...
```

#### 3.1.3. Bổ sung Exceptions trong `src/xbox_manager/core/exceptions.py` (nếu cần)
- `InvalidIdentifierError(ValidationError)`: Khi identifier rỗng hoặc định dạng không hợp lệ.
- `AccountLimitExceededError(ValidationError)`: Khi tổng số tài khoản vượt quá giới hạn 1.000 của MVP (theo FR-01).

---

### 3.2. Phân tầng Infrastructure Layer (`src/xbox_manager/infrastructure/`)

#### 3.2.1. Cập nhật `SqliteAccountRepository` trong `sqlite_account_repo.py`
1. **Phương thức `exists_by_identifier(identifier: str, exclude_id: int | None = None) -> bool`**:
   - Truy vấn:
     `SELECT 1 FROM accounts WHERE identifier = ? COLLATE NOCASE [AND id != ?] LIMIT 1;`
   - Trả về `True` nếu đã tồn tại bản ghi.
2. **Phương thức `search_and_filter(filter_dto: AccountFilterDTO) -> list[Account]`**:
   - Xây dựng câu lệnh `WHERE` động kết hợp danh sách tham số `params`:
     - Nếu có `search_query`: lọc theo `(identifier LIKE ? ESCAPE '\' OR display_name LIKE ? ESCAPE '\' OR note LIKE ? ESCAPE '\')`.
     - Nếu có `sync_status`: `last_sync_status = ?`.
     - Nếu có `auth_state`: `auth_state = ?`.
     - Nếu có `tag`: `(tags LIKE ? ESCAPE '\' OR tags = ?)`.
   - Luôn sắp xếp: `ORDER BY id ASC`.
   - Thực thi với cursor an toàn, đảm bảo sanitize tham số đầu vào.

---

### 3.3. Phân tầng Application / Service Layer (`src/xbox_manager/services/`)

Tạo mới module `src/xbox_manager/services/account_service.py` với lớp `AccountService`.

#### 3.3.1. Dependency Injection:
`AccountService` nhận 2 interface thông qua `__init__`:
- `repository: AccountRepositoryProtocol`
- `secret_store: SecretStoreProtocol`

#### 3.3.2. Chi tiết các Use Case Methods:

1. **`create_account(dto: AccountCreateDTO) -> Account`**:
   - **Bước 1 (Validate)**:
     - Kiểm tra `dto.identifier`: không được rỗng sau khi `strip()`. Ném `InvalidIdentifierError` nếu rỗng.
     - Kiểm tra độ dài `tags`, `note`, `display_name` (giới hạn an toàn, ví dụ: identifier ≤ 255 ký tự).
   - **Bước 2 (Kiểm tra giới hạn MVP 1.000 tài khoản)**:
     - Kiểm tra tổng số lượng tài khoản hiện tại. Nếu `len(self._repo.list_all()) >= 1000`, ném `AccountLimitExceededError`.
   - **Bước 3 (Kiểm tra trùng lặp)**:
     - Chuẩn hóa: `norm_id = dto.identifier.strip().lower()`.
     - Gọi `self._repo.exists_by_identifier(norm_id)`. Nếu `True`, ném `AccountDuplicateError(f"Account with identifier '{norm_id}' already exists.")`.
   - **Bước 4 (Khởi tạo Entity & Lưu CSDL)**:
     - Tạo instance `Account` với các giá trị mặc định: `balance_amount=None`, `balance_currency=None`, `auth_state=AuthState.NOT_AUTHENTICATED`, `last_sync_status=SyncStatus.IDLE`.
     - Gọi `self._repo.create(account)`.
   - **Bước 5 (Logging an toàn)**:
     - Log info bằng `sanitize_email(account.identifier)`: tuyệt đối không log raw email hoặc thông tin nhạy cảm.
     - Trả về đối tượng `Account` đã có ID sinh tự động.

2. **`get_account(account_id: int) -> Account`**:
   - Gọi `self._repo.get_by_id(account_id)`.
   - Nếu trả về `None`, ném `RecordNotFoundError(f"Account with id {account_id} not found.")`.
   - Trả về `Account`.

3. **`get_by_identifier(identifier: str) -> Account | None`**:
   - Chuẩn hóa chuỗi tìm kiếm: `norm_id = identifier.strip().lower()`.
   - Gọi `self._repo.get_by_identifier(norm_id)`.

4. **`list_accounts() -> list[Account]`**:
   - Gọi `self._repo.list_all()`.

5. **`search_accounts(filter_dto: AccountFilterDTO) -> list[Account]`**:
   - Gọi `self._repo.search_and_filter(filter_dto)`.

6. **`update_account_info(account_id: int, dto: AccountUpdateDTO) -> Account`**:
   - Lấy account hiện tại: `account = self.get_account(account_id)`.
   - Cập nhật các trường thông tin người dùng quản lý:
     - `account.display_name = dto.display_name`
     - `account.note = dto.note`
     - `account.tags = dto.tags`
   - Giữ nguyên các trường hệ thống/xác thực/số dư (`balance_amount`, `balance_currency`, `encrypted_secret_blob`, `auth_state`, v.v.).
   - Gọi `self._repo.update(account)`.
   - Trả về `account` đã cập nhật.

7. **`delete_account(account_id: int) -> bool`**:
   - Kiểm tra sự tồn tại qua `self.get_account(account_id)`.
   - Gọi `self._repo.delete(account_id)`.
   - Xóa bỏ credential liên quan (nếu secret store cần dọn dẹp).
   - Log info qua sanitizer.
   - Trả về `True`.

8. **`delete_accounts_bulk(account_ids: list[int]) -> int`**:
   - Nếu `account_ids` rỗng, trả về 0.
   - Lọc các ID hợp lệ, gọi `self._repo.delete_bulk(account_ids)`.
   - Trả về số lượng bản ghi đã xóa thành công.

9. **`update_auth_credentials(account_id: int, token_bytes: bytes) -> Account`**:
   - Kiểm tra `token_bytes`: không được rỗng.
   - Lấy account hiện tại qua `self.get_account(account_id)`.
   - Gọi `encrypted_blob = self._secret_store.encrypt(token_bytes)`.
   - Cập nhật:
     - `account.encrypted_secret_blob = encrypted_blob`
     - `account.auth_state = AuthState.AUTHENTICATED`
   - Gọi `self._repo.update(account)`.
   - Trả về `account`.

10. **`clear_auth_credentials(account_id: int) -> Account`**:
    - Lấy account hiện tại qua `self.get_account(account_id)`.
    - Cập nhật:
      - `account.encrypted_secret_blob = None`
      - `account.auth_state = AuthState.NOT_AUTHENTICATED`
    - Gọi `self._repo.update(account)`.
    - Trả về `account`.

---

## 4. QUY TRÌNH KIỂM THỬ TOÀN DIỆN (TESTING SPECIFICATION)

### 4.1. Unit Tests (`tests/unit/test_account_service.py`)
Sử dụng Fake/Mock Repository triển khai `AccountRepositoryProtocol` và `mock_secret_store`:
1. `test_create_account_success`: Tạo tài khoản mới thành công, kiểm tra normalization email, default values.
2. `test_create_account_empty_identifier_raises_validation_error`: Kiểm tra validation email rỗng hoặc chỉ có khoảng trắng.
3. `test_create_account_duplicate_identifier_raises_duplicate_error`: Kiểm tra chặn trùng lặp không phân biệt hoa thường (`user@outlook.com` vs `USER@outlook.com`).
4. `test_create_account_limit_exceeded_raises_error`: Tạo tới tài khoản thứ 1.001 phải ném `AccountLimitExceededError`.
5. `test_get_account_found_and_not_found`: Kiểm tra lấy tài khoản tồn tại và ném `RecordNotFoundError` khi ID không tồn tại.
6. `test_update_account_info_only_modifies_user_fields`: Kiểm tra chỉ sửa display_name, note, tags; không làm thay đổi auth_state hoặc balance.
7. `test_delete_account_success_and_not_found`: Kiểm tra xóa đơn lẻ thành công và xóa ID không tồn tại.
8. `test_delete_accounts_bulk`: Kiểm tra xóa nhiều ID cùng lúc và xử lý danh sách rỗng.
9. `test_update_and_clear_auth_credentials`: Kiểm tra mã hóa blob khi lưu token và làm sạch blob khi clear credentials.
10. `test_search_accounts_with_various_filters`: Kiểm tra gọi filter với các tổ hợp query, status, tags.

### 4.2. Integration Tests (`tests/integration/test_account_service_integration.py`)
Chạy trực tiếp với `in_memory_db` SQLite WAL và `DevFallbackSecretStore`:
1. `test_account_lifecycle_end_to_end`: Chu trình Create -> Get -> Update Info -> Update Token -> Clear Token -> Delete.
2. `test_cascading_delete_removes_errors_on_account_service_delete`: Đảm bảo khi `AccountService.delete_account` được gọi, SQLite `ON DELETE CASCADE` tự động xóa sạch các bản ghi lỗi trong `sync_account_errors`.
3. `test_concurrent_search_and_filter_in_sqlite`: Kiểm tra các câu truy vấn phức hợp (LIKE ESCAPE, multi-column search) trên SQLite thật.
4. `test_balance_invariants_preserved`: Đảm bảo qua toàn bộ các thao tác CRUD của `AccountService`, `balance_amount = None` không bao giờ bị chuyển hóa thành `0.0`.

---

## 5. CÁC BƯỚC THỰC HIỆN TUẦN TỰ (STEP-BY-STEP EXECUTION ROADMAP)

| Bước | Mô tả chi tiết | Các file tác động | Tiêu chí hoàn thành (Exit Criteria) |
| :--- | :--- | :--- | :--- |
| **Bước 1** | Bổ sung DTOs & Custom Exceptions | `src/xbox_manager/core/entities.py`<br>`src/xbox_manager/core/exceptions.py` | Thêm `AccountCreateDTO`, `AccountUpdateDTO`, `AccountFilterDTO`, `InvalidIdentifierError`, `AccountLimitExceededError`. Type hints strictly check pass. |
| **Bước 2** | Mở rộng Protocol & Repository Queries | `src/xbox_manager/core/protocols.py`<br>`src/xbox_manager/infrastructure/db/sqlite_account_repo.py` | Hiện thực `search_and_filter` và `exists_by_identifier` trong `SqliteAccountRepository`. Test repo integration pass 100%. |
| **Bước 3** | Hiện thực hóa Use Cases `AccountService` | `src/xbox_manager/services/account_service.py`<br>`src/xbox_manager/services/__init__.py` | Xây dựng đầy đủ 10 nghiệp vụ CRUD, validation, DPAPI secret management, safe logging. |
| **Bước 4** | Xây dựng bộ Unit Tests cho Service | `tests/unit/test_account_service.py` | 100% test cases cho `AccountService` đạt PASSED; không có comment (#) trong code test. |
| **Bước 5** | Xây dựng bộ Integration Tests cho Service | `tests/integration/test_account_service_integration.py` | Kiểm thử tích hợp trọn vẹn với SQLite WAL và secret store đạt PASSED. |
| **Bước 6** | Kiểm tra chất lượng & Quality Gates | Toàn bộ dự án | `uv run ruff check` pass<br>`uv run ruff format --check` pass<br>`uv run mypy src/` pass<br>`uv run pytest -v --cov=xbox_manager --cov-fail-under=80` pass (> 85% coverage). |

---

## 6. QUY TẮC BẮT BUỘC TRONG QUÁ TRÌNH PHÁT TRIỂN (DEVELOPMENT RULES)

1. **Tuyệt đối không comment (`#`) vào file code**:
   - Tất cả các file mã nguồn mới (`account_service.py`, `test_account_service.py`, v.v.) và các file sửa đổi không được phép chứa bất kỳ ký tự comment `#` nào (kể cả inline comment, comment giải thích, hay TODO).
   - Mô tả mục đích module/lớp/hàm bằng Docstrings Python chuẩn (`"""Docstring"""`).
2. **Tuân thủ quy ước đặt tên (Naming Convention)**:
   - Biến/hàm: `snake_case`, rõ nghĩa, tự giải thích (ví dụ: `normalized_identifier`, `is_duplicate`).
   - Lớp: `PascalCase` (`AccountService`, `AccountCreateDTO`).
   - Hằng số: `UPPER_SNAKE_CASE` (`MAX_ACCOUNT_LIMIT = 1000`).
3. **Strict Typing**:
   - Mọi hàm, phương thức đều phải có type hint đầy đủ cho tất cả tham số và giá trị trả về (`-> Account`, `-> list[Account]`, `-> None`).
   - Không dùng `Any`.
4. **An toàn dữ liệu & Logging**:
   - Mọi log ghi nhận hành động liên quan tới tài khoản đều phải được bọc qua hàm làm sạch: `mask_email(identifier)`.
   - Tuyệt đối không log token, mật khẩu, payload nhạy cảm.
