# BÁO CÁO KIỂM TOÁN TRIỂN KHAI CRUD — XBOX ACCOUNT MANAGER

**Ngày kiểm toán:** 2026-10-21
**Nhánh:** `feat/account-crud`
**Commit khảo sát:** `0238138`
**Phạm vi:** `src/xbox_manager/core/`, `src/xbox_manager/infrastructure/db/`, `src/xbox_manager/services/`, `tests/`
**Ngoài phạm vi:** `src/xbox_manager/ui/` (hiện chỉ có `__init__.py`, chưa có mã nguồn giao diện), `infrastructure/microsoft/` (chưa triển khai)
**Môi trường chạy kiểm thử:** Linux, Python 3.12.14, pytest 9.1.1, PySide6 6.12.0, SQLite tích hợp sẵn

---

## 1. KẾT LUẬN ĐIỀU HÀNH

### 1.1. Trạng thái tổng quát

CRUD lõi cho bảng `accounts` **đã được triển khai đầy đủ theo kế hoạch `ACCOUNT_CRUD_PLAN.md`** và hoạt động đúng trên SQLite thật. Toàn bộ 200 test hiện có đều pass, coverage tổng 88,41%, riêng `AccountService` đạt 100% và `SqliteAccountRepository` đạt 95%.

Tuy nhiên, **tầng Service chưa sẵn sàng để Frontend PySide6/MVVM gắn vào cho danh sách quy mô 30.000 tài khoản**. Có 4 khoảng trống chặn tích hợp:

1. **Không có API phân trang ở tầng Service.** Repository đã hỗ trợ `offset/limit` và có test, nhưng `AccountService.search_accounts()` không truyền tham số này, luôn dùng mặc định `limit=1000`.
2. **Không có tổng số bản ghi (`count`).** `QAbstractTableModel` không thể biết `rowCount()` cho cuộn ảo hóa nếu chỉ nhận về một trang dữ liệu.
3. **`list_accounts()` tải toàn bộ 30.000 bản ghi kèm ciphertext blob.** Đo thực tế mất **234 ms** cho 30.000 dòng, vượt ngưỡng "UI không freeze > 200 ms" của NFR-01 và đi ngược kiến trúc ảo hóa trong `Architecture.md`.
4. **Có nguy cơ mất dữ liệu do lost update.** Các thao tác `update_account_info`, `update_account_password`, `update_auth_credentials` đọc toàn bộ entity rồi ghi đè toàn bộ dòng. Nếu worker đồng bộ cập nhật số dư xen giữa, số dư mới bị ghi đè bằng `NULL`. Đã tái hiện được lỗi này.

### 1.2. Bảng điểm nhanh

| Hạng mục | Trạng thái | Ghi chú |
| :--- | :---: | :--- |
| Create đơn lẻ | ✅ Hoàn thành | Chuẩn hóa email, validate, chống trùng, giới hạn 50.000, mã hóa mật khẩu |
| Read / Get | ⚠️ Một phần | Có get theo ID/identifier, list all, search/filter; **thiếu phân trang + count ở Service** |
| Update | ⚠️ Một phần | Chức năng đúng khi không có ghi đồng thời; **có lost-update và ngữ nghĩa ghi đè toàn bộ** |
| Delete | ✅ Hoàn thành | Xóa đơn, xóa bulk, cascade `sync_account_errors` đã verify |
| Bulk create / import | ✅ Cơ bản | `create_bulk`, `import_accounts_bulk`; **lỗi trùng khi bulk trả sai loại exception** |
| Bulk delete | ✅ Hoàn thành | Một transaction, dedupe, bỏ qua ID không tồn tại |
| Phân trang (Repository) | ✅ Hoàn thành | `offset/limit`, có test tích hợp |
| Phân trang (Service/API) | ❌ Chưa có | Không expose `offset/limit`, không có `count`, không có page DTO |
| Filter | ⚠️ Cơ bản | Có search text + sync_status + auth_state + tag; thiếu lọc "chưa có số dư" |
| Sorting | ❌ Chưa có | Hard-code `ORDER BY id ASC` |
| SQLite PRAGMA / WAL | ✅ Hoàn thành | 7 PRAGMA đúng, có test trên DB disk |
| Index | ⚠️ Đủ dùng | Index trạng thái hoạt động; **index `tags` không được dùng bởi truy vấn LIKE** |
| Cascade delete | ✅ Hoàn thành | FK + `PRAGMA foreign_keys=ON`, đã verify |
| Schema / Migration | ✅ Hoàn thành | Schema v2, migration v1 → v2 có test |
| DTO / Protocol / Exception | ✅ Hoàn thành | Đủ contract cốt lõi; cần mở rộng cho page/sort |
| Test suite | ✅ 200/200 pass | Coverage 88,41%; thiếu test cho các gap nêu trên |
| **Mức sẵn sàng cho Frontend** | ⚠️ **~70%** | CRUD cơ bản ráp được; danh sách lớn, sort, phân trang chưa ráp được an toàn |

---

## 2. PHƯƠNG PHÁP KIỂM TOÁN

Đã thực hiện 4 nhóm kiểm tra:

1. **Đọc mã nguồn tĩnh** toàn bộ core, repository, schema, migration, service và test.
2. **Chạy quality gates** theo quy định trong `AGENTS.md`.
3. **Chạy toàn bộ test suite** kèm coverage.
4. **Probe runtime** trên SQLite WAL thật với 30.000 tài khoản: đo thời gian insert, phân trang, lọc, search, `list_all`, `COUNT(*)`, và đọc `EXPLAIN QUERY PLAN`.

### 2.1. Kết quả quality gates

| Lệnh | Kết quả |
| :--- | :--- |
| `uv run ruff format --check` | ✅ 48 files already formatted |
| `uv run ruff check` | ✅ All checks passed |
| `uv run mypy src/` | ✅ Success: no issues found in 22 source files |
| `uv run pytest --cov=xbox_manager` | ✅ **200 passed**, coverage **88,41%** (ngưỡng 80%) |

### 2.2. Kết quả test suite theo module

| Module | Statements | Coverage | Nhận xét |
| :--- | ---: | ---: | :--- |
| `core/entities.py` | 80 | 100% | DTO/entity ổn định |
| `core/exceptions.py` | 34 | 100% | Exception hierarchy đầy đủ |
| `core/protocols.py` | 35 | 100% | Protocol đã khai báo |
| `core/value_objects.py` | 49 | 98% | Thiếu 1 nhánh `balance_updated_at is None` |
| `infrastructure/db/sqlite_account_repo.py` | 228 | 95% | Thiếu nhánh lỗi hiếm |
| `infrastructure/db/connection.py` | 77 | 78% | Thiếu nhánh lỗi OS/backup |
| `infrastructure/db/migrations.py` | 63 | 84% | Thiếu nhánh lỗi migration |
| `services/account_service.py` | 126 | **100%** | Toàn bộ use case hiện có được test |
| `infrastructure/security/dpapi_store.py` | 77 | 44% | Phần Windows DPAPI không chạy được trên Linux |
| `utils/logging_config.py` | 57 | 65% | Không thuộc phạm vi CRUD |

---

## 3. KIỂM TRA CHI TIẾT CRUD

### 3.1. CREATE — ✅ Đã xong

**API:** `AccountService.create_account(dto: AccountCreateDTO) -> Account` (`account_service.py:44`)

Đã kiểm tra và xác nhận:

- Chuẩn hóa identifier bằng `strip().lower()`, bắt buộc chứa `@`, tối đa 255 ký tự (`account_service.py:46-48`).
- Validate độ dài `display_name` ≤ 255, `note` ≤ 5.000, `tags` ≤ 1.000 (`account_service.py:211-222`).
- Mật khẩu tùy chọn: rỗng/toàn khoảng trắng hoặc > 1.024 ký tự bị từ chối bằng `InvalidPasswordError`; mật khẩu được mã hóa trước khi persist (`account_service.py:50-52`, `204-209`).
- Khởi tạo đúng giá trị mặc định: `balance_amount=None`, `balance_currency=None`, `auth_state=NOT_AUTHENTICATED`, `last_sync_status=IDLE` (`account_service.py:57-67`).
- Chống trùng qua `exists_by_identifier` và ràng buộc `UNIQUE(identifier) COLLATE NOCASE`.
- Giới hạn hệ thống 50.000 tài khoản (`MAX_ACCOUNT_LIMIT`, `account_service.py:24`).
- Log an toàn bằng `mask_email`, không log mật khẩu (`account_service.py:69-73`).

**Đã verify bằng test:**

- `test_create_account_success`
- `test_create_account_duplicate_identifier_raises_duplicate_error`
- `test_create_account_limit_exceeded_raises_error`
- `test_create_account_rejects_oversized_fields`
- `test_create_account_encrypts_password_before_persistence`
- `test_create_account_rejects_blank_password`
- `test_create_account_rejects_password_over_maximum_length`
- `test_sqlite_file_never_contains_plaintext_password`

**Vấn đề hiệu năng cần lưu ý:**

`create_account` kiểm tra giới hạn bằng `len(self._repo.list_all())` (`account_service.py:53`). Với 30.000 tài khoản, mỗi lần tạo tài khoản phải đọc toàn bộ bảng, bao gồm cả ciphertext blob. Đây là O(N) không cần thiết; nên thay bằng `count_accounts()`.

---

### 3.2. READ / GET — ⚠️ Đúng chức năng nhưng thiếu contract cho UI danh sách lớn

**Các API hiện có:**

| Method | File:line | Hành vi |
| :--- | :--- | :--- |
| `get_account(account_id)` | `account_service.py:76` | Trả entity hoặc ném `RecordNotFoundError` |
| `get_by_identifier(identifier)` | `account_service.py:83` | Chuẩn hóa lowercase trước khi query |
| `list_accounts()` | `account_service.py:87` | Trả **toàn bộ** bảng, không giới hạn |
| `search_accounts(filter_dto)` | `account_service.py:91` | Gọi `repo.search_and_filter(filter_dto)` |
| `get_account_password(account_id)` | `account_service.py:140` | Giải mã mật khẩu JIT, trả `str | None` |

**Những gì đã verify:**

- `test_get_account_found_and_not_found`
- `test_get_by_identifier_normalizes_input`
- `test_list_accounts_returns_all_in_order`
- `test_search_accounts_with_various_filters`
- `test_concurrent_search_and_filter_in_sqlite`
- `test_search_query_matches_identifier_display_name_and_note`
- `test_search_query_escapes_like_wildcards`
- `test_filter_by_sync_status_auth_state_and_tag`
- `test_combined_filters_use_and_semantics`
- `test_search_treats_sql_injection_payload_as_literal`
- `test_search_supports_offset_and_limit_pagination` (chỉ ở repository)

**Gap chặn Frontend:**

1. **`search_accounts` không nhận `offset`/`limit`.** Repository có tham số này (`protocols.py:40-47`, `sqlite_account_repo.py:154-190`) nhưng Service gọi không truyền, nên luôn dùng mặc định `limit=1000`. Đã tái hiện: tạo 1.201 tài khoản, `service.search_accounts(AccountFilterDTO())` chỉ trả **1.000** dòng, không có cách lấy 201 dòng còn lại.
2. **Không có `count_accounts(filter_dto)`.** UI không có tổng số dòng để tính `rowCount()`.
3. **Không có page DTO.** UI phải tự ghép `items + total + offset + limit`.
4. **`list_accounts()` không phù hợp cho UI 30k.** Đo thực tế: **234 ms** cho 30.000 dòng; entity chứa cả `encrypted_secret_blob` và `encrypted_password_blob` không cần thiết cho hiển thị.

---

### 3.3. UPDATE — ⚠️ Chức năng đúng, nhưng có lỗi mất dữ liệu khi ghi đồng thời

**Các API hiện có:**

| Method | File:line | Mục đích |
| :--- | :--- | :--- |
| `update_account_info(account_id, dto)` | `account_service.py:95` | Sửa `display_name`, `note`, `tags`, tùy chọn đổi mật khẩu |
| `update_account_password(account_id, password)` | `account_service.py:133` | Đổi mật khẩu, giữ token |
| `update_auth_credentials(account_id, token)` | `account_service.py:122` | Mã hóa token, đặt `AUTHENTICATED` |
| `clear_auth_credentials(account_id)` | `account_service.py:195` | Xóa token, giữ mật khẩu, đặt `NOT_AUTHENTICATED` |

**Đã verify:**

- `test_update_account_info_only_modifies_user_fields`
- `test_update_account_info_not_found_raises`
- `test_update_account_password_rotates_ciphertext`
- `test_update_account_password_preserves_session_token`
- `test_clear_auth_credentials_preserves_password_for_auto_login`
- `test_update_account_info_without_password_keeps_password`
- `test_update_account_info_can_rotate_password`

**Phát hiện P0 — Lost update (đã tái hiện):**

`update_account_info` thực hiện chuỗi:

```text
get_account()  -> đọc toàn bộ entity, gồm balance_amount, auth_state, blobs
sửa 3 field   -> ghi đè entity
repo.update() -> UPDATE toàn bộ 11 cột
```

Nếu một worker đồng bộ cập nhật `balance_amount`, `balance_currency`, `balance_updated_at`, `last_sync_status` xen giữa bước đọc và bước ghi, lần `repo.update()` sẽ ghi đè các giá trị mới bằng giá trị cũ. Kịch bản đã chạy thực tế:

1. Tạo tài khoản có `balance_amount = None`.
2. `service.get_account()` đọc entity.
3. Worker gọi `repo.update_balance_and_status(..., 99.5, "USD", ..., SUCCESS)`.
4. Service gọi `repo.update(entity_cũ)`.
5. Kết quả: `balance_amount` quay lại `None`.

Lỗi tương tự áp dụng cho `update_account_password`, `update_auth_credentials`, `clear_auth_credentials` vì tất cả đều dùng `repo.update(entity)` ghi toàn dòng (`sqlite_account_repo.py:238-280`).

**Phát hiện P0 — Ngữ nghĩa cập nhật toàn bộ:**

`AccountUpdateDTO` không phân biệt "không truyền field" và "truyền `None` để xóa". `update_account_info` gán thẳng cả 3 field (`account_service.py:99-101`). Đã tái hiện: gọi `update_account_info(id, AccountUpdateDTO(display_name="OnlyName"))` khiến `note` và `tags` bị xóa thành `None`.

Với form chỉnh sửa đầy đủ của UI, hành vi này chấp nhận được nếu được ghi rõ trong contract. Nếu UI/API muốn PATCH từng phần, cần sentinel `UNSET` hoặc DTO riêng.

**Phát hiện P2 — Thiếu API xóa mật khẩu:**

Repository đã có `update_password_blob(account_id, None)` (`sqlite_account_repo.py:316`), nhưng Service không expose method tương ứng. UI hiện không có cách xóa mật khẩu đã lưu mà không xóa tài khoản.

---

### 3.4. DELETE — ✅ Đã xong

**API:**

| Method | File:line | Hành vi |
| :--- | :--- | :--- |
| `delete_account(account_id)` | `account_service.py:108` | Kiểm tra tồn tại, xóa, log masked |
| `delete_accounts_bulk(account_ids)` | `account_service.py:115` | Lọc ID > 0, dedupe, xóa một transaction |

**Đã verify:**

- `test_delete_account_success_and_not_found`
- `test_delete_accounts_bulk`
- `test_delete_accounts_bulk_deduplicates_and_ignores_invalid_ids`
- `test_delete_cascades_sync_errors`
- `test_cascading_delete_removes_errors_on_account_service_delete`
- `test_bulk_delete_ignores_missing_ids_and_returns_deleted_count`
- `test_delete_account_removes_password_blob`

**Cascade delete:** Đã xác nhận cả bằng test và probe runtime. Xóa account xóa sạch `sync_account_errors` liên quan; xóa sync batch cũng cascade errors.

**Ghi chú nhỏ:** `delete_account` bỏ qua giá trị trả về của `repo.delete()` và luôn trả `True` sau khi `get_account()` thành công (`account_service.py:110-113`). Nếu dòng bị xóa bởi tiến trình khác ngay sau bước kiểm tra, API vẫn báo `True`. Mức độ ảnh hưởng thấp.

---

## 4. BULK OPERATIONS

### 4.1. Bulk create / import — ✅ Cơ bản, có một lỗi contract

| API | File:line | Đặc điểm |
| :--- | :--- | :--- |
| `SqliteAccountRepository.create_bulk(accounts)` | `sqlite_account_repo.py:282` | Một transaction + `executemany`, trả rowcount |
| `AccountService.import_accounts_bulk(batch_dtos)` | `account_service.py:147` | Validate từng dòng, mã hóa mật khẩu, đếm trùng, gom lỗi, một lần ghi bulk |

**Đã verify:**

- `test_create_bulk_inserts_one_thousand_password_accounts_under_500ms`
- `test_create_bulk_opens_one_transaction_for_all_rows`
- `test_create_bulk_empty_list_returns_zero`
- `test_import_accounts_bulk_encrypts_every_password`
- `test_import_accounts_bulk_counts_existing_and_repeated_identifiers`
- `test_import_accounts_bulk_collects_validation_errors`
- `test_import_accounts_bulk_accepts_items_without_passwords`
- `test_import_accounts_bulk_respects_account_limit`
- `test_bulk_import_one_thousand_accounts_with_passwords`
- `test_bulk_import_reports_duplicates_and_validation_errors`
- Perf: chèn 10.000 tài khoản có mật khẩu < 2.500 ms; chèn 1.000 tài khoản < 800 ms

**Phát hiện P1 — `create_bulk` trả sai loại lỗi khi trùng identifier:**

Khi gọi trực tiếp `repo.create_bulk([Account(identifier="đã_tồn_tại")])`, SQLite ném `IntegrityError`, nhưng `create_bulk` không bắt và map sang `AccountDuplicateError`. `transaction()` bọc lại thành `PersistenceError`. Đã tái hiện:

```text
bulk duplicate error type: PersistenceError
```

Trong luồng `import_accounts_bulk`, Service đã pre-check trùng nên bình thường không lộ lỗi này. Tuy nhiên, nếu có race condition giữa hai tiến trình import, **toàn bộ batch bị rollback** và UI nhận `PersistenceError` thay vì thông tin "bỏ qua bao nhiêu dòng trùng". Nên dùng `INSERT OR IGNORE` và trả về `(inserted, skipped)`, hoặc bắt `IntegrityError` và map đúng exception.

**Ghi chú khác:**

- `create_bulk` không gán `id` ngược lại vào các entity đã chèn; Service chỉ trả `inserted_count`. Nếu UI cần ID sau import, cần bổ sung.
- `import_accounts_bulk` đọc `list_all()` để lấy toàn bộ identifier hiện có (`account_service.py:152`). Với 30.000–50.000 tài khoản, đây là chi phí O(N) mỗi lần import; nên dùng `list_identifiers()` hoặc kiểm tra theo batch.

### 4.2. Bulk delete — ✅ Đã xong

- `delete_accounts_bulk` lọc ID dương, dedupe bằng `dict.fromkeys`, trả 0 nếu rỗng (`account_service.py:115-120`).
- Repository dùng một câu `DELETE ... WHERE id IN (...)` trong một transaction (`sqlite_account_repo.py:331-337`).
- ID không tồn tại được bỏ qua; trả về số dòng thực xóa.
- Đã verify cascade xóa errors khi bulk delete.

### 4.3. Bulk update — ❌ Chưa có

Không có API cập nhật hàng loạt `tags`, `note`, `display_name`, `auth_state` hay trạng thái đồng bộ ở tầng Service. Hiện tại chỉ có bulk create/delete. Nếu UI cần "gắn tag hàng loạt" hoặc "đánh dấu cần xác thực lại hàng loạt", phải bổ sung.

---

## 5. PHÂN TRANG, FILTERING VÀ SORTING

### 5.1. Repository — ✅ Phân trang hoạt động

`SqliteAccountRepository.search_and_filter(filter_dto, offset=0, limit=1000)`:

- Xây dựng `WHERE` động, parameterized, chống SQL injection.
- `LIKE` được escape `%`, `_`, `\` bằng `_escape_like` (`sqlite_account_repo.py:28-29`).
- Luôn `ORDER BY id ASC LIMIT ? OFFSET ?` (`sqlite_account_repo.py:180-184`).
- Clamp `limit`/`offset` về không âm.
- Đã test phân trang trang 1/2/cuối và offset vượt quá dữ liệu.

### 5.2. Service — ❌ Chưa expose phân trang

`search_accounts` gọi `self._repo.search_and_filter(filter_dto)` không truyền `offset/limit` (`account_service.py:91-93`). Hệ quả:

- UI không thể lấy trang tiếp theo.
- Kết quả bị cắt im lặng ở 1.000 dòng.
- Không có `total` để tính số trang hoặc thanh cuộn.

### 5.3. Sorting — ❌ Chưa có

Không có tham số sort trong `AccountFilterDTO` hay Service. Repository hard-code `ORDER BY id ASC`. UI không thể sắp xếp theo:

- `identifier`
- `display_name`
- `balance_amount`
- `balance_updated_at`
- `last_sync_status`
- `created_at` / `updated_at`

Nếu thêm sort, bắt buộc dùng **whitelist cột** (enum), không nối chuỗi từ input người dùng, để giữ an toàn SQL injection.

### 5.4. Filtering — ⚠️ Cơ bản, thiếu một số nhu cầu FR-05

Hiện có:

| Filter | Hành vi | Ghi chú |
| :--- | :--- | :--- |
| `search_query` | `identifier`, `display_name`, `note` | Không tìm trong `tags` |
| `sync_status` | So khớp chính xác | Dùng được index |
| `auth_state` | So khớp chính xác | Dùng được index |
| `tag` | `tags LIKE '%x%' OR tags = 'x'` | Có thể false positive |

**Thiếu:**

- Lọc `balance_amount IS NULL` / `IS NOT NULL` để đáp ứng "nhận diện nhanh tài khoản chưa có số dư" (FR-05).
- Lọc khoảng thời gian `balance_updated_at` (ví dụ: dữ liệu cũ hơn 24 giờ).
- Lọc theo cờ lỗi gần nhất ngoài `sync_status` (ví dụ: có lỗi trong batch gần nhất).
- Tìm kiếm trong `tags` bằng `search_query`.

**Rủi ro false positive của tag:** `tags LIKE '%US%'` sẽ khớp cả tag `RUSSIA` hoặc `FAMILY` nếu chuỗi con xuất hiện. Đã xác nhận qua query plan và logic. Nếu tag là dữ liệu có cấu trúc, nên chuẩn hóa thành bảng `account_tags(account_id, tag)` hoặc dùng JSON1 với index riêng.

### 5.5. Benchmark 30.000 tài khoản

Đo trên SQLite WAL disk, 30.000 dòng, cache đã ấm:

| Thao tác | Thời gian | Ghi chú |
| :--- | ---: | :--- |
| Bulk insert 30.000 tài khoản | **392 ms** | Vượt tốt chỉ tiêu 10.000 < 2.500 ms |
| Trang đầu `offset=0, limit=100` | **0,63 ms** | Rất nhanh |
| Trang giữa `offset=15.000, limit=100` | **0,80 ms** | OFFSET sâu vẫn ổn ở 30k |
| Lọc `sync_status=FAILED, limit=100` | **0,65 ms** | Dùng index |
| Search `LIKE '%user123%', limit=100` | **2,72 ms** | Full scan nhưng vẫn đạt NFR |
| `COUNT(*)` toàn bảng | **0,03 ms** | Có thể thêm API count gần như miễn phí |
| `list_all()` 30.000 dòng | **234 ms** | **Vượt ngưỡng UI phản hồi 200 ms** |

**Kết luận:** SQLite và index hiện tại **không phải nút cổ chai**. Nút cổ chai nằm ở contract Service thiếu phân trang/count và việc dùng `list_all()` cho UI.

### 5.6. Query plan

| Truy vấn | Plan |
| :--- | :--- |
| `ORDER BY id LIMIT 100` | `SCAN accounts` (theo thứ tự PK, chấp nhận được) |
| `WHERE last_sync_status = ? LIMIT 100` | `SEARCH accounts USING INDEX idx_accounts_last_sync_status` |
| `WHERE auth_state = ?` | `SEARCH accounts USING INDEX idx_accounts_auth_state` |
| `WHERE identifier LIKE '%...%'` | `SCAN accounts` (không thể dùng index với wildcard đầu) |
| `WHERE tags LIKE '%...%'` | `SCAN accounts`; **`idx_accounts_tags` không được dùng** |

---

## 6. DATABASE SCHEMA, INDEX VÀ PRAGMA

### 6.1. PRAGMA — ✅ Đúng cấu hình

Đã verify trên DB disk bằng `test_pragmas_on_disk_database` và probe runtime:

| PRAGMA | Giá trị | Đánh giá |
| :--- | :--- | :--- |
| `journal_mode` | `WAL` | ✅ Đúng yêu cầu |
| `synchronous` | `1` (NORMAL) | ✅ Cân bằng durability/performance |
| `foreign_keys` | `1` (ON) | ✅ Bắt buộc cho cascade |
| `busy_timeout` | `5000` ms | ✅ |
| `cache_size` | `-64000` (64 MB) | ✅ |
| `temp_store` | `2` (MEMORY) | ✅ |
| `encoding` | `UTF-8` | ✅ |
| `wal_autocheckpoint` | `1000` page (mặc định) | ✅ Không cần đổi |
| `auto_vacuum` | `0` (NONE) | ⚠️ Xem phát hiện bên dưới |

Mỗi kết nối phải đi qua `create_connection()` hoặc `configure_connection()` để có đủ PRAGMA. Nếu Frontend hoặc test tự mở `sqlite3.connect()` mà không gọi `configure_connection`, `foreign_keys` sẽ OFF và cascade delete không hoạt động.

### 6.2. Bảng và ràng buộc — ✅ Đầy đủ

`accounts` (`schema.sql:12-42`):

- `identifier TEXT NOT NULL COLLATE NOCASE` + `UNIQUE` → chống trùng không phân biệt hoa thường.
- `auth_state` CHECK đúng 3 trạng thái.
- `last_sync_status` CHECK đúng 5 trạng thái.
- `balance_currency` CHECK `NULL` hoặc đúng 3 ký tự.
- `balance_source` CHECK đúng nguồn hợp lệ.
- `balance_amount` cho phép `NULL`, không có default `0` → đúng invariant "không suy diễn số dư".
- Trigger `trg_accounts_updated_at` tự cập nhật `updated_at` sau UPDATE.

`sync_account_errors` (`schema.sql:83-96`):

- FK `batch_id` → `sync_batches(id) ON DELETE CASCADE`.
- FK `account_id` → `accounts(id) ON DELETE CASCADE`.

Đã verify cascade bằng test và probe runtime: xóa account → errors giảm từ 1 còn 0.

### 6.3. Index — ⚠️ Đủ cho filter, chưa tối ưu cho tag/search

| Index | Cột | Trạng thái sử dụng |
| :--- | :--- | :--- |
| `sqlite_autoindex_accounts_1` | `identifier` (UNIQUE) | ✅ Dùng cho get/exists |
| `idx_accounts_auth_state` | `auth_state` | ✅ Dùng cho filter |
| `idx_accounts_last_sync_status` | `last_sync_status` | ✅ Dùng cho filter |
| `idx_accounts_balance_updated_at` | `balance_updated_at` | ✅ Sẵn sàng cho lọc dữ liệu cũ |
| `idx_accounts_tags` | `tags` partial | ❌ Không dùng bởi `LIKE '%x%'` |
| `idx_sync_batches_started_at` | `started_at DESC` | ✅ |
| `idx_sync_account_errors_batch_account` | `(batch_id, account_id)` | ✅ |
| `idx_sync_account_errors_code` | `error_code` | ✅ |

**Khuyến nghị tùy chọn khi mở rộng:**

- Nếu cần sort/filter kết hợp thường xuyên, thêm composite index `(last_sync_status, id)` và `(auth_state, id)` để tránh bước sort.
- Nếu search văn bản lớn hơn 50.000 dòng, cân nhắc FTS5; hiện tại 2,72 ms cho 30.000 dòng nên **chưa cần**.
- Tag nên chuẩn hóa thành bảng phụ nếu cần lọc chính xác và index thực sự có tác dụng.

### 6.4. Migration — ✅ Đã xong

- `TARGET_SCHEMA_VERSION = 2` (`migrations.py:13`).
- Database mới chạy toàn bộ `schema.sql` và đặt `user_version = 2`.
- Database v1 được nâng cấp bằng `ALTER TABLE accounts ADD COLUMN encrypted_password_blob BLOB NULL` (`migrations.py:88-104`).
- Có test: fresh schema, idempotent, v1 → v2 giữ dữ liệu, reopen, migration khi cột đã tồn tại, version cao hơn bị từ chối.

### 6.5. Phát hiện P2 — `incremental_vacuum` là no-op

`prune_old_batches` gọi `PRAGMA incremental_vacuum` sau khi xóa batch (`sqlite_account_repo.py:547`). Tuy nhiên database được tạo với `auto_vacuum = 0` (NONE), nên lệnh này **không thu hồi dung lượng**. Muốn có tác dụng, phải đặt `PRAGMA auto_vacuum = INCREMENTAL` trước khi tạo bảng (hoặc chạy `VACUUM` đầy đủ). Đây là vấn đề dung lượng dài hạn, không chặn CRUD.

---

## 7. TẦNG SERVICE: CONTRACT HIỆN CÓ

### 7.1. Danh sách method

| Method | Input | Output | Exception chính | Test | Sẵn sàng UI |
| :--- | :--- | :--- | :--- | :---: | :---: |
| `create_account` | `AccountCreateDTO` | `Account` | `InvalidIdentifierError`, `ValidationError`, `InvalidPasswordError`, `AccountDuplicateError`, `AccountLimitExceededError` | ✅ | ✅ |
| `get_account` | `int` | `Account` | `RecordNotFoundError` | ✅ | ✅ |
| `get_by_identifier` | `str` | `Account \| None` | — | ✅ | ✅ |
| `list_accounts` | — | `list[Account]` | — | ✅ | ❌ (30k) |
| `search_accounts` | `AccountFilterDTO` | `list[Account]` | — | ✅ | ⚠️ (thiếu page/count) |
| `update_account_info` | `int`, `AccountUpdateDTO` | `Account` | `ValidationError`, `RecordNotFoundError` | ✅ | ⚠️ (full replace + race) |
| `update_account_password` | `int`, `str` | `Account` | `InvalidPasswordError`, `RecordNotFoundError` | ✅ | ⚠️ (race) |
| `get_account_password` | `int` | `str \| None` | `RecordNotFoundError` | ✅ | ⚠️ (plaintext, chỉ cho auth worker) |
| `update_auth_credentials` | `int`, `bytes` | `Account` | `ValidationError`, `RecordNotFoundError` | ✅ | ⚠️ (race) |
| `clear_auth_credentials` | `int` | `Account` | `RecordNotFoundError` | ✅ | ✅ |
| `delete_account` | `int` | `bool` | `RecordNotFoundError` | ✅ | ✅ |
| `delete_accounts_bulk` | `list[int]` | `int` | — | ✅ | ✅ |
| `import_accounts_bulk` | `list[AccountBatchItemDTO]` | `tuple[int, int, list[str]]` | `AccountLimitExceededError` | ✅ | ⚠️ (chưa có parser file) |
| **`count_accounts`** | `AccountFilterDTO` | `int` | — | ❌ | ❌ **thiếu** |
| **`search_accounts_page`** | filter + offset + limit | page DTO | — | ❌ | ❌ **thiếu** |
| **`update_account_metadata` / patch** | patch DTO | `Account` | — | ❌ | ❌ **thiếu** |
| **`clear_account_password`** | `int` | `Account` | — | ❌ | ❌ **thiếu** |
| **`get_accounts_by_ids`** | `list[int]` | `list[Account]` | — | ❌ | ❌ **thiếu** |
| **`update_accounts_bulk`** | ids + fields | `int` | — | ❌ | ❌ (tùy chọn) |

### 7.2. DTO hiện có

Trong `core/entities.py`:

- `AccountCreateDTO` — `identifier`, `password`, `display_name`, `note`, `tags`.
- `AccountUpdateDTO` — `display_name`, `password`, `note`, `tags` (không có sentinel phân biệt "không đổi").
- `AccountBatchItemDTO` — cùng shape với create, dùng cho import.
- `AccountFilterDTO` — `search_query`, `sync_status`, `auth_state`, `tag` (không có sort, balance, pagination).
- `AccountBalanceUpdateDTO` — dùng cho worker đồng bộ, không phải UI.

**Thiếu cho Frontend:**

- `AccountPageDTO` (items, total, offset, limit).
- `AccountListItemDTO` / read model không chứa ciphertext blob.
- `AccountSortField` enum + `sort_desc`.
- `AccountPatchDTO` có sentinel hoặc contract PATCH rõ ràng.
- `AccountSummaryDTO` (tổng, theo trạng thái) nếu UI có status bar.

### 7.3. Protocol hiện có

`AccountRepositoryProtocol` (`protocols.py:21-119`) đã khai báo đủ cho CRUD, bulk, balance và sync batch. Điểm thiếu so với nhu cầu UI:

- `count_and_filter(filter_dto)` hoặc `count(filter_dto)`.
- `search_and_filter` đã có `offset/limit` — chỉ cần Service truyền qua.
- `list_identifiers()` để tránh `list_all()` khi import.
- `get_by_ids(ids)`.
- `update_profile(...)` / `update_password_blob(...)` đã có một phần.
- Sort tham số trong `search_and_filter` hoặc DTO.

### 7.4. Error handling

Ưu điểm:

- Exception hierarchy rõ ràng, phân biệt validation / persistence / security / balance / cancellation (`core/exceptions.py`).
- `transaction()` rollback và bọc lỗi SQLite thành `PersistenceError`, giữ nguyên `AppError` (`connection.py:106-123`).
- Repository map `IntegrityError` của `create` thành `AccountDuplicateError`.

Vấn đề:

- `create_bulk` không map `IntegrityError` → `PersistenceError` (đã nêu).
- `AccountDuplicateError` tại repository chứa nguyên email trong message (`sqlite_account_repo.py:230`), trong khi quy ước dự án yêu cầu exception message mặc định phải qua sanitizer. Service thì dùng message chung, an toàn hơn. Nên thống nhất.
- Chưa có mã lỗi ổn định (`ErrorCode` enum) để UI map sang thông báo đa ngôn ngữ. Hiện UI phải bắt theo class exception.

### 7.5. Vấn đề kiến trúc

- `services/account_service.py:22` import trực tiếp `xbox_manager.infrastructure.security.sanitizer.mask_email`. Theo Clean Architecture, tầng application không nên phụ thuộc trực tiếp vào implementation infrastructure; nên đưa hàm masking vào core utility hoặc inject qua port.
- Chưa có bootstrap/DI container. `__main__.py` chỉ in version, không khởi tạo DB/repo/service. Frontend phải tự lắp:
  - `create_connection()`
  - `initialize_database()`
  - `SqliteAccountRepository()`
  - `WindowsDpapiSecretStore()` / fallback
  - `AccountService()`
- Chưa có quy ước thread/connection cho UI. Repository nhận một `sqlite3.Connection` dùng chung (`check_same_thread=False`). Nếu nhiều worker thread cùng dùng một connection, cần serialize hoặc cấp connection riêng; nếu không sẽ gặp lỗi transaction lồng nhau hoặc tranh chấp ghi.

---

## 8. NHỮNG GÌ ĐÃ VERIFY VÀ CHƯA VERIFY

### 8.1. Đã verify

| Nhóm | Nội dung | Bằng chứng |
| :--- | :--- | :--- |
| CRUD đơn lẻ | Create/Get/Update/Delete lifecycle | `test_account_lifecycle_end_to_end` |
| Chuẩn hóa | Trim/lowercase identifier, case-insensitive duplicate | Unit + integration |
| Giới hạn | 50.000 tài khoản, độ dài field, độ dài mật khẩu | `test_create_account_limit_exceeded_raises_error`, `test_create_account_rejects_oversized_fields` |
| Bulk | Insert 1.000/10.000, import có mật khẩu, duplicate, validation errors | Integration + perf |
| Delete | Cascade errors, bulk delete, missing IDs | Integration |
| Balance invariant | `NULL` không biến thành `0.0` qua CRUD | `test_balance_amount_none_is_strictly_preserved`, `test_balance_invariants_preserved` |
| Search | Multi-column, ESCAPE, AND semantics, SQL injection literal | `TestSqliteAccountSearchAndFilter` |
| Pagination | Offset/limit ở repository | `test_search_supports_offset_and_limit_pagination` |
| Security | Mật khẩu mã hóa, không plaintext trong DB/log, DPAPI fallback | Unit + integration + safe logging audit |
| Schema | PRAGMA, WAL, migration v1→v2, FK cascade | Integration |
| Quality | Ruff, mypy strict, coverage | Chạy trực tiếp |

### 8.2. Chưa verify / chưa có test

| Nội dung | Mức độ |
| :--- | :--- |
| Phân trang qua `AccountService` | ❌ Không tồn tại API |
| `count_accounts` và page DTO | ❌ Không tồn tại API |
| Sorting | ❌ Không tồn tại API |
| Lost update khi worker đồng bộ ghi xen giữa | ❌ Không có test; đã tái hiện thủ công |
| `create_bulk` với identifier trùng | ❌ Không có test; đã tái hiện thủ công |
| `update_account_info` chỉ truyền một field | ❌ Không có test; đã tái hiện thủ công |
| Tag false positive (`US` khớp `RUSSIA`) | ❌ Không có test |
| Xóa mật khẩu qua Service | ❌ Không tồn tại API |
| Hiệu năng list/search 30.000 qua Service | ❌ Chưa có test tự động; đã benchmark thủ công |
| Đồng thời nhiều thread/connection | ❌ Chưa có test |
| Contract test cho Frontend/MVVM | ❌ Chưa có UI |

---

## 9. BACKLOG KHOẢNG TRỐNG CHO FRONTEND

### P0 — Chặn tích hợp danh sách lớn

#### P0-01. Thêm API phân trang + tổng số lượng

Đề xuất contract:

```python
@dataclass(slots=True, frozen=True)
class AccountPageDTO:
    items: list[Account]
    total: int
    offset: int
    limit: int


class AccountService:
    def search_accounts_page(
        self,
        filter_dto: AccountFilterDTO,
        offset: int = 0,
        limit: int = 100,
    ) -> AccountPageDTO: ...

    def count_accounts(self, filter_dto: AccountFilterDTO) -> int: ...
```

Cần thêm vào `AccountRepositoryProtocol` và `SqliteAccountRepository`:

```python
def count_and_filter(self, filter_dto: AccountFilterDTO) -> int: ...
```

Tiêu chí hoàn thành:

- UI lấy được trang bất kỳ với `total` chính xác.
- `limit` bị clamp trong khoảng an toàn (ví dụ 1–1.000).
- Có test unit + integration cho trang đầu, trang giữa, offset vượt dữ liệu, filter + page kết hợp.
- `QAbstractTableModel.rowCount()` lấy từ `total`.

#### P0-02. Không dùng `list_accounts()` cho UI 30k

Giữ `list_accounts()` cho test/export nhỏ, nhưng Frontend phải dùng `search_accounts_page`. Có thể thêm cảnh báo trong docstring hoặc giới hạn mềm. Đo thực tế `list_all()` 30.000 dòng mất 234 ms, chưa tính thời gian render.

#### P0-03. Sửa lost update

Chọn một trong hai hướng:

**Hướng A — Targeted update (khuyến nghị):**

- Thêm `update_profile(account_id, display_name, note, tags)` chỉ UPDATE 3 cột.
- `update_account_password` dùng `update_password_blob()` đã có thay vì `repo.update(entity)`.
- `update_auth_credentials` / `clear_auth_credentials` dùng method chỉ UPDATE `encrypted_secret_blob`, `auth_state`.
- Không đọc entity trước khi ghi nếu không cần.

**Hướng B — Optimistic locking:**

- Thêm cột `version` hoặc dùng `updated_at` làm điều kiện `WHERE id = ? AND updated_at = ?`.
- Ném `ConcurrencyConflictError` khi rowcount = 0.

Tiêu chí hoàn thành: có test mô phỏng worker cập nhật balance xen giữa update profile; balance mới phải được giữ nguyên.

#### P0-04. Làm rõ ngữ nghĩa PATCH của `AccountUpdateDTO`

- Nếu chấp nhận full replace: ghi rõ trong docstring và UI luôn gửi đủ 3 field.
- Nếu muốn PATCH: thêm sentinel `UNSET` hoặc DTO riêng, chỉ gán field nào được truyền.
- Thêm test: chỉ truyền `display_name` thì `note`/`tags` không đổi (nếu chọn PATCH).

### P1 — Cần cho trải nghiệm đầy đủ

#### P1-01. Sorting có whitelist

Thêm `AccountSortField(StrEnum)` và `sort_desc: bool` vào `AccountFilterDTO`. Repository map enum → tên cột whitelist; không nội suy chuỗi tùy ý.

#### P1-02. Xử lý trùng trong `create_bulk`

Dùng `INSERT OR IGNORE` hoặc bắt `IntegrityError`, trả `(inserted_count, skipped_count)`. Không để một dòng trùng làm rollback toàn batch import. Có test cho bulk có duplicate.

#### P1-03. Tối ưu kiểm tra giới hạn và duplicate khi import

- Thêm `count_accounts()` thay cho `len(list_all())`.
- Thêm `list_identifiers()` hoặc kiểm tra trùng theo batch.
- Tránh tải ciphertext blob khi chỉ cần đếm/so khớp.

#### P1-04. Bổ sung filter theo số dư và dữ liệu cũ

Thêm các field gợi ý vào `AccountFilterDTO`:

- `has_balance: bool | None`
- `balance_updated_before: datetime | None`
- `balance_updated_after: datetime | None`

Phục vụ FR-05 "nhận diện nhanh tài khoản chưa có số dư hoặc đang gặp lỗi".

#### P1-05. Chuẩn hóa tag

- Thay `LIKE '%tag%'` bằng so khớp theo delimiter (ví dụ `,tag,` sau khi bọc) hoặc bảng `account_tags`.
- Thêm test chống false positive: tag `US` không được khớp `RUSSIA`.

#### P1-06. Thêm API xóa mật khẩu

`clear_account_password(account_id) -> Account`, dùng `update_password_blob(account_id, None)`. Có test xác nhận token và các field khác không đổi.

#### P1-07. Contract import từ file

FR-01 yêu cầu import từ `email:password`, CSV/TXT. Service hiện chỉ nhận `list[AccountBatchItemDTO]`. Cần một parser/service riêng:

- `parse_import_file(path) -> ImportPreviewDTO`
- `import_accounts_bulk(...)` giữ nguyên để nhận dữ liệu đã parse.
- Trả về preview: số dòng hợp lệ, trùng, lỗi, trước khi commit.

#### P1-08. Bootstrap và mô hình thread

Cung cấp factory khởi tạo application context và quy ước connection cho worker thread. UI không nên tự ghép infrastructure. Ví dụ:

```python
@dataclass(slots=True)
class ApplicationContext:
    connection: sqlite3.Connection
    repository: SqliteAccountRepository
    secret_store: SecretStoreProtocol
    account_service: AccountService


def build_application_context(db_path: Path | None = None) -> ApplicationContext: ...
```

### P2 — Cải thiện chất lượng, không chặn MVP

- **P2-01.** Read model `AccountListItemDTO` không chứa `encrypted_secret_blob` / `encrypted_password_blob`, kèm `view_state` tính sẵn.
- **P2-02.** `get_accounts_by_ids(ids)` cho multi-select và bulk sync.
- **P2-03.** Bulk update metadata/tags (nếu UI cần).
- **P2-04.** Export dữ liệu có bảo vệ (TechSpec §125, §159) nếu MVP bật.
- **P2-05.** `ErrorCode` enum ổn định để UI map message.
- **P2-06.** Chuyển `mask_email` khỏi import infrastructure trong Service; thống nhất sanitize message của `AccountDuplicateError`.
- **P2-07.** Sửa `incremental_vacuum` bằng `auto_vacuum = INCREMENTAL` hoặc `VACUUM` định kỳ.
- **P2-08.** `create_bulk` gán ID ngược lại entity nếu UI cần.
- **P2-09.** Thêm log cho `update_account_password` (hiện không log).
- **P2-10.** `delete_account` phản ánh đúng kết quả `repo.delete()`.

---

## 10. LỘ TRÌNH ĐỀ XUẤT

### Giai đoạn A — Mở khóa Frontend (P0)

1. Thêm `count_and_filter` vào protocol + repository + test.
2. Thêm `AccountPageDTO`, `search_accounts_page`, `count_accounts` vào Service + test.
3. Refactor update sang targeted update hoặc optimistic locking + test lost update.
4. Chốt và test ngữ nghĩa PATCH của `AccountUpdateDTO`.

**Exit criteria:** UI dựng được `QAbstractTableModel` với `rowCount = total`, cuộn/lật trang không cần `list_all()`, và không mất balance khi sync chạy nền.

### Giai đoạn B — Hoàn thiện trải nghiệm danh sách (P1)

1. Sorting whitelist.
2. Bulk duplicate handling.
3. Filter theo số dư / dữ liệu cũ.
4. Tag chính xác.
5. Clear password API.
6. Import parser + preview.
7. Application context/thread model.

**Exit criteria:** đủ thao tác cho màn hình danh sách: search, filter, sort, phân trang, bulk import/delete, sửa/xóa mật khẩu.

### Giai đoạn C — Đóng gói và an toàn dài hạn (P2)

1. Read model tách ciphertext.
2. Error code.
3. Export/import backup.
4. Vacuum/auto_vacuum.
5. Refactor layering.

---

## 11. KẾT LUẬN

- **CRUD cơ bản: ĐẠT.** Create, Read/Get, Update, Delete đều có implementation, validation, exception và test.
- **Bulk create/delete: ĐẠT ở mức cơ bản.** Có transaction, benchmark tốt; cần sửa contract lỗi trùng của `create_bulk`.
- **Pagination/filter: Repository ĐẠT, Service CHƯA ĐẠT.** Thiếu `offset/limit`, `count`, page DTO và sort.
- **Schema/index/pragma: ĐẠT.** WAL, 7 PRAGMA, FK cascade, UNIQUE NOCASE, migration v2 đều hoạt động và có test. Index `tags` không hữu dụng với truy vấn hiện tại; vacuum chưa hiệu quả.
- **Tầng Service: Đủ cho CRUD cơ bản, chưa đủ cho UI danh sách 30k.** Cần bổ sung 4 nhóm P0 trước khi Frontend ráp màn hình chính.
- **Test: 200/200 pass, coverage 88,41%, `AccountService` 100%.** Các gap P0 hiện chưa có test vì API chưa tồn tại hoặc hành vi chưa được đặc tả.

**Khuyến nghị:** triển khai Giai đoạn A ngay trước khi bắt đầu `AccountTableModel`/ViewModel. Không nên để Frontend gọi `list_accounts()` hoặc `search_accounts()` hiện tại cho danh sách chính vì sẽ vi phạm NFR-01 và không thể cuộn ảo hóa đúng.

---

## PHỤ LỤC A — LỆNH TÁI LẬP

```bash
uv run ruff format --check
uv run ruff check
uv run mypy src/
uv run pytest -v --cov=xbox_manager --cov-report=term-missing --cov-fail-under=80
uv run pytest tests/perf/ -v
```

Kết quả tại thời điểm kiểm toán:

```text
200 passed in 0.99s
TOTAL 906 statements, 105 missed, 88.41% coverage
ruff format: 48 files already formatted
ruff check: All checks passed
mypy: Success: no issues found in 22 source files
```

## PHỤ LỤC B — KỊCH BẢN PROBE ĐÃ CHẠY

| Kịch bản | Kết quả |
| :--- | :--- |
| Insert 30.000 account vào WAL disk | 392 ms |
| `search_and_filter` trang 0/100 | 0,63 ms |
| `search_and_filter` offset 15.000/100 | 0,80 ms |
| `search_accounts` khi có 1.201 bản ghi | Chỉ trả 1.000 bản ghi |
| `list_all()` 30.000 bản ghi | 234 ms |
| `COUNT(*)` 30.000 bản ghi | 0,03 ms |
| `create_bulk` với identifier trùng | `PersistenceError` (không phải `AccountDuplicateError`) |
| `update_account_info` chỉ truyền `display_name` | `note` và `tags` bị xóa thành `None` |
| Worker cập nhật balance xen giữa update profile | Balance mới bị ghi đè thành `None` |
| Xóa account có sync error | Cascade xóa error thành công |
| `PRAGMA auto_vacuum` | `0`; `incremental_vacuum` không thu hồi dung lượng |
