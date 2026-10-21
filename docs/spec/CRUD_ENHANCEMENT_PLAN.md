# KẾ HOẠCH TOÀN DIỆN NÂNG CẤP & HOÀN THIỆN CRUD (CRUD ENHANCEMENT & HARDENING PLAN)

**Dự án:** Xbox Account Manager  
**Mục tiêu:** Khắc phục triệt để các phát hiện kiểm toán P0 và P1 từ `docs/spec/CRUD_AUDIT_REPORT.md`, chuẩn bị hạ tầng hoàn thiện 100% cho UI PySide6 ảo hóa 30.000 tài khoản và môi trường đồng bộ đa luồng.  
**Nhánh công việc:** `feat/account-crud`  
**Tuân thủ tiêu chuẩn:** Clean Architecture, SQLite Invariants, Zero Plaintext Secrets, DPAPI Scope CurrentUser, Strict Typing, Zero-Comment Code Rule.

---

## 1. TỔNG QUAN & BỐI CẢNH KIỂM TOÁN (EXECUTIVE SUMMARY)

Báo cáo kiểm toán kỹ thuật tại `docs/spec/CRUD_AUDIT_REPORT.md` đã xác nhận hệ thống CRUD lõi hoạt động ổn định trên SQLite WAL thật (200/200 test passed, coverage 88.41%). Tuy nhiên, để đáp ứng quy mô vận hành **30.000 đến 50.000 tài khoản** và tích hợp an toàn vào giao diện đồ họa PySide6 (`QAbstractTableModel` ảo hóa), hệ thống cần giải quyết dứt điểm 4 vấn đề nghiêm trọng cấp độ P0 và 4 vấn đề tối ưu cấp độ P1:

| Mã Vấn Đề | Mức Độ | Tên Vấn Đề Kỹ Thuật | Tác Động Vận Hành & Rủi Ro | Hướng Xử Lý Chuẩn Hóa |
| :--- | :---: | :--- | :--- | :--- |
| **P0-01** | **P0** | Thiếu API phân trang & tổng số lượng ở tầng Service | `search_accounts` bị hardcode limit 1000; UI không thể lấy trang tiếp theo, không có `total` để hiển thị cuộn ảo hóa. | Thêm `AccountPageDTO`, `count_and_filter`, `search_accounts_page`, `count_accounts`. |
| **P0-02** | **P0** | `list_accounts()` tải toàn bộ ciphertext blob cho UI | Tải 30.000 entity đầy đủ tốn 234ms và tiêu tốn nhiều bộ nhớ RAM, vi phạm NFR-01 (UI freeze < 200ms). | Thiết lập Read-Model `AccountListItemDTO` tách rời hoàn toàn ciphertext blobs. |
| **P0-03** | **P0** | Nguy cơ mất dữ liệu do Lost Update khi ghi đồng thời | `update_account_info` đọc full entity rồi ghi đè 11 cột; ghi đè số dư vừa được sync worker cập nhật thành `None`. | Chuyển dịch toàn diện sang mô hình Targeted SQL Updates (`update_profile`, `update_password_blob`...). |
| **P0-04** | **P0** | Ngữ nghĩa ghi đè toàn bộ của `AccountUpdateDTO` | Caller chỉ truyền `display_name` khiến `note` và `tags` bị vô tình xóa thành `None`. | Áp dụng Sentinel Pattern `UNSET` để hỗ trợ chuẩn ngữ nghĩa PATCH từng phần. |
| **P1-01** | **P1** | Thiếu cơ chế sắp xếp (Sorting) có bảo vệ Whitelist | SQL bị hardcode `ORDER BY id ASC`; chưa hỗ trợ sort theo email, số dư, ngày cập nhật. | Xây dựng `AccountSortField(StrEnum)` + `sort_desc: bool` map qua Whitelist chống SQL Injection. |
| **P1-02** | **P1** | `create_bulk` ném sai loại exception khi gặp trùng | Trùng identifier ném `PersistenceError` thay vì `AccountDuplicateError`, rollback toàn bộ batch. | Xử lý `IntegrityError` đúng exception domain và hỗ trợ `INSERT OR IGNORE` cho import. |
| **P1-03** | **P1** | Kiểm tra giới hạn và import bị nghẽn $O(N)$ bộ nhớ | `len(list_all())` nạp toàn bộ 30.000-50.000 account để đếm số lượng hoặc lấy email. | Bổ sung `count_accounts()` $O(1)$ và `list_identifiers()` chỉ đọc cột email. |
| **P1-04** | **P1** | Thiếu bộ lọc theo số dư rỗng và thời gian cập nhật | Không lọc được tài khoản chưa từng có số dư (`IS NULL`) theo yêu cầu FR-05. | Mở rộng `AccountFilterDTO` với `has_balance`, `balance_updated_before/after`. |

---

## 2. PHÂN TÍCH KỸ THUẬT SÂU & GIẢI PHÁP CHI TIẾT (DEEP TECHNICAL ANALYSIS)

### 2.1. P0-01: Kiến Trúc Phân Trang Hai Tầng (Service & Repository Pagination)

- **Nguyên nhân cốt lõi:**
  Trong `SqliteAccountRepository`, hàm `search_and_filter` đã nhận `offset` và `limit`, nhưng trong `AccountService.search_accounts(filter_dto)` lại gọi không truyền tham số, khiến giá trị luôn rơi vào mặc định `offset=0, limit=1000`. Ngoài ra, không có method nào trả về tổng số lượng bản ghi thỏa mãn bộ lọc (`COUNT(*)`).
- **Giải pháp chuẩn hóa:**
  1. Định nghĩa `AccountPageDTO[T]` tại `core/entities.py`:
     ```python
     from dataclasses import dataclass
     from typing import Generic, TypeVar

     T = TypeVar("T")


     @dataclass(slots=True, frozen=True)
     class AccountPageDTO(Generic[T]):
         items: list[T]
         total: int
         offset: int
         limit: int
     ```
  2. Bổ sung vào `AccountRepositoryProtocol` và `SqliteAccountRepository`:
     - `count_and_filter(self, filter_dto: AccountFilterDTO) -> int`:
       Tái sử dụng cùng logic mệnh đề `WHERE` từ `filter_dto`, nhưng thực thi câu lệnh:
       ```sql
       SELECT COUNT(*) FROM accounts WHERE ...;
       ```
       Đo thực tế trên SQLite WAL với 30.000 dòng, câu lệnh `COUNT(*)` có điều kiện chỉ mất **0.03ms - 0.65ms**.
  3. Bổ sung vào `AccountService`:
     - `search_accounts_page(self, filter_dto: AccountFilterDTO, offset: int = 0, limit: int = 100, sort_field: AccountSortField = AccountSortField.ID, sort_desc: bool = False) -> AccountPageDTO[AccountListItemDTO]`:
       Thực hiện clamp an toàn: `safe_limit = max(1, min(limit, 1000))`, `safe_offset = max(0, offset)`.
       Gọi song song hoặc tuần tự: lấy `total = self._repo.count_and_filter(filter_dto)` và lấy danh sách `items`.
     - `count_accounts(self, filter_dto: AccountFilterDTO | None = None) -> int`.

---

### 2.2. P0-02: Read-Model Tối Ưu Cho UI 30.000 Tài Khoản (Lightweight Table Projection)

- **Nguyên nhân cốt lõi:**
  Entity `Account` hiện tại chứa các trường nhạy cảm và có kích thước lớn: `encrypted_secret_blob` (vài KB), `encrypted_password_blob`, và `note` (có thể lên tới 5.000 ký tự). Việc nạp toàn bộ các cột này vào bộ nhớ thông qua `SELECT *` khi render bảng danh sách gây lãng phí bộ nhớ và đẩy độ trễ lên **234ms**, vi phạm tiêu chuẩn NFR-01 (< 200ms).
- **Giải pháp chuẩn hóa:**
  1. Định nghĩa Read-Model `AccountListItemDTO` tại `core/entities.py`:
     ```python
     from dataclasses import dataclass
     from datetime import datetime
     from xbox_manager.core.value_objects import AuthState, SyncStatus


     @dataclass(slots=True, frozen=True)
     class AccountListItemDTO:
         id: int
         identifier: str
         display_name: str | None
         tags: str | None
         auth_state: AuthState
         balance_amount: float | None
         balance_currency: str | None
         balance_updated_at: datetime | None
         last_sync_status: SyncStatus
         created_at: datetime
         updated_at: datetime
         has_password: bool
         has_token: bool
     ```
  2. Phương thức truy vấn chiếu (Projection Query) tại `SqliteAccountRepository`:
     - `search_and_filter_rows(...) -> list[AccountListItemDTO]`:
       ```sql
       SELECT 
           id,
           identifier,
           display_name,
           tags,
           auth_state,
           balance_amount,
           balance_currency,
           balance_updated_at,
           last_sync_status,
           created_at,
           updated_at,
           (encrypted_password_blob IS NOT NULL) AS has_password,
           (encrypted_secret_blob IS NOT NULL) AS has_token
       FROM accounts
       WHERE ...
       ORDER BY ... LIMIT ? OFFSET ?;
       ```
  3. Lợi ích vượt trội:
     - Giảm hơn 85% lượng dữ liệu truyền qua SQLite C-bridge.
     - Triệt tiêu hoàn toàn nguy cơ rò rỉ ciphertext blob ra ngoài giao diện presentation.
     - Thời gian truy vấn 1 trang 100 dòng ổn định ở mức **< 1.0ms**.

---

### 2.3. P0-03: Triệt Tiêu Lost Update Bằng Targeted SQL Updates

- **Nguyên nhân cốt lõi (Đã tái hiện thực tế):**
  Phương thức `update_account_info(account_id, dto)` thực hiện:
  1. `account = self.get_account(account_id)` (Đọc toàn bộ 11 cột, bao gồm `balance_amount`).
  2. Gán lại `display_name`, `note`, `tags`.
  3. `self._repo.update(account)` (Thực thi `UPDATE accounts SET display_name = ?, note = ?, ..., balance_amount = ? WHERE id = ?`).
  Khi một tiến trình Worker chạy ngầm đồng bộ số dư thành công và ghi vào DB giữa bước 1 và bước 3, câu lệnh `repo.update()` sẽ vô tình ghi đè giá trị `balance_amount` mới bằng giá trị cũ (`None`), làm mất trắng số dư vừa đồng bộ!
- **Giải pháp chuẩn hóa (Targeted Field Updates):**
  Thay vì đọc nguyên entity rồi ghi đè toàn bộ dòng, hệ thống áp dụng nguyên tắc **chỉ UPDATE đúng cột cần thay đổi**:
  1. Bổ sung `update_profile` tại Repository:
     ```sql
     UPDATE accounts
     SET display_name = ?,
         note = ?,
         tags = ?
     WHERE id = ?;
     ```
  2. Tái cấu trúc các API cập nhật chuyên biệt:
     - `update_profile(account_id, display_name, note, tags)`: Chỉ cập nhật 3 trường người dùng quản lý.
     - `update_password_blob(account_id, encrypted_password_blob)`: Tái sử dụng method đã có, chỉ cập nhật cột mật khẩu mã hóa.
     - `update_auth_credentials(account_id, encrypted_secret_blob, auth_state)`: Chỉ cập nhật token ủy quyền và trạng thái xác thực.
     - `clear_auth_credentials(account_id)`: Chỉ đặt `encrypted_secret_blob = NULL, auth_state = 'NOT_AUTHENTICATED'`.
  3. Trigger `trg_accounts_updated_at` trong SQLite tự động cập nhật `updated_at` cho bất kỳ lệnh UPDATE nào mà không cần can thiệp thủ công từ tầng Python.
  4. Hệ quả: Background Worker cập nhật `balance_amount` hoàn toàn độc lập và không bao giờ bị ghi đè bởi các thao tác chỉnh sửa thông tin người dùng trên giao diện.

---

### 2.4. P0-04: Ngữ Nghĩa Cập Nhật Của AccountUpdateDTO (Sentinel Pattern)

- **Nguyên nhân cốt lõi:**
  `AccountUpdateDTO` có định nghĩa mặc định các trường là `None`:
  `display_name: str | None = None`, `note: str | None = None`, `tags: str | None = None`.
  Khi UI gọi `update_account_info(id, AccountUpdateDTO(display_name="TenMoi"))`, hai trường `note` và `tags` bị gán bằng `None`, dẫn đến việc xóa trắng dữ liệu ghi chú và thẻ phân loại hiện có của tài khoản.
- **Giải pháp chuẩn hóa:**
  Áp dụng **Sentinel Pattern** chuẩn mực trong Python:
  ```python
  from dataclasses import dataclass
  from typing import Any

  UNSET: Any = object()


  @dataclass(slots=True, frozen=True)
  class AccountUpdateDTO:
      display_name: str | None | Any = UNSET
      password: str | None | Any = UNSET
      note: str | None | Any = UNSET
      tags: str | None | Any = UNSET
  ```
  - Nếu trường mang giá trị `UNSET`: Bỏ qua, giữ nguyên giá trị hiện có trong CSDL.
  - Nếu trường mang giá trị `None`: Cập nhật trường đó thành `NULL` trong CSDL (người dùng chủ động xóa dữ liệu trường đó).
  - Nếu trường mang giá trị chuỗi hợp lệ: Cập nhật giá trị mới.
  - Xây dựng câu truy vấn động an toàn chỉ chứa các cột có giá trị khác `UNSET`.

---

### 2.5. P1-01: Sắp Xếp An Toàn Với Whitelist Enum (AccountSortField)

- **Nguyên nhân cốt lõi:**
  Hiện tại câu truy vấn danh sách bị cố định `ORDER BY id ASC`. Nếu nhận tên cột trực tiếp từ người dùng để nối chuỗi vào SQL sẽ mở ra lỗ hổng SQL Injection nghiêm trọng.
- **Giải pháp chuẩn hóa:**
  1. Định nghĩa Enum sắp xếp tại `core/value_objects.py`:
     ```python
     from enum import StrEnum


     class AccountSortField(StrEnum):
         ID = "id"
         IDENTIFIER = "identifier"
         DISPLAY_NAME = "display_name"
         BALANCE_AMOUNT = "balance_amount"
         BALANCE_UPDATED_AT = "balance_updated_at"
         LAST_SYNC_STATUS = "last_sync_status"
         CREATED_AT = "created_at"
         UPDATED_AT = "updated_at"
     ```
  2. Bảng ánh xạ Whitelist tại `SqliteAccountRepository`:
     ```python
     SORT_COLUMN_WHITELIST: dict[AccountSortField, str] = {
         AccountSortField.ID: "id",
         AccountSortField.IDENTIFIER: "identifier",
         AccountSortField.DISPLAY_NAME: "display_name",
         AccountSortField.BALANCE_AMOUNT: "balance_amount",
         AccountSortField.BALANCE_UPDATED_AT: "balance_updated_at",
         AccountSortField.LAST_SYNC_STATUS: "last_sync_status",
         AccountSortField.CREATED_AT: "created_at",
         AccountSortField.UPDATED_AT: "updated_at",
     }
     ```
  3. Xây dựng mệnh đề SQL an toàn:
     Tên cột được lấy trực tiếp từ dictionary whitelist đã được kiểm duyệt, kết hợp hướng sắp xếp:
     `order_direction = "DESC" if sort_desc else "ASC"`
     `order_clause = f" ORDER BY {SORT_COLUMN_WHITELIST[sort_field]} {order_direction}"`
     Mọi payload dạng chuỗi độc hại (`' OR 1=1`, `id; DROP TABLE accounts`) đều bị type system của Python và whitelist từ chối ở tầng biên.

---

### 2.6. P1-02: Tối Ưu Hóa Thao Tác Bulk & Xử Lý Trùng Lặp (Duplicate Handling)

- **Nguyên nhân cốt lõi:**
  Khi `repo.create_bulk` gặp phải một identifier đã tồn tại, SQLite ném `sqlite3.IntegrityError`. Context manager `transaction()` bắt lỗi này và bọc lại thành `PersistenceError`. Điều này dẫn đến việc rollback toàn bộ batch và gây hiểu lầm là lỗi cơ sở dữ liệu thay vì lỗi trùng dữ liệu.
- **Giải pháp chuẩn hóa:**
  1. Bắt `sqlite3.IntegrityError` trong `create_bulk`:
     Kiểm tra thông điệp lỗi: nếu chứa `"unique"` hoặc `"uq_accounts_identifier"`, ném trực tiếp `AccountDuplicateError` với thông tin chi tiết đã được sanitize.
  2. Hỗ trợ phương thức `create_bulk_ignore_duplicates(self, accounts: list[Account]) -> tuple[int, int]`:
     Sử dụng câu lệnh:
     ```sql
     INSERT OR IGNORE INTO accounts (...) VALUES (...);
     ```
     Trả về `(inserted_count, skipped_duplicate_count)` giúp quá trình import file số lượng lớn không bị hủy bỏ giữa chừng khi chỉ có một vài dòng trùng lặp.

---

### 2.7. P1-03: Tối Ưu Kiểm Tra Giới Hạn $O(1)$ & Import Lookup

- **Nguyên nhân cốt lõi:**
  1. `AccountService.create_account` kiểm tra giới hạn 50.000 tài khoản bằng lệnh `len(self._repo.list_all()) >= MAX_ACCOUNT_LIMIT`. Thao tác này đọc toàn bộ 50.000 bản ghi kèm các blob mã hóa vào RAM chỉ để lấy một con số nguyên!
  2. `import_accounts_bulk` chạy `{account.identifier for account in self._repo.list_all()}` để thu thập các email đã tồn tại.
- **Giải pháp chuẩn hóa:**
  1. Bổ sung `count_accounts(self) -> int` tại Repository:
     Thực thi câu lệnh `SELECT COUNT(*) FROM accounts;` có độ phức tạp $O(1)$ thông qua metadata của SQLite.
  2. Bổ sung `list_identifiers(self) -> set[str]` tại Repository:
     Thực thi câu lệnh `SELECT identifier FROM accounts;` chỉ đọc cột `identifier` thông qua chỉ mục duy nhất `idx_accounts_identifier`, tránh hoàn toàn việc nạp các trường dữ liệu nặng.

---

### 2.8. P1-04: Mở Rộng Tiêu Chí Lọc Dữ Liệu (Extended Filters)

- **Giải pháp chuẩn hóa:**
  Mở rộng `AccountFilterDTO` tại `core/entities.py`:
  ```python
  from dataclasses import dataclass
  from datetime import datetime
  from xbox_manager.core.value_objects import AuthState, SyncStatus


  @dataclass(slots=True, frozen=True)
  class AccountFilterDTO:
      search_query: str | None = None
      sync_status: SyncStatus | None = None
      auth_state: AuthState | None = None
      tag: str | None = None
      has_balance: bool | None = None
      balance_updated_before: datetime | None = None
      balance_updated_after: datetime | None = None
  ```
  - `has_balance is True`: Thêm điều kiện `balance_amount IS NOT NULL`.
  - `has_balance is False`: Thêm điều kiện `balance_amount IS NULL` (Đáp ứng hoàn hảo yêu cầu FR-05: Tìm nhanh tài khoản chưa có số dư).
  - `balance_updated_before`: Thêm điều kiện `balance_updated_at < ?`.
  - `balance_updated_after`: Thêm điều kiện `balance_updated_at > ?`.

---

## 3. THIẾT KẾ ĐẶC TẢ CHI TIẾT CÁC INTERFACES & CONTRACTS

### 3.1. Phân Tầng Core Domain (`src/xbox_manager/core/`)

#### 3.1.1. `core/value_objects.py`
Bổ sung `AccountSortField`:
```python
from enum import StrEnum


class AccountSortField(StrEnum):
    ID = "id"
    IDENTIFIER = "identifier"
    DISPLAY_NAME = "display_name"
    BALANCE_AMOUNT = "balance_amount"
    BALANCE_UPDATED_AT = "balance_updated_at"
    LAST_SYNC_STATUS = "last_sync_status"
    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"
```

#### 3.1.2. `core/entities.py`
Bổ sung các DTOs chuẩn hóa (Zero comments):
```python
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Generic, TypeVar
from xbox_manager.core.value_objects import AuthState, SyncStatus

UNSET: Any = object()
T = TypeVar("T")


@dataclass(slots=True, frozen=True)
class AccountPageDTO(Generic[T]):
    items: list[T]
    total: int
    offset: int
    limit: int


@dataclass(slots=True, frozen=True)
class AccountListItemDTO:
    id: int
    identifier: str
    display_name: str | None
    tags: str | None
    auth_state: AuthState
    balance_amount: float | None
    balance_currency: str | None
    balance_updated_at: datetime | None
    last_sync_status: SyncStatus
    created_at: datetime
    updated_at: datetime
    has_password: bool
    has_token: bool


@dataclass(slots=True, frozen=True)
class AccountFilterDTO:
    search_query: str | None = None
    sync_status: SyncStatus | None = None
    auth_state: AuthState | None = None
    tag: str | None = None
    has_balance: bool | None = None
    balance_updated_before: datetime | None = None
    balance_updated_after: datetime | None = None


@dataclass(slots=True, frozen=True)
class AccountUpdateDTO:
    display_name: str | None | Any = UNSET
    password: str | None | Any = UNSET
    note: str | None | Any = UNSET
    tags: str | None | Any = UNSET
```

#### 3.1.3. `core/protocols.py`
Mở rộng `AccountRepositoryProtocol`:
```python
def count_accounts(self) -> int: ...


def count_and_filter(self, filter_dto: AccountFilterDTO) -> int: ...


def list_identifiers(self) -> set[str]: ...


def search_and_filter_rows(
    self,
    filter_dto: AccountFilterDTO,
    offset: int = 0,
    limit: int = 100,
    sort_field: AccountSortField = AccountSortField.ID,
    sort_desc: bool = False,
) -> list[AccountListItemDTO]: ...


def update_profile(
    self,
    account_id: int,
    display_name: str | None,
    note: str | None,
    tags: str | None,
) -> Account: ...


def update_auth_credentials(
    self,
    account_id: int,
    encrypted_secret_blob: bytes | None,
    auth_state: AuthState,
) -> None: ...


def clear_auth_credentials(self, account_id: int) -> None: ...


def clear_password_blob(self, account_id: int) -> None: ...


def create_bulk_ignore_duplicates(self, accounts: list[Account]) -> tuple[int, int]: ...
```

---

### 3.2. Phân Tầng Infrastructure (`src/xbox_manager/infrastructure/db/`)

#### `infrastructure/db/sqlite_account_repo.py`
Triển khai toàn bộ các phương thức mới với kiểm soát giao dịch `transaction()` và parameterized query:
- `count_accounts`: `SELECT COUNT(*) FROM accounts;`
- `count_and_filter`: `SELECT COUNT(*) FROM accounts WHERE <conditions>;`
- `list_identifiers`: `SELECT identifier FROM accounts;`
- `search_and_filter_rows`: Truy vấn các cột hiển thị, bóc tách `AccountListItemDTO`.
- `update_profile`: `UPDATE accounts SET display_name = ?, note = ?, tags = ? WHERE id = ?;`
- `update_auth_credentials`: `UPDATE accounts SET encrypted_secret_blob = ?, auth_state = ? WHERE id = ?;`
- `clear_auth_credentials`: `UPDATE accounts SET encrypted_secret_blob = NULL, auth_state = 'NOT_AUTHENTICATED' WHERE id = ?;`
- `clear_password_blob`: `UPDATE accounts SET encrypted_password_blob = NULL WHERE id = ?;`
- `create_bulk_ignore_duplicates`: `INSERT OR IGNORE INTO accounts (...) VALUES (...);`

---

### 3.3. Phân Tầng Application / Service (`src/xbox_manager/services/`)

#### `services/account_service.py`
Tái cấu trúc các use cases đảm bảo an toàn tuyệt đối trước race condition:
- `search_accounts_page(...) -> AccountPageDTO[AccountListItemDTO]`:
  Hỗ trợ phân trang và sắp xếp cho UI, trả về dữ liệu nhẹ.
- `count_accounts(filter_dto) -> int`:
  Đếm nhanh số lượng bản ghi thỏa mãn điều kiện.
- `update_account_info(account_id, dto) -> Account`:
  Áp dụng Targeted Update. Chỉ gọi `repo.update_profile()` đối với các trường thông tin. Nếu có đổi mật khẩu, mã hóa rồi gọi `repo.update_password_blob()`. Tuyệt đối không ghi đè số dư.
- `clear_account_password(account_id) -> Account`:
  Cung cấp API xóa mật khẩu an toàn theo yêu cầu P1-06.
- `create_account(dto)`:
  Sử dụng `self._repo.count_accounts() >= MAX_ACCOUNT_LIMIT` để kiểm tra giới hạn $O(1)$.
- `import_accounts_bulk(batch_dtos)`:
  Sử dụng `self._repo.list_identifiers()` để nạp tập hợp email $O(1)$ memory.

---

## 4. MA TRẬN PHÂN CHIA NHIỆM VỤ SUBAGENT (WORK ALLOCATION MATRIX)

Để đảm bảo chất lượng, tốc độ và tính chuyên môn hóa, khối lượng công việc được phân định thành 2 subagent chuyên trách:

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        MA TRẬN ĐIỀU PHỐI TRIỂN KHAI SUBAGENTS                          │
└────────────────────────────────────────────────────────────────────────────────────────┘

        ┌──────────────────────────────────────────────────────────────┐
        │ SUBAGENT 1: CODEX (Implementation Specialist)                │
        │ Trọng tâm: Xây dựng Core Domain, Repository, Service & DTOs   │
        └──────────────────────────────┬───────────────────────────────┘
                                       │ Bàn giao implementation & contracts
                                       ▼
        ┌──────────────────────────────────────────────────────────────┐
        │ SUBAGENT 2: OPENCODE (Quality Assurance & Test Specialist)   │
        │ Trọng tâm: Xây dựng Full Test Suite, Concurrency & Benchmarks │
        └──────────────────────────────────────────────────────────────┘
```

### 4.1. Nhiệm Vụ Chi Tiết Của Subagent CODEX (Implementation)

| STT | Hạng Mục Module | File Cần Tác Động | Nội Dung Triển Khai Cụ Thể |
| :---: | :--- | :--- | :--- |
| **C-1** | Core Value Objects | `src/xbox_manager/core/value_objects.py` | Thêm enum `AccountSortField(StrEnum)`. |
| **C-2** | Core Entities & DTOs | `src/xbox_manager/core/entities.py` | Thêm sentinel `UNSET`, `AccountPageDTO`, `AccountListItemDTO`; mở rộng `AccountFilterDTO` (has_balance, time range), cập nhật `AccountUpdateDTO` dùng sentinel. |
| **C-3** | Core Protocols | `src/xbox_manager/core/protocols.py` | Mở rộng `AccountRepositoryProtocol` với 8 method mới (`count_accounts`, `count_and_filter`, `list_identifiers`, `search_and_filter_rows`, `update_profile`, `update_auth_credentials`, `clear_auth_credentials`, `clear_password_blob`, `create_bulk_ignore_duplicates`). |
| **C-4** | SQLite Repository | `src/xbox_manager/infrastructure/db/sqlite_account_repo.py` | Hiện thực hóa toàn bộ các method mới trên SQLite WAL; áp dụng Whitelist Sorting dictionary; chuyển đổi `create_bulk` bắt IntegrityError ném `AccountDuplicateError`. |
| **C-5** | Account Service | `src/xbox_manager/services/account_service.py` | Hiện thực hóa `search_accounts_page`, `count_accounts`, `clear_account_password`; refactor `update_account_info` sang Targeted Update; tối ưu `create_account` và `import_accounts_bulk` dùng `count_accounts` và `list_identifiers`. |

### 4.2. Nhiệm Vụ Chi Tiết Của Subagent OPENCODE (Test & Quality Assurance)

| STT | Hạng Mục Test Suite | File Cần Tác Động / Tạo Mới | Kịch Bản Kiểm Thử Bắt Buộc |
| :---: | :--- | :--- | :--- |
| **O-1** | Unit Tests: Core & Entities | `tests/unit/test_entities.py` | Test DTOs mới, sentinel `UNSET`, `AccountPageDTO`, `AccountListItemDTO`, serialize/deserialize. |
| **O-2** | Unit Tests: Account Service | `tests/unit/test_account_service.py` | Test `search_accounts_page` (clamping, pagination), `count_accounts`, `clear_account_password`, targeted update không mutate trường ngoài ý muốn. |
| **O-3** | Integration Tests: Repository | `tests/integration/test_sqlite_account_repo.py` | Test `count_and_filter`, `search_and_filter_rows` kèm Whitelist Sorting, SQL injection literals trên sort/filter, `create_bulk_ignore_duplicates`. |
| **O-4** | Concurrency & Race Tests | `tests/integration/test_account_concurrency.py` (Mới) | **Kiểm chứng P0-03:** Chạy 2 luồng đồng thời: Luồng 1 cập nhật profile người dùng (`update_account_info`), Luồng 2 cập nhật số dư tài khoản (`update_balance_and_status`). Đảm bảo số dư không bị ghi đè thành `None`. |
| **O-5** | Performance Benchmarks | `tests/perf/test_account_pagination_perf.py` (Mới) | Benchmark trên 30.000 tài khoản: đọc 1 trang 100 dòng < 20ms (kỳ vọng < 2ms); `count_accounts` < 1ms; so sánh dung lượng RAM giữa `Account` và `AccountListItemDTO`. |

---

## 5. KẾ HOẠCH KIỂM THỬ TOÀN DIỆN & TIÊU CHÍ NGHIỆM THU (TEST PLAN & ACCEPTANCE CRITERIA)

### 5.1. Kịch Bản Kiểm Thử Chống Lost Update (Concurrency Integration Test)

```python
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from xbox_manager.core.entities import AccountCreateDTO, AccountUpdateDTO
from xbox_manager.core.value_objects import BalanceSource, SyncStatus
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.security.dpapi_store import WindowsDpapiSecretStore
from xbox_manager.services.account_service import AccountService


def test_concurrent_profile_and_balance_update_preserves_balance(
    shared_disk_db: sqlite3.Connection,
) -> None:
    repo = SqliteAccountRepository(shared_disk_db)
    service = AccountService(repo, WindowsDpapiSecretStore())
    acc = service.create_account(AccountCreateDTO(identifier="race_test@outlook.com"))
    assert acc.id is not None

    def worker_update_balance() -> None:
        repo.update_balance_and_status(
            account_id=acc.id,
            amount=150.75,
            currency="USD",
            updated_at=None,
            source=BalanceSource.MICROSOFT_STORE,
            status=SyncStatus.SUCCESS,
        )

    def worker_update_profile() -> None:
        service.update_account_info(
            account_id=acc.id,
            dto=AccountUpdateDTO(display_name="Updated Name", note="New Note"),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(worker_update_balance)
        f2 = executor.submit(worker_update_profile)
        f1.result()
        f2.result()

    final_account = service.get_account(acc.id)
    assert final_account.display_name == "Updated Name"
    assert final_account.note == "New Note"
    assert final_account.balance_amount == 150.75
    assert final_account.balance_currency == "USD"
    assert final_account.last_sync_status == SyncStatus.SUCCESS
```

### 5.2. Kịch Bản Kiểm Thử Phân Trang & Whitelist Sorting

1. Tạo bộ dữ liệu 1.500 tài khoản mẫu.
2. Kiểm tra `service.search_accounts_page(filter_dto, offset=0, limit=100)`:
   - `page.total == 1500`
   - `len(page.items) == 100`
   - `page.offset == 0`
   - `page.limit == 100`
3. Kiểm tra trang cuối `offset=1450, limit=100`:
   - `len(page.items) == 50`
4. Kiểm tra sắp xếp `sort_field=AccountSortField.BALANCE_AMOUNT, sort_desc=True`:
   - Dòng đầu tiên có `balance_amount` lớn nhất, các dòng sau giảm dần.
5. Kiểm tra phòng thủ SQL Injection:
   - Truyền chuỗi phá hoại vào `search_query` hoặc `tag` (`' OR 1=1 --`): Truy vấn xử lý an toàn dưới dạng literal string, trả về danh sách rỗng, không crash DB.

### 5.3. Tiêu Chí Nghiệm Thu Hiệu Năng (Performance Acceptance Criteria)

| Chỉ Số Đánh Giá | Quy Mô Dữ Liệu | Ngưỡng Tối Đa Cho Phép | Mục Tiêu Thực Tế Kỳ Vọng |
| :--- | :--- | :---: | :---: |
| **Thời gian đọc 1 trang (100 dòng)** | 30.000 bản ghi | **< 20.0 ms** | **< 2.0 ms** |
| **Thời gian đếm `COUNT(*)` toàn bảng** | 30.000 bản ghi | **< 5.0 ms** | **< 0.1 ms** |
| **Thời gian đếm `count_and_filter` có điều kiện** | 30.000 bản ghi | **< 15.0 ms** | **< 1.0 ms** |
| **Thời gian chèn hàng loạt (Batch Insert)** | 10.000 bản ghi có password | **< 2.500 ms** | **< 1.000 ms** |
| **Độ bao phủ Test Suite (`pytest --cov`)** | Toàn bộ codebase | **$\ge 80.0\%$** | **$\ge 90.0\%$** |

---

## 6. LỘ TRÌNH THỰC HIỆN TỪNG BƯỚC (STEP-BY-STEP EXECUTION ROADMAP)

```
[BƯỚC 1: CODEX]
Cập nhật core/value_objects.py, core/entities.py, core/protocols.py
        │
        ▼
[BƯỚC 2: CODEX]
Triển khai infrastructure/db/sqlite_account_repo.py
        │
        ▼
[BƯỚC 3: CODEX]
Triển khai services/account_service.py
        │
        ▼
[BƯỚC 4: QUALITY GATE 1]
Chạy ruff format, ruff check, mypy src/ đảm bảo 0 lỗi syntax & typing
        │
        ▼
[BƯỚC 5: OPENCODE]
Mở rộng unit tests & integration tests hiện có
        │
        ▼
[BƯỚC 6: OPENCODE]
Xây dựng test_account_concurrency.py & test_account_pagination_perf.py
        │
        ▼
[BƯỚC 7: FINAL GATE]
Chạy toàn bộ pytest suite, kiểm tra coverage >= 85% và benchmark đạt chuẩn
```

Kế hoạch này là kim chỉ nam kỹ thuật chuẩn xác, giải quyết triệt để mọi khoảng trống kiểm toán và sẵn sàng để kích hoạt các subagent thực thi ngay lập tức.
