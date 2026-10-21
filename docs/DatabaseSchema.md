# ĐẶC TẢ THIẾT KẾ CƠ SỞ DỮ LIỆU (DATABASE SCHEMA SPECIFICATION)

## Dự án: Xbox Account Manager (Windows Desktop)

**Tài liệu tham chiếu chuẩn kỹ thuật (Architecture Reference Baseline)**
_Phiên bản:_ 2.0.0
_Trạng thái:_ Phê duyệt kiến trúc (Architecture Approved)
_Hệ quản trị CSDL:_ SQLite 3 (WAL Mode)
_Mục tiêu tải:_ Quy mô lớn 30.000+ tài khoản cục bộ (Enterprise-Scale)

---

## 1. TỔNG QUAN & TRIẾT LÝ THIẾT KẾ (DESIGN PHILOSOPHY)

Xbox Account Manager là ứng dụng desktop chạy hoàn toàn cục bộ (local-first desktop app) trên hệ điều hành Windows, không phụ thuộc vào máy chủ trung gian (backend-less). Cơ sở dữ liệu SQLite được nhúng trực tiếp vào tiến trình ứng dụng. Do đó, thiết kế CSDL phải đảm bảo 4 trụ cột cốt lõi:

1. **Hiệu năng I/O tối ưu (Minimal Write Amplification):** Hạn chế tối đa số lượng I/O disk writes khi thực hiện nạp dữ liệu hàng loạt (Bulk Import) và đồng bộ (Batch Sync) từ hàng nghìn đến 30.000+ tài khoản thông qua batch transactions (`executemany`).
2. **Cân đối thực dụng giữa 3NF và Denormalization (Pragmatic Normalization):** Giữ chuẩn 3NF ở các mối quan hệ nghiệp vụ chính, nhưng phi chuẩn hóa (denormalize) các thuộc tính biến động thường xuyên nhưng chỉ cần giá trị mới nhất (như số dư tài khoản) trực tiếp vào bảng cha để giảm thiểu phép JOIN và tránh ghi bản ghi mồ côi thừa thãi.
3. **Mô hình Ghi log Master-Detail tinh gọn (Master-Detail / Error-Only Sync Log):** Không ghi log phân tán cho từng tài khoản thành công; chỉ ghi phiên tổng thể (`sync_batches`) và chi tiết tài khoản lỗi (`sync_account_errors`). Mô hình này giúp kích thước file CSDL không bị phình to (database bloat) sau thời gian dài sử dụng.
4. **Toàn vẹn dữ liệu & Khả năng phục hồi (Data Integrity & Crash Resilience):** Tận dụng tối đa chế độ ghi nhật ký Write-Ahead Logging (WAL) kết hợp kiểm tra ràng buộc mức engine (CHECK constraints, Foreign Keys CASCADE, Unique normalization).

---

## 2. QUYẾT ĐỊNH MÔ HÌNH DỮ LIỆU

Schema Version 2 gồm ba bảng chính: `accounts`, `sync_batches` và `sync_account_errors`.
- Bảng `accounts`: Lưu trữ định danh, thông tin hiển thị, thông tin bảo mật mã hóa và trạng thái số dư mới nhất. Hỗ trợ hai trường BLOB mã hóa riêng biệt qua Windows DPAPI:
  + `encrypted_secret_blob`: Lưu session/refresh tokens hoặc auth cookies tạm thời. Khi token hết hạn hoặc gọi `clear_auth_credentials()`, trường này bị xóa về `NULL`.
  + `encrypted_password_blob`: Lưu mật khẩu tài khoản được mã hóa bằng Windows DPAPI (`CurrentUser` scope) nhằm phục vụ headless auto-login quy mô lớn (30.000+ tài khoản). Trường này bền vững và không bị xóa khi session token hết hạn.
- Bảng `sync_batches`: Lưu trữ tổng kết phiên đồng bộ (trigger type, thống kê số lượng thành công, lỗi, hủy, thời gian chạy).
- Bảng `sync_account_errors`: Chỉ ghi nhận lỗi chi tiết của các tài khoản thất bại trong batch.

Thiết kế này tối ưu hóa việc truy vấn danh sách mà không cần JOIN phức tạp, cho phép UI ảo hóa phân trang (`LIMIT ? OFFSET ?`), hỗ trợ import hàng loạt tốc độ cao và tự động hóa chu kỳ đăng nhập trích xuất token. Cấu trúc schema không bao gồm bảng cấu hình riêng; thiết lập giao diện/runtime thuộc cấu hình ứng dụng. Lưu lịch sử biến động số dư nằm ngoài phạm vi hiện tại và sẽ được thiết kế riêng nếu có yêu cầu.

## 3. CẤU HÌNH RUNTIME SQLITE CHUẨN (SQLITE PRAGMAS CONFIGURATION)

Trước khi thực thi bất kỳ truy vấn nào, kết nối SQLite phải được cấu hình đồng bộ bằng tập lệnh PRAGMA sau:

```sql
-- 1. Kích hoạt chế độ Write-Ahead Logging: Cho phép đọc ghi đồng thời (Concurrent Readers & Single Writer)
-- Giao diện người dùng (UI thread) đọc dữ liệu mà không bao giờ bị block bởi tiến trình nền đang sync.
PRAGMA journal_mode = WAL;

-- 2. Đặt mức đồng bộ đĩa về NORMAL:
-- Trong chế độ WAL, synchronous = NORMAL vẫn đảm bảo độ bền (durable) trước sự cố sập ứng dụng,
-- đồng thời giảm thiểu số lần gọi fsync() vật lý xuống đĩa, loại bỏ hiện tượng giật micro-freeze trên Windows.
PRAGMA synchronous = NORMAL;

-- 3. Kích hoạt kiểm tra toàn vẹn khóa ngoại (Foreign Key Constraints):
-- SQLite mặc định tắt tính năng này; bắt buộc bật để bảo đảm ON DELETE CASCADE hoạt động chuẩn xác.
PRAGMA foreign_keys = ON;

-- 4. Thiết lập thời gian chờ khóa (Busy Timeout):
-- Đặt timeout 5.000ms (5 giây) để xử lý tranh chấp khóa giữa Background Sync Worker và UI Thread,
-- ngăn chặn lỗi ném ra SQLITE_BUSY tức thì.
PRAGMA busy_timeout = 5000;

-- 5. Cấu hình bộ nhớ đệm trang (Cache Size):
-- Đặt giá trị âm -64000 tương đương 64 MB RAM cache (mỗi page 1024 bytes).
-- Bộ nhớ này đủ để nạp toàn bộ working set 30.000+ accounts vào thẳng RAM, truy vấn tức thì.
PRAGMA cache_size = -64000;

-- 6. Lưu trữ bảng tạm và index tạm thời trong RAM:
PRAGMA temp_store = MEMORY;

-- 7. Chuẩn mã hóa văn bản thống nhất:
PRAGMA encoding = 'UTF-8';
```

---

## 4. SƠ ĐỒ THỰC THỂ LIÊN KẾT (ENTITY-RELATIONSHIP DIAGRAM)

```
+-----------------------------------------------------------------------------------+
|                                     ACCOUNTS                                      |
+-----------------------------------------------------------------------------------+
| PK  id                     INTEGER AUTOINCREMENT                                  |
| UQ  identifier             TEXT NOT NULL (Normalized lowercase email)             |
|     display_name           TEXT NULL (Gamertag / Nickname)                        |
|     note                   TEXT NULL                                              |
|     tags                   TEXT NULL (Comma-separated tags for filtering)         |
|     auth_state             TEXT NOT NULL ('NOT_AUTHENTICATED','AUTHENTICATED',...) |
|     encrypted_secret_blob  BLOB NULL (Windows DPAPI encrypted session/refresh token) |
|     encrypted_password_blob BLOB NULL (Windows DPAPI encrypted account password)     |
|     balance_amount         REAL NULL (NULL = No Data, strictly never auto-zero)  |
|     balance_currency       TEXT NULL (ISO-4217: USD, VND, EUR, etc.)              |
|     balance_updated_at     TEXT NULL (ISO-8601 UTC)                               |
|     balance_source         TEXT NULL ('REVERSE_MS_LOGIN_INTERNAL_API')  |
|     last_sync_status       TEXT NOT NULL ('IDLE','SYNCING','SUCCESS','FAILED')    |
|     created_at             TEXT NOT NULL (ISO-8601 UTC)                           |
|     updated_at             TEXT NOT NULL (ISO-8601 UTC)                           |
+-----------------------------------------------------------------------------------+
        | 1
        |
        | N (ON DELETE CASCADE)
        v
+-----------------------------------------------------------------------------------+
|                               SYNC_ACCOUNT_ERRORS                                 |
+-----------------------------------------------------------------------------------+
| PK  id                     INTEGER AUTOINCREMENT                                  |
| FK  batch_id               INTEGER NOT NULL ----------------+                     |
| FK  account_id             INTEGER NOT NULL                 |                     |
|     error_code             TEXT NOT NULL                    |                     |
|     error_message          TEXT NOT NULL (Sanitized text)   |                     |
|     raw_response_snippet   TEXT NULL (Masked payload)       |                     |
|     occurred_at            TEXT NOT NULL (ISO-8601 UTC)     |                     |
+-----------------------------------------------------------------------------------+
                                                              ^
                                                              | N (ON DELETE CASCADE)
                                                              |
                                                              | 1
+-----------------------------------------------------------------------------------+
|                                   SYNC_BATCHES                                    |
+-----------------------------------------------------------------------------------+
| PK  id                     INTEGER AUTOINCREMENT                                  |
|     trigger_type           TEXT NOT NULL ('MANUAL_ALL','MANUAL_SELECTED',...)     |
|     started_at             TEXT NOT NULL (ISO-8601 UTC)                           |
|     finished_at            TEXT NULL (ISO-8601 UTC)                               |
|     total_accounts         INTEGER NOT NULL DEFAULT 0                             |
|     success_count          INTEGER NOT NULL DEFAULT 0                             |
|     failed_count           INTEGER NOT NULL DEFAULT 0                             |
|     cancelled_count        INTEGER NOT NULL DEFAULT 0                             |
|     duration_ms            INTEGER NULL                                           |
|     status                 TEXT NOT NULL ('RUNNING','COMPLETED','FAILED',...)     |
|     created_at             TEXT NOT NULL (ISO-8601 UTC)                           |
+-----------------------------------------------------------------------------------+

```

---

## 5. TỪ ĐIỂN DỮ LIỆU CHI TIẾT (DATA DICTIONARY)

### 5.1. Bảng `accounts` (Quản lý thực thể tài khoản và số dư hợp nhất)

Bảng trung tâm lưu trữ thông tin nhận dạng, cấu hình, dữ liệu xác thực mã hóa và số dư tài chính mới nhất của từng tài khoản.

| Tên cột                 | Kiểu SQLite | Ràng buộc (Constraints)                                                                                             | Ý nghĩa nghiệp vụ & Quy tắc kỹ thuật                                                                                                                                                         |
| :---------------------- | :---------- | :------------------------------------------------------------------------------------------------------------------ | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                    | `INTEGER`   | `PRIMARY KEY AUTOINCREMENT`                                                                                         | Khóa chính nội bộ (Surrogate Key). Dùng cho liên kết khóa ngoại.                                                                                                                             |
| `identifier`            | `TEXT`      | `NOT NULL UNIQUE COLLATE NOCASE`                                                                                    | Định danh tài khoản (thường là email Microsoft). Phải được chuẩn hóa (trim khoảng trắng, chuyển chữ thường) trước khi lưu nhằm đảm bảo tính đơn nhất tuyệt đối (chống trùng lặp theo FR-01). |
| `display_name`          | `TEXT`      | `NULL`                                                                                                              | Tên hiển thị người dùng hoặc Gamertag Xbox. Có thể rỗng nếu chưa truy xuất được.                                                                                                             |
| `note`                  | `TEXT`      | `NULL`                                                                                                              | Ghi chú cá nhân do người dùng nhập.                                                                                                                                                          |
| `tags`                  | `TEXT`      | `NULL`                                                                                                              | Danh sách nhãn phân nhóm, lưu dưới dạng chuỗi phân tách bởi dấu phẩy (ví dụ: `GroupA,VIP,US`) hoặc chuỗi JSON thô, phục vụ tìm kiếm và lọc danh mục.                                         |
| `auth_state`              | `TEXT`      | `NOT NULL DEFAULT 'NOT_AUTHENTICATED' CHECK (auth_state IN ('NOT_AUTHENTICATED', 'AUTHENTICATED', 'NEEDS_REAUTH'))` | Trạng thái xác thực của tài khoản: <br>- `NOT_AUTHENTICATED`: Chưa đăng nhập.<br>- `AUTHENTICATED`: Đang có phiên token hợp lệ.<br>- `NEEDS_REAUTH`: Phiên hết hạn/bị từ chối bởi Microsoft. |
| `encrypted_secret_blob`   | `BLOB`      | `NULL`                                                                                                              | Chứa refresh token / auth cookies tạm thời đã được mã hóa bằng **Windows Data Protection API (DPAPI)** với phạm vi `CurrentUser`. Bị xóa khi token hết hạn hoặc gọi `clear_auth_credentials()`. |
| `encrypted_password_blob` | `BLOB`      | `NULL`                                                                                                              | Mật khẩu tài khoản Microsoft đã được mã hóa bằng **Windows DPAPI** (`CurrentUser` scope) phục vụ automated login. Không bao giờ lưu plaintext; giữ nguyên khi session token hết hạn.            |
| `balance_amount`          | `REAL`      | `NULL`                                                                                                              | Số dư tài khoản hợp lệ gần nhất. Giá trị `NULL` đại diện cho "Chưa có dữ liệu" (NoData). Tuyệt đối **không tự suy diễn thành 0.00**.                                                         |
| `balance_currency`      | `TEXT`      | `NULL CHECK (balance_currency IS NULL OR length(balance_currency) = 3)`                                             | Mã tiền tệ chuẩn ISO-4217 gồm 3 ký tự (ví dụ: `USD`, `VND`, `EUR`, `BRL`).                                                                                                                   |
| `balance_updated_at`    | `TEXT`      | `NULL`                                                                                                              | Thời điểm UTC lấy số dư thành công gần nhất theo định dạng ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`). Dùng để tính toán trạng thái `Fresh` (< 24h) hoặc `Stale` (≥ 24h).                             |
| `balance_source`        | `TEXT`      | `NULL CHECK (balance_source IS NULL OR balance_source IN ('REVERSE_MS_LOGIN_INTERNAL_API'))`                        | Phương thức trích xuất số dư: <br>- `REVERSE_MS_LOGIN_INTERNAL_API`: Reverse Microsoft Login API để xác thực và Internal Microsoft/Xbox API để lấy số dư.                                    |
| `last_sync_status`      | `TEXT`      | `NOT NULL DEFAULT 'IDLE' CHECK (last_sync_status IN ('IDLE', 'SYNCING', 'SUCCESS', 'FAILED', 'CANCELLED'))`         | Trạng thái đồng bộ gần nhất của riêng tài khoản đó.                                                                                                                                          |
| `created_at`            | `TEXT`      | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))`                                                          | Dấu thời gian tạo bản ghi (UTC).                                                                                                                                                             |
| `updated_at`            | `TEXT`      | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))`                                                          | Dấu thời gian cập nhật bản ghi gần nhất (UTC). Tự động cập nhật qua Trigger.                                                                                                                 |

### 5.2. Bảng `sync_batches` (Lưu thông tin Master phiên đồng bộ)

Quản lý một phiên đồng bộ do người dùng kích hoạt (hoặc xử lý thử lại).

| Tên cột           | Kiểu SQLite | Ràng buộc (Constraints)                                                                               | Ý nghĩa nghiệp vụ & Quy tắc kỹ thuật                                                                        |
| :---------------- | :---------- | :---------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------- |
| `id`              | `INTEGER`   | `PRIMARY KEY AUTOINCREMENT`                                                                           | Khóa chính phiên đồng bộ.                                                                                   |
| `trigger_type`    | `TEXT`      | `NOT NULL CHECK (trigger_type IN ('MANUAL_ALL', 'MANUAL_SELECTED', 'MANUAL_SINGLE', 'RETRY_FAILED'))` | Loại kích hoạt: Toàn bộ danh sách, các dòng được chọn, một tài khoản đơn lẻ hoặc thử lại các tài khoản lỗi. |
| `started_at`      | `TEXT`      | `NOT NULL`                                                                                            | Thời điểm bắt đầu phiên đồng bộ (UTC ISO-8601).                                                             |
| `finished_at`     | `TEXT`      | `NULL`                                                                                                | Thời điểm kết thúc phiên (UTC ISO-8601). Rỗng khi đang chạy.                                                |
| `total_accounts`  | `INTEGER`   | `NOT NULL DEFAULT 0 CHECK (total_accounts >= 0)`                                                      | Tổng số lượng tài khoản được đưa vào hàng đợi đồng bộ của batch này.                                        |
| `success_count`   | `INTEGER`   | `NOT NULL DEFAULT 0 CHECK (success_count >= 0)`                                                       | Số tài khoản đồng bộ số dư thành công.                                                                      |
| `failed_count`    | `INTEGER`   | `NOT NULL DEFAULT 0 CHECK (failed_count >= 0)`                                                        | Số tài khoản thất bại (ghi kèm lỗi vào bảng con).                                                           |
| `cancelled_count` | `INTEGER`   | `NOT NULL DEFAULT 0 CHECK (cancelled_count >= 0)`                                                     | Số tài khoản bị hủy khi người dùng nhấn nút "Cancel".                                                       |
| `duration_ms`     | `INTEGER`   | `NULL CHECK (duration_ms IS NULL OR duration_ms >= 0)`                                                | Tổng thời gian thực thi tính bằng mili-giây.                                                                |
| `status`          | `TEXT`      | `NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED'))`        | Trạng thái tổng quát của batch.                                                                             |
| `created_at`      | `TEXT`      | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))`                                            | Thời điểm tạo bản ghi.                                                                                      |

### 5.3. Bảng `sync_account_errors` (Lưu thông tin Detail lỗi từng tài khoản)

Chỉ ghi nhận khi một tài khoản gặp sự cố trong phiên đồng bộ tương ứng. Nếu phiên sync thành công 100%, bảng này không phát sinh bất kỳ bản ghi nào.

| Tên cột                | Kiểu SQLite | Ràng buộc (Constraints)                                    | Ý nghĩa nghiệp vụ & Quy tắc kỹ thuật                                                                                                                                                                      |
| :--------------------- | :---------- | :--------------------------------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                   | `INTEGER`   | `PRIMARY KEY AUTOINCREMENT`                                | Khóa chính bản ghi lỗi.                                                                                                                                                                                   |
| `batch_id`             | `INTEGER`   | `NOT NULL REFERENCES sync_batches(id) ON DELETE CASCADE`   | Tham chiếu tới phiên đồng bộ cha. Xóa batch tự động dọn dẹp lỗi tương ứng.                                                                                                                                |
| `account_id`           | `INTEGER`   | `NOT NULL REFERENCES accounts(id) ON DELETE CASCADE`       | Tham chiếu tới tài khoản bị lỗi. Nếu tài khoản bị xóa khỏi ứng dụng, log lỗi liên đới sẽ bị xóa sạch theo chính sách FR-06 / NFR-03.                                                                      |
| `error_code`           | `TEXT`      | `NOT NULL`                                                 | Mã lỗi chuẩn hóa phục vụ phân loại và hiển thị icon (ví dụ: `AUTH_EXPIRED`, `NETWORK_TIMEOUT`, `RATE_LIMITED_429`, `PARSE_FAILURE`, `CAPTCHA_CHALLENGE`).                                                 |
| `error_message`        | `TEXT`      | `NOT NULL`                                                 | Thông điệp lỗi chi tiết thân thiện với người dùng (đã qua bộ lọc làm sạch, loại bỏ thông tin nhạy cảm).                                                                                                   |
| `raw_response_snippet` | `TEXT`      | `NULL`                                                     | Trích đoạn phản hồi kỹ thuật từ Microsoft API response (tối đa 500 ký tự) phục vụ việc điều tra lỗi phức tạp. **Bắt buộc áp dụng thuật toán Masking loại bỏ mọi access token, refresh token và cookies.** |
| `occurred_at`          | `TEXT`      | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` | Dấu thời gian phát sinh lỗi (UTC ISO-8601).                                                                                                                                                               |

## 6. MÃ NGUỒN DDL SQLITE HOÀN CHỈNH (COMPLETE SQLITE DDL SPECIFICATION)

Dưới đây là kịch bản SQL khởi tạo toàn bộ schema, bao gồm bảng, ràng buộc, trigger và các chỉ mục (indexes) hiệu năng cao.

```sql
-- ============================================================================
-- XBOX ACCOUNT MANAGER - DATABASE SCHEMA INITIALIZATION SCRIPT (DDL)
-- Database Engine: SQLite 3
-- Target Mode: WAL (Write-Ahead Logging)
-- ============================================================================

-- Bắt buộc kích hoạt chế độ kiểm tra khóa ngoại
PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- 1. BẢNG: accounts
-- ----------------------------------------------------------------------------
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

    -- Ràng buộc kiểm tra tính hợp lệ dữ liệu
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

-- Trigger tự động cập nhật updated_at mỗi khi có thay đổi bản ghi tài khoản
CREATE TRIGGER IF NOT EXISTS trg_accounts_updated_at
AFTER UPDATE ON accounts
FOR EACH ROW
BEGIN
    UPDATE accounts
    SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
    WHERE id = OLD.id;
END;

-- ----------------------------------------------------------------------------
-- 2. BẢNG: sync_batches
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_batches (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_type            TEXT NOT NULL,
    started_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at             TEXT NULL,
    total_accounts          INTEGER NOT NULL DEFAULT 0,
    success_count           INTEGER NOT NULL DEFAULT 0,
    failed_count            INTEGER NOT NULL DEFAULT 0,
    cancelled_count         INTEGER NOT NULL DEFAULT 0,
    duration_ms             INTEGER NULL,
    status                  TEXT NOT NULL DEFAULT 'RUNNING',
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CONSTRAINT chk_batches_trigger_type CHECK (
        trigger_type IN ('MANUAL_ALL', 'MANUAL_SELECTED', 'MANUAL_SINGLE', 'RETRY_FAILED')
    ),
    CONSTRAINT chk_batches_status CHECK (
        status IN ('RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED')
    ),
    CONSTRAINT chk_batches_counts CHECK (
        total_accounts >= 0 AND success_count >= 0 AND failed_count >= 0 AND cancelled_count >= 0
    )
);

-- ----------------------------------------------------------------------------
-- 3. BẢNG: sync_account_errors
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_account_errors (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id                INTEGER NOT NULL,
    account_id              INTEGER NOT NULL,
    error_code              TEXT NOT NULL,
    error_message           TEXT NOT NULL,
    raw_response_snippet    TEXT NULL,
    occurred_at             TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    CONSTRAINT fk_errors_batch_id FOREIGN KEY (batch_id)
        REFERENCES sync_batches(id) ON DELETE CASCADE,
    CONSTRAINT fk_errors_account_id FOREIGN KEY (account_id)
        REFERENCES accounts(id) ON DELETE CASCADE
);

-- ----------------------------------------------------------------------------
-- 4. HỆ THỐNG CHỈ MỤC TỐI ƯU HÓA HIỆU NĂNG (INDEXES)
-- ----------------------------------------------------------------------------

-- Định danh đã được lập chỉ mục bởi ràng buộc UNIQUE của bảng accounts.
-- B. Tối ưu bộ lọc trạng thái xác thực và trạng thái đồng bộ trên giao diện chính
CREATE INDEX IF NOT EXISTS idx_accounts_auth_state
ON accounts(auth_state);

CREATE INDEX IF NOT EXISTS idx_accounts_last_sync_status
ON accounts(last_sync_status);

-- C. Tối ưu logic tính toán trạng thái Mới/Cũ (Freshness: so sánh mốc thời gian UTC)
CREATE INDEX IF NOT EXISTS idx_accounts_balance_updated_at
ON accounts(balance_updated_at);

-- D. Tối ưu tính năng tìm kiếm theo thẻ nhóm (Tags)
CREATE INDEX IF NOT EXISTS idx_accounts_tags
ON accounts(tags) WHERE tags IS NOT NULL;

-- E. Tối ưu truy vấn lịch sử phiên đồng bộ (Sắp xếp theo thời gian mới nhất trước)
CREATE INDEX IF NOT EXISTS idx_sync_batches_started_at
ON sync_batches(started_at DESC);

-- F. Tối ưu truy vấn lấy danh sách lỗi theo phiên và theo tài khoản
CREATE INDEX IF NOT EXISTS idx_sync_account_errors_batch_account
ON sync_account_errors(batch_id, account_id);

CREATE INDEX IF NOT EXISTS idx_sync_account_errors_code
ON sync_account_errors(error_code);
```

---

## 7. ĐẶC TẢ LOGIC TRẠNG THÁI HIỂN THỊ (VIEW STATE MAPPING LOGIC)

Dữ liệu lưu trữ trong SQLite được tầng ViewModel của ứng dụng ánh xạ thành trạng thái hiển thị trực quan (View State) cho người dùng theo bảng ma trận sau:

| Trạng thái giao diện                 | Icon / Màu sắc                       | Điều kiện xác định từ trường CSDL                                                                                         | Hành vi UI tương ứng                                           |
| :----------------------------------- | :----------------------------------- | :------------------------------------------------------------------------------------------------------------------------ | :------------------------------------------------------------- |
| **Chưa có dữ liệu (`NoData`)**       | Dấu gạch `—`, Nhãn xám (Gray)        | `balance_amount IS NULL` VÀ `last_sync_status != 'SYNCING'`                                                               | Cho phép nhấn nút "Đồng bộ"                                    |
| **Đang đồng bộ (`Syncing`)**         | Spinner xoay, Nhãn xanh dương (Blue) | `last_sync_status = 'SYNCING'` (Runtime state trong phiên làm việc)                                                       | Vô hiệu hóa nút đồng bộ tài khoản này để tránh race conditions |
| **Mới (`Fresh`)**                    | Số dư đầy đủ, Nhãn xanh lá (Green)   | `balance_amount IS NOT NULL` VÀ `(strftime('%s','now') - strftime('%s', balance_updated_at)) < (freshness_hours * 3600)`  | Hiển thị rõ số dư kèm đơn vị tiền tệ                           |
| **Cũ (`Stale`)**                     | Số dư mờ, Nhãn vàng cam (Orange)     | `balance_amount IS NOT NULL` VÀ `(strftime('%s','now') - strftime('%s', balance_updated_at)) >= (freshness_hours * 3600)` | Kèm tooltip thời gian cập nhật gần nhất                        |
| **Cần xác thực lại (`NeedsReauth`)** | Biểu tượng khóa, Nhãn cam đậm        | `auth_state = 'NEEDS_REAUTH'`                                                                                             | Hiển thị nút bấm nhanh: "Đăng nhập lại"                        |
| **Lỗi truy xuất (`Error`)**          | Biểu tượng cảnh báo, Nhãn đỏ (Red)   | `balance_amount IS NULL` VÀ `last_sync_status = 'FAILED'`                                                                 | Tooltip hiển thị `error_message` từ bản ghi lỗi gần nhất       |

---

## 8. ĐÁNH GIÁ KÍCH THƯỚC & PHÂN TÍCH TẢI ĐĨA (CAPACITY PLANNING)

### 8.1. Kích thước trung bình một bản ghi (Row Size Estimation)

- Bảng `accounts`: ~550 - 750 bytes (bao gồm `display_name`, `tags`, `encrypted_secret_blob` ~150-250 bytes và `encrypted_password_blob` ~200-300 bytes DPAPI blob).
- Bảng `sync_batches`: ~120 bytes / bản ghi.
- Bảng `sync_account_errors`: ~200 - 300 bytes / bản ghi.

### 8.2. Ước tính dung lượng lưu trữ thực tế

- **Quy mô 1.000 tài khoản:**
  $$1.000 \times 700 \text{ bytes} \approx 700 \text{ KB}$$
- **Quy mô lớn 30.000 tài khoản:**
  $$30.000 \times 700 \text{ bytes} \approx 21 \text{ MB}$$
- **Dữ liệu log sau 100 phiên đồng bộ toàn bộ (giả định tỷ lệ lỗi mạng ngẫu nhiên 5%):**
  $$100 \text{ batches} \times 120 \text{ bytes} = 12 \text{ KB}$$
  $$100 \text{ batches} \times 50 \text{ lỗi} \times 250 \text{ bytes} = 1.25 \text{ MB}$$
- **Tổng dung lượng CSDL ở quy mô 30.000 tài khoản sau nhiều tháng hoạt động:** Thường nằm trong khoảng **~25 MB - 35 MB** (đã bao gồm dung lượng B-Tree Index và WAL file). Kích thước này hoàn toàn nằm trọn trong RAM cache (64 MB: `PRAGMA cache_size = -64000`), đảm bảo thời gian truy vấn danh sách, phân trang ảo hóa (`LIMIT ? OFFSET ?`), lọc và tìm kiếm luôn đạt **dưới 10ms**, vượt xa chỉ tiêu NFR-01 (≤ 300ms).

---

## 9. MỞ RỘNG NGOÀI MVP

Lịch sử biến động số dư và biểu đồ nằm ngoài schema MVP. Nếu được đưa vào roadmap, cần cập nhật PRD, đánh giá tác động migration và thiết kế schema trong một thay đổi riêng trước khi triển khai.

---

## 10. CHIẾN LƯỢC MIGRATION, BACKUP VÀ BẢO VỆ DỮ LIỆU

### 10.1. Cơ chế Quản lý Phiên bản Schema (Database Migration Strategy)

Để đảm bảo ứng dụng khi phát hành các bản cập nhật trong tương lai không làm mất dữ liệu của người dùng:

1. Sử dụng lệnh `PRAGMA user_version;` của SQLite để theo dõi phiên bản hiện tại của file database (Hiện tại: `TARGET_SCHEMA_VERSION = 2`).
2. Tại thời điểm khởi động ứng dụng (Application Startup):
   - Ứng dụng đọc `PRAGMA user_version;`.
   - Nếu `user_version == 0`: Cơ sở dữ liệu mới tinh, thực thi toàn bộ DDL khởi tạo Schema Version 2 (đã bao gồm cột `encrypted_password_blob`), sau đó gán `PRAGMA user_version = 2;`.
   - Nếu `user_version == 1`: Cơ sở dữ liệu từ phiên bản 1.0.0, thực thi migration script nâng cấp v1 -> v2:
     ```sql
     -- Migration Step: v1 -> v2
     ALTER TABLE accounts ADD COLUMN encrypted_password_blob BLOB NULL;
     PRAGMA user_version = 2;
     ```
   - Nếu `user_version < TARGET_VERSION`: Thực thi tuần tự các script nâng cấp bên trong một khối Transaction `BEGIN IMMEDIATE TRANSACTION ... COMMIT;`.
   - Nếu có bất kỳ lỗi nào xảy ra trong quá trình migration, transaction tự động `ROLLBACK;`, giữ nguyên trạng file CSDL cũ và thông báo an toàn tới người dùng.

### 10.2. Sao lưu nóng không khóa (Online Zero-Lock Backup)

Ứng dụng sử dụng trực tiếp **SQLite Online Backup API** (`sqlite3_backup_*` thông qua wrapper Python `sqlite3.Connection.backup`):

- Cho phép tạo bản sao lưu vật lý toàn vẹn của file `.db` ngay cả khi background thread đang tiến hành ghi đồng bộ.
- Không gây khóa UI (non-blocking) và không xảy ra tình trạng đọc dở dang (dirty read).

### 10.3. Xuất dữ liệu di động an toàn (Safe Export / Sanitized JSON Export)

Khi người dùng chọn tính năng "Xuất dữ liệu dự phòng" để chuyển đổi thiết bị:

1. Ứng dụng trích xuất các trường thông tin chung: `identifier`, `display_name`, `note`, `tags`, `balance_amount`, `balance_currency`, `balance_updated_at`.
2. **Tuyệt đối loại trừ các trường nhạy cảm `encrypted_secret_blob` và `encrypted_password_blob`:** Do các giá trị bí mật được mã hóa bằng Windows DPAPI gắn liền với tài khoản người dùng Windows cụ thể trên máy tính hiện tại, việc sao chép blob sang máy tính khác sẽ không thể giải mã và tiềm ẩn nguy cơ rò rỉ nếu file xuất ra không được bảo vệ.
3. Người dùng khi nhập (import) file trên máy mới sẽ giữ nguyên được toàn bộ danh mục quản lý và số dư, chỉ cần thực hiện nhập lại mật khẩu hoặc cấp quyền đăng nhập lại (`auth_state = 'NEEDS_REAUTH'`) để kích hoạt phiên làm việc trên máy mới.

### 10.4. Chính sách Dọn dẹp Dữ liệu Lỗi (Data Retention & Pruning)

Để giữ kích thước file luôn gọn nhẹ qua nhiều năm:

- Định kỳ vào ngày đầu tiên của mỗi tháng, hệ thống tự động xóa các bản ghi trong `sync_batches` cũ hơn 60 ngày:
  ```sql
  DELETE FROM sync_batches
  WHERE started_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-60 days');
  ```
- Do có ràng buộc `ON DELETE CASCADE`, toàn bộ các bản ghi chi tiết lỗi trong `sync_account_errors` liên quan sẽ tự động được giải phóng mà không để lại dữ liệu mồ côi.
- Thực thi `PRAGMA incremental_vacuum;` để thu hồi dung lượng đĩa trống.
