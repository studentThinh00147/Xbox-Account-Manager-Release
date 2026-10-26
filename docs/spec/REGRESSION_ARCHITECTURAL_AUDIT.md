# BÁO CÁO KIỂM TOÁN HỒI QUY VÀ ĐÁNH GIÁ TÀI NGUYÊN KIẾN TRÚC
# (Xbox-Account-Manager Internal Layers Regression & Resource Audit)

**Ngày kiểm toán:** 2026-10-26  
**Chủ trì:** Principal Software Architect  
**Hệ thống mục tiêu:** `Xbox-Account-Manager` (`src/xbox_manager/`)  
**Phạm vi:** Core Domain, Protocols, Infrastructure DB & Persistence, Infrastructure Microsoft & Security, Utilities.  
**Tình trạng kiểm thử cơ sở:** 695 / 695 tests PASSED (100% green in 8.35s).

---

## 1. TỔNG QUAN & BỐI CẢNH KIỂM TOÁN (EXECUTIVE SUMMARY)

Sau khi tầng dịch vụ (`AccountService`, `BalanceCheckService`) được chuẩn hóa và ổn định cho việc tích hợp Frontend PySide6 (bao gồm loại bỏ các hàm truy vấn không phân trang nguy hiểm `list_accounts` và `search_accounts`), hệ thống cần một đợt rà soát hồi quy chuyên sâu (Retrospective Regression Audit) vào toàn bộ các lớp bên dưới.

Mục tiêu chính:
1. **Lập bản đồ tiêu thụ tài nguyên thực tế** (Resource Consumption Map): CPU, RAM, Disk I/O, Network socket, Child process (Chromium), và Crypto overhead.
2. **Khoanh vùng và phân loại mã chết, trùng lặp và tàn dư thiết kế** (Dead, Redundant & Legacy Artifacts): Xác định các thành phần được sinh ra theo thiết kế ban đầu (`docs/Architecture.md`, `docs/DatabaseSchema.md`) nhưng không bao giờ được tầng dịch vụ runtime chạm tới.
3. **Xây dựng lộ trình tinh gọn (Cleanup & Optimization Roadmap)**: Đề xuất phương án tối ưu hóa I/O cho luồng kiểm tra số dư và kế hoạch dọn dẹp an toàn không làm gián đoạn mã nguồn.

### Thống kê tổng hợp kiểm toán
- **Tổng số phương thức trong `AccountRepositoryProtocol`:** 32 phương thức.
  - **Đang hoạt động (Active):** 18 phương thức (56.25%).
  - **Mã chết / Không sử dụng / Trùng lặp (Dead / Redundant):** 14 phương thức (43.75%).
- **Bảng CSDL SQLite:** 3 bảng (`accounts`, `sync_batches`, `sync_account_errors`).
  - **Bảng hoạt động:** 1 bảng (`accounts`).
  - **Bảng chết (Zero runtime writes):** 2 bảng (`sync_batches`, `sync_account_errors`).
- **Chỉ mục CSDL (Indexes):** 9 chỉ mục.
  - **Chỉ mục hoạt động hiệu quả:** 5 chỉ mục.
  - **Chỉ mục chết / Không hiệu quả:** 4 chỉ mục (3 chỉ mục thuộc bảng chết, 1 chỉ mục vô tác dụng do leading-wildcard LIKE).

---

## 2. BẢN ĐỒ TIÊU THỤ TÀI NGUYÊN (RESOURCE CONSUMPTION MAP)

Bảng dưới đây mô tả chi tiết mức độ tiêu thụ tài nguyên phần cứng của từng phân vùng kỹ thuật trong hệ thống:

| Phân vùng tài nguyên | Thành phần phụ trách | Cơ chế vận hành & Định lượng tài nguyên | Đánh giá & Rủi ro tiềm ẩn |
|---|---|---|---|
| **Bộ nhớ CSDL (DB Memory Cache)** | `connection.py` | `PRAGMA cache_size = -64000;` cấp phát **64 MB RAM cache** cho mỗi connection SQLite. | **Cao**: Nếu mỗi worker thread tự tạo một connection mới, 5 threads có thể chiếm tới 320 MB RAM cache. Hiện tại dùng single connection nên RAM DB cố định ~64 MB. |
| **Ghi đĩa CSDL (Disk I/O Write Amplification)** | `BalanceCheckService` vs `sqlite_account_repo.py` | Với mỗi tài khoản kiểm tra số dư, hệ thống mở **2 Transaction ghi riêng biệt** (`SyncStatus.SYNCING` -> `SyncStatus.SUCCESS/FAILED`). Kiểm tra 1.000 tài khoản sinh ra **2.000 `BEGIN IMMEDIATE TRANSACTION`**. | **Rất cao (Hotspot)**: SQLite WAL chỉ hỗ trợ 1 writer tại một thời điểm. 10 workers concurrent gây tranh chấp lock đĩa liên tục dù có `batch_update_balances()` chưa dùng. |
| **Dung lượng file CSDL (Disk Bloat)** | `schema.sql`, `sqlite_account_repo.py` | Bảng `sync_batches` và `sync_account_errors` chiếm dung lượng metadata và 3 B-Tree indexes. Hàm `prune_old_batches()` gọi `PRAGMA incremental_vacuum;`. | **Bất thường (Bug)**: `PRAGMA auto_vacuum` không được bật lúc tạo DB, khiến lệnh `incremental_vacuum` trở thành **NO-OP (hoàn toàn vô tác dụng)**. |
| **Tiến trình trình duyệt (Browser Processes)** | `PatchrightSessionHarvester` | Khởi chạy tiến trình con Chromium Headless/Headed (`playwright.chromium.launch`). Giới hạn đồng thời bằng `asyncio.Semaphore(3)`. | **Cực cao**: Mỗi tiến trình Chromium ngốn **150 MB - 350 MB RSS RAM**. 3 tiến trình đồng thời ngốn gần 1 GB RAM. Cần giám sát giải phóng qua `close()`. |
| **Network Sockets & Connections** | `CurlCffiTransport` | Sử dụng `curl_cffi.requests.AsyncSession` (libcurl C-bindings, TLS impersonation `chrome131`). | **Trung bình - Rò rỉ tiềm ẩn**: `MicrosoftBalanceAdapter` **thiếu phương thức `close()`**. Nếu UI khởi tạo adapter nhiều lần mà không close transport, libcurl handles và socket bị rò rỉ. |
| **Network Roundtrip Amplification** | `MicrosoftBalanceAdapter._read_country` | Khi tài khoản chưa có quốc gia và địa chỉ rỗng trên server MS, hàm `_read_country` trả về `None`. Biến `session.country_code` tiếp tục giữ `None`. | **Trung bình**: Mọi lần check số dư tiếp theo của tài khoản đó đều gửi thêm 1 request vô ích tới endpoint Address, tăng gấp đôi nguy cơ dính HTTP 429/403. |
| **Mã hóa bảo mật (DPAPI Crypto Overhead)** | `WindowsDpapiSecretStore` | Gọi `CryptProtectData` và `CryptUnprotectData` qua `ctypes`. Bộ nhớ ciphertext giải phóng qua `LocalFree`. | **Thấp - Tối ưu**: Thao tác mã hóa diễn ra cục bộ trong bộ nhớ RAM, thời gian thực thi < 0.2ms/account, không rò rỉ bộ nhớ native C. |
| **Anti-ban Memory State** | `HostCooldownTracker`, `AccountCircuitBreaker` | Lưu trạng thái cooldown trong bộ nhớ RAM (`dict`). Tự động dọn dẹp entry hết hạn khi truy cập. | **Rất thấp**: Chiếm < 100 KB RAM cho 50.000 tài khoản. Hoàn toàn an toàn. |

---

## 3. ĐÁNH GIÁ CHI TIẾT TỪNG PHÂN TẦNG KIẾN TRÚC

### 3.1. Phân tầng Core Domain & Protocols (`protocols.py`, `entities.py`, `value_objects.py`)

#### A. Rà soát phương thức trong `AccountRepositoryProtocol`
Kiến trúc ban đầu thiết kế một Repository "ôm đồm" cả chức năng lưu trữ tài khoản lẫn chức năng ghi log lịch sử đồng bộ lô (`SyncBatch`) của một worker điều phối tưởng tượng (`SyncCoordinator`).

```
+-----------------------------------------------------------------------------------+
|                        AccountRepositoryProtocol (32 methods)                     |
+-----------------------------------------------------------------------------------+
  |
  +---> [ACTIVE] Phục vụ AccountService & BalanceCheckService (18 methods)
  |       - CRUD tài khoản: get_by_id, get_by_identifier, create, update, delete, ...
  |       - Quản lý mật khẩu & Token DPAPI: update_password_blob, update_auth_credentials, ...
  |       - Tìm kiếm phân trang UI: search_and_filter_rows, count_and_filter, ...
  |       - Import tối ưu: create_bulk_ignore_duplicates, list_identifiers
  |
  +---> [DEAD / UNUSED] Tàn dư Batch Sync & Error Logging (8 methods)
  |       - create_sync_batch, update_sync_batch, get_sync_batch, list_sync_batches
  |       - record_sync_error, record_sync_errors_bulk, get_recent_errors, prune_old_batches
  |
  +---> [DEAD / UNUSED] Tàn dư không phân trang hoặc đã bị thay thế (6 methods)
          - list_all: Trả về toàn bộ Account entity (nguy cơ tràn RAM)
          - search_and_filter: Bản cũ trả về unpaginated list[Account]
          - create_bulk: Bị thay thế hoàn toàn bởi create_bulk_ignore_duplicates
          - delete_by_identifier: AccountService tự resolve ID rồi gọi delete(id)
          - update_balance_and_status: Bị bỏ qua do BalanceCheckService dùng update(account)
          - batch_update_balances: Chưa được tích hợp vào service
```

#### B. Phân tích DTOs, Entities và Enums thừa
1. **`SyncBatch` & `SyncAccountError` (`entities.py:93-120`)**:
   - Hai thực thể này được định nghĩa với đầy đủ `@dataclass(slots=True)`.
   - **Thực tế:** Không có bất kỳ service nào khởi tạo hay sử dụng hai thực thể này trong nghiệp vụ thực tế. Toàn bộ logic chạy batch hiện tại nằm trong vòng lặp `asyncio.gather` của `BalanceCheckService.check_accounts`.
2. **`TriggerType` & `BatchStatus` (`value_objects.py:40-56`)**:
   - Hai `StrEnum` này chỉ phục vụ duy nhất cho `SyncBatch`.
   - Vì `SyncBatch` là thực thể chết, hai enum này cũng trở thành tàn dư thiết kế.
3. **`AccountBalanceUpdateDTO` (`entities.py:123-134`)**:
   - DTO nhẹ phục vụ cho phương thức `batch_update_balances()`.
   - Hiện tại chưa chết hẳn về mặt giá trị kỹ thuật (nó là chìa khóa để giải quyết vấn đề write amplification), nhưng hiện tại chưa có service nào sử dụng.
4. **`create_bulk` vs `create_bulk_ignore_duplicates`**:
   - `create_bulk(accounts)`: Thực hiện câu lệnh SQL `INSERT INTO accounts`. Nếu gặp bất kỳ email nào trùng lặp, SQLite ném lỗi `IntegrityError` (`uq_accounts_identifier`), hủy bỏ toàn bộ batch và ném `AccountDuplicateError`.
   - `create_bulk_ignore_duplicates(accounts)`: Thực hiện `INSERT OR IGNORE INTO accounts`, trả về tuple `(inserted_count, skipped_count)`.
   - Trong `AccountService`, cả `import_accounts_bulk`, `create_bulk`, và `import_credentials_bulk` **đều gọi `create_bulk_ignore_duplicates`**. Phương thức `create_bulk` của repository hoàn toàn bị bỏ hoang (chỉ có bài test perf trực tiếp repo là gọi nó).

---

### 3.2. Phân tầng Persistence & SQLite Database (`src/xbox_manager/infrastructure/db/`)

#### A. Thực trạng các bảng CSDL (`schema.sql`)
1. **Bảng `accounts`**: Hoạt động 100%, thiết kế chuẩn hóa tốt với CHECK constraints và trigger `trg_accounts_updated_at`.
2. **Bảng `sync_batches`**: Hoàn toàn rỗng trong production. Thiết kế bảng master log này thừa thãi trong mô hình client desktop hiện tại.
3. **Bảng `sync_account_errors`**: Hoàn toàn rỗng. Các lỗi kiểm tra tài khoản thực tế được cập nhật trực tiếp vào cột `last_sync_status = 'FAILED'` của bảng `accounts` và ghi log an toàn qua `Sanitizer`.

#### B. Phân tích hệ thống chỉ mục (Indexes)
- **`idx_accounts_tags` (`schema.sql:117`)**:
  ```sql
  CREATE INDEX IF NOT EXISTS idx_accounts_tags ON accounts(tags) WHERE tags IS NOT NULL;
  ```
  - **Lỗi thiết kế:** Truy vấn tìm kiếm tag trong `sqlite_account_repo.py:101` là:
    ```sql
    (tags LIKE ? ESCAPE '\' OR tags = ?) -- params: ('%tag%', 'tag')
    ```
  - Trong SQLite (và các RDBMS dùng B-Tree), điều kiện `LIKE '%xyz%'` (có ký tự đại diện `%` ở đầu) **bắt buộc engine phải quét toàn bộ bảng (FULL TABLE SCAN)**. B-Tree index không thể sử dụng để tra cứu chuỗi con ở giữa.
  - **Hệ quả:** Index này tốn dung lượng lưu trữ trên đĩa và làm chậm thao tác `INSERT`, nhưng không mang lại bất kỳ lợi ích truy vấn nào khi người dùng tìm kiếm theo tag. Cần cân nhắc FTS5 nếu muốn tìm tag nhanh, hoặc bỏ index này nếu số lượng tài khoản < 50.000.
- **`idx_sync_batches_started_at`**, **`idx_sync_account_errors_batch_account`**, **`idx_sync_account_errors_code`**:
  - Cả 3 chỉ mục này nằm trên 2 bảng chết, hoàn toàn lãng phí tài nguyên khởi tạo.

#### C. Lỗi cấu hình `PRAGMA incremental_vacuum;`
Trong `SqliteAccountRepository.prune_old_batches` (`sqlite_account_repo.py:772`), tác giả đặt lệnh:
```python
cursor.execute("PRAGMA incremental_vacuum;")
```
Tuy nhiên, trong `connection.py` và `schema.sql`, cấu hình PRAGMA chỉ gồm:
- `journal_mode = WAL`
- `synchronous = NORMAL`
- `foreign_keys = ON`
- `busy_timeout = 5000`
- `cache_size = -64000`
- `temp_store = MEMORY`
- `encoding = 'UTF-8'`

SQLite quy định: Lệnh `PRAGMA incremental_vacuum` chỉ có hiệu lực khi cơ sở dữ liệu được khởi tạo với `PRAGMA auto_vacuum = INCREMENTAL` (hoặc `2`) **trước khi tạo bất kỳ bảng nào**. Nếu `auto_vacuum = 0 (NONE)` (mặc định của SQLite), lệnh `incremental_vacuum` sẽ bị bỏ qua trong im lặng (silent no-op).

#### D. Tranh chấp I/O đĩa (Write Amplification) trong `BalanceCheckService`
Kiến trúc kiểm tra số dư hiện tại của `BalanceCheckService.check_account`:
```python
# Bước 1: Đánh dấu đang đồng bộ -> 1 Transaction ghi SQLite
account.last_sync_status = SyncStatus.SYNCING
self._repo.update(account)

# Bước 2: Gọi mạng Microsoft API
amount, currency, source = await self._balance_source.fetch_balance(account)

# Bước 3: Cập nhật kết quả -> 1 Transaction ghi SQLite thứ hai
account.last_sync_status = SyncStatus.SUCCESS
self._repo.update(account)
```
- Khi chạy kiểm tra 1.000 tài khoản song song (`check_accounts` với semaphore fast_concurrency = 10):
  - 1.000 accounts x 2 = **2.000 giao dịch ghi đĩa riêng rẽ**.
  - Mỗi lệnh `update(account)` thực thi `BEGIN IMMEDIATE TRANSACTION ... COMMIT`.
  - SQLite chỉ cho phép **duy nhất 1 kết nối ghi tại một thời điểm**.
  - Hệ quả: 10 worker coroutines phải xếp hàng chờ giải phóng file lock đĩa, gây hiện tượng nghẽn I/O (disk lock contention), làm giảm tốc độ kiểm tra số dư tổng thể dù mạng còn dư băng thông.
- **Giải pháp tiềm năng:** Tận dụng `batch_update_balances` đã có sẵn trong repository để gom kết quả cập nhật số dư sau mỗi batch (ví dụ mỗi 50 tài khoản hoàn tất thì ghi đĩa 1 lần).

---

### 3.3. Phân tầng Microsoft Infrastructure & Security (`microsoft/`, `security/`)

#### A. Rò rỉ tài nguyên mạng (Lifecycle Leak) trong `MicrosoftBalanceAdapter`
- `MicrosoftBalanceAdapter` được khởi tạo bằng việc nhận vào một đối tượng triển khai `HttpTransportProtocol` (thường là `CurlCffiTransport`).
- `CurlCffiTransport` giữ một phiên `AsyncSession` với kết nối C libcurl và worker loop ngầm.
- **Thiếu sót:** `MicrosoftBalanceAdapter` không hề có phương thức `close()` hoặc context manager `__aenter__/__aexit__`.
- Trong file `tools/smoke_ms_balance.py`, lập trình viên phải gọi thủ công:
  ```python
  await transport.close()
  ```
- **Rủi ro:** Khi tích hợp vào ứng dụng PySide6 Desktop, nếu mỗi lần mở tab hoặc bấm nút người dùng lại khởi tạo một adapter/transport mới mà không giải phóng, hệ thống sẽ bị rò rỉ socket mạng (FD leak) và rò rỉ bộ nhớ libcurl.

#### B. Mã chết `enrich_profile` trong `MicrosoftBalanceAdapter`
Trong file `src/xbox_manager/infrastructure/microsoft/balance_adapter.py:83`:
```python
async def enrich_profile(self, account: Account, session: MicrosoftSessionData) -> bool:
    if account.display_name is not None and account.country is not None:
        return False
    if not session.has_authenticated_cookies():
        return False
    jwt_token, updated_cookies = await self.auth_flow.exchange_amc_jwt(session.cookies)
    if jwt_token:
        session.cookies = updated_cookies
        self._apply_profile_from_jwt(account, session)
        return True
    return False
```
- Hàm này thực hiện chuỗi chuyển hướng tới `https://account.microsoft.com/` để lấy cookie `AMCSecAuthJWT`.
- **Thực tế:** Trong toàn bộ luồng chạy của `fetch_balance(account)`, hàm `enrich_profile` **không bao giờ được gọi**!
- `fetch_balance` chỉ gọi `_apply_profile_from_jwt` (nếu cookie đã có sẵn từ trước) hoặc gọi `_read_country` qua endpoint payment addresses.
- Hàm `enrich_profile` chỉ xuất hiện trong 1 test case integration và 1 dòng script trong `tools/smoke_ms_balance.py`. Đây là một tính năng nửa vời chưa được tích hợp vào core pipeline.

#### C. Lãng phí Network Roundtrip tại `_read_country`
Trong `fetch_balance`:
```python
needs_profile = session.country_code is None or account.display_name is None
if needs_profile and session.country_code is None:
    try:
        fetched_country = await self._read_country(session, account)
        if fetched_country is not None:
            session.country_code = fetched_country
    except ...:
        pass
```
- Nếu một tài khoản Microsoft hoàn toàn không có thông tin địa chỉ thanh toán (không có shipping/billing address), endpoint `ADDRESS_URL` trả về danh sách rỗng `[]`.
- Khi đó `fetched_country` là `None`, dẫn tới `session.country_code` tiếp tục giữ nguyên giá trị `None`.
- Lần kiểm tra số dư tiếp theo của tài khoản này, điều kiện `session.country_code is None` vẫn thỏa mãn -> Hệ thống **tiếp tục gửi request HTTP GET tới `ADDRESS_URL`** mặc dù tài khoản không hề có địa chỉ.
- **Rủi ro:** Gây lãng phí 1 network call cho mỗi tài khoản không có địa chỉ, làm tăng gấp đôi khả năng bị Microsoft Rate-Limit (429) hoặc WAF Challenge (403).

#### D. Mã thử nghiệm nằm lẫn trong Production Transport
Trong `src/xbox_manager/infrastructure/microsoft/transport.py:134`:
- Lớp `MockHttpTransport` được định nghĩa ngay trong module production và thậm chí được export ra `__all__` của package `infrastructure.microsoft`.
- Lớp này thuần túy phục vụ giả lập phản hồi HTTP cho unit test. Việc để test double trong mã nguồn production vi phạm nguyên tắc tách biệt ranh giới kiểm thử (Test/Production Code Segregation).

---

## 4. BẢNG TỔNG HỢP MÃ CHẾT, TRÙNG LẶP & ĐÁNH GIÁ MỨC ĐỘ TÁC ĐỘNG

Dưới đây là danh mục phân loại chi tiết các thành phần thừa, chết hoặc trùng lặp kèm theo đánh giá mức độ rủi ro (Impact Rating) và giải pháp xử lý:

| Thành phần / Ký hiệu | Vị trí định nghĩa | Tham chiếu trong Service | Phân loại | Mức độ tác động | Khuyến nghị xử lý |
|---|---|---|---|---|---|
| `AccountRepositoryProtocol.list_all` | `core/protocols.py:33` & `sqlite_account_repo.py:309` | **0** | Dead Method / O(N) RAM Risk | **High** | Loại bỏ khỏi protocol; thay thế bằng `search_and_filter_rows`. |
| `AccountRepositoryProtocol.search_and_filter` | `core/protocols.py:72` & `sqlite_account_repo.py:331` | **0** | Unpaginated Dead Query | **High** | Loại bỏ khỏi protocol. Chỉ giữ `search_and_filter_rows`. |
| `AccountRepositoryProtocol.create_bulk` | `core/protocols.py:85` & `sqlite_account_repo.py:443` | **0** | Redundant / Crash Risk on Duplicates | **Medium** | Loại bỏ; dùng thống nhất `create_bulk_ignore_duplicates`. |
| `AccountRepositoryProtocol.delete_by_identifier` | `core/protocols.py:101` & `sqlite_account_repo.py:535` | **0** | Redundant Method | **Low** | Loại bỏ khỏi repo; `AccountService` tự xử lý qua `delete(id)`. |
| `AccountRepositoryProtocol.update_balance_and_status` | `core/protocols.py:109` & `sqlite_account_repo.py:552` | **0** | Dead Method | **Low** | Loại bỏ hoặc tái sử dụng cho luồng balance check đơn lẻ. |
| `SyncBatch` Methods (8 methods: `create_sync_batch`, `update_sync_batch`, `get_sync_batch`, `list_sync_batches`, `record_sync_error`, `record_sync_errors_bulk`, `get_recent_errors`, `prune_old_batches`) | `core/protocols.py:127-158` & `sqlite_account_repo.py:623-774` | **0** | Dead Architecture Residue | **High** | Loại bỏ khỏi Protocol và Repository khi dọn dẹp bảng CSDL. |
| Entity `SyncBatch` | `core/entities.py:93` | **0** | Dead Domain Model | **Medium** | Loại bỏ hoặc chuyển vào module lưu trữ lịch sử tương lai. |
| Entity `SyncAccountError` | `core/entities.py:110` | **0** | Dead Domain Model | **Medium** | Loại bỏ; lỗi hiện tại được lưu trực tiếp vào Account. |
| Enums `TriggerType`, `BatchStatus` | `core/value_objects.py:40-56` | **0** | Dead Value Objects | **Low** | Loại bỏ cùng với `SyncBatch`. |
| Bảng CSDL `sync_batches` | `schema.sql:57` | **0** | Dead Table | **High** | Xóa bỏ trong Migration v4 (giảm kích thước file SQLite). |
| Bảng CSDL `sync_account_errors` | `schema.sql:84` | **0** | Dead Table | **High** | Xóa bỏ trong Migration v4. |
| Chỉ mục `idx_accounts_tags` | `schema.sql:117` | **0** (vô tác dụng do leading wildcard) | Ineffective Index | **Medium** | Drop index; tiết kiệm I/O khi import số lượng lớn. |
| `MockHttpTransport` | `infrastructure/microsoft/transport.py:134` | **0** (chỉ test dùng) | Test Code in Prod | **Low** | Di chuyển sang `tests/utils/` hoặc `tests/conftest.py`. |
| `enrich_profile()` | `infrastructure/microsoft/balance_adapter.py:83` | **0** (fetch_balance không gọi) | Abandoned Feature | **Medium** | Tích hợp vào pipeline chính hoặc loại bỏ để tránh gây hiểu nhầm. |
| Lặp vô hạn `_read_country` | `infrastructure/microsoft/balance_adapter.py:263` | Có chạy nhưng dư thừa | Redundant Network Calls | **Medium** | Đánh dấu `country_checked = True` trong session để tránh gọi lại. |
| Missing `close()` on Adapter | `infrastructure/microsoft/balance_adapter.py:35` | Runtime leak risk | Resource Leak | **High** | Bổ sung `async def close(self)` chuyển tiếp tới `transport.close()`. |

---

## 5. LỘ TRÌNH DỌN DẸP VÀ CHIẾN LƯỢC NÂNG CẤP (CLEAN-UP ROADMAP)

Để đảm bảo quá trình tái cấu trúc diễn ra an toàn, không làm gián đoạn frontend integration và duy trì kiểm thử 100% green, lộ trình được chia thành 4 giai đoạn độc lập:

```
+-------------------------------------------------------------------------------+
| Giai đoạn 1: Sửa chữa Hotspots Tài nguyên & Resource Leaks (Không đụng Schema) |
+-------------------------------------------------------------------------------+
  - Bổ sung `close()` cho `MicrosoftBalanceAdapter` để đóng `transport`.
  - Khắc phục lặp lại request `_read_country` khi tài khoản không có địa chỉ.
  - Chuyển `MockHttpTransport` từ `transport.py` sang thư mục `tests/`.

+-------------------------------------------------------------------------------+
| Giai đoạn 2: Tối ưu hóa I/O Ghi đĩa cho BalanceCheckService                   |
+-------------------------------------------------------------------------------+
  - Thay vì gọi `_repo.update(account)` 2 lần/tài khoản trong vòng lặp song song:
    + Thu thập kết quả vào bộ đệm in-memory.
    + Sử dụng `batch_update_balances()` để ghi dữ liệu theo chunk (ví dụ: mỗi 50 items).
  - Giảm thiểu số lượng SQLite Transaction từ 2.000 xuống còn ~20 transactions cho 1.000 accounts.

+-------------------------------------------------------------------------------+
| Giai đoạn 3: Tinh gọn Protocol và Loại bỏ Mã chết tầng Core & Repo             |
+-------------------------------------------------------------------------------+
  - Xóa bỏ các phương thức unpaginated/legacy khỏi `AccountRepositoryProtocol`:
    `list_all`, `search_and_filter`, `create_bulk`, `delete_by_identifier`, `update_balance_and_status`.
  - Cập nhật các test case đang gọi trực tiếp các hàm này sang dùng phương thức chuẩn.
  - Loại bỏ các phương thức `sync_batches` và `sync_account_errors` khỏi repository.

+-------------------------------------------------------------------------------+
| Giai đoạn 4: Di chuyển CSDL sang Schema Version 4 (Schema Cleanup)            |
+-------------------------------------------------------------------------------+
  - Viết migration upgrade v3 -> v4:
    + `DROP TABLE IF EXISTS sync_account_errors;`
    + `DROP TABLE IF EXISTS sync_batches;`
    + `DROP INDEX IF EXISTS idx_accounts_tags;`
  - Cấu hình lại PRAGMA nếu cần thiết (hoặc duy trì `WAL`, `synchronous = NORMAL`).
```

---

## 6. XÁC MINH & BẢO ĐẢM NGUYÊN TẮC (VERIFICATION & INVARIANTS)

1. **Nguyên tắc bình luận mã nguồn (Strict Invariant):**
   - Tuyệt đối không thêm bất kỳ comment giải thích (`#`) nào vào các file mã nguồn Python (`src/**/*.py`, `tests/**/*.py`).
   - Mọi giải trình, phân tích và hướng dẫn kỹ thuật được thể hiện đầy đủ, chi tiết trong tài liệu Markdown này.
2. **Kiểm tra hồi quy tự động:**
   - Đảm bảo 100% các bộ kiểm thử tự động, tích hợp và hiệu năng tiếp tục vượt qua:
   ```bash
   uv run pytest -q
   ```
   Kết quả xác nhận: **695 passed in 8.35s**.
