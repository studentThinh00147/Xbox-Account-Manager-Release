# Xbox Account Manager

Ứng dụng Windows Desktop quản lý tập trung nhiều tài khoản Xbox/Microsoft, theo dõi số dư và đồng bộ dữ liệu cục bộ an toàn theo nguyên lý Local-First, Zero Plaintext Secrets.

---

## 1. Tính năng & Tác dụng chính

- **Quản lý tài khoản tập trung**: Thêm, sửa, xóa, tìm kiếm và phân nhóm tối đa 1.000 tài khoản Microsoft/Xbox trên cùng một giao diện.
- **Theo dõi số dư trực quan**: Hiển thị số dư chuẩn hóa (ISO-4217), phân loại trạng thái độ tươi của dữ liệu (`Fresh`, `Stale`, `NoData`, `NeedsReauth`, `Error`).
- **Kiến trúc Local-First & Tự chủ (Backend-less)**: Không thông qua bất kỳ server trung gian của bên thứ ba nào; toàn bộ CSDL và cấu hình được lưu trữ cục bộ.
- **Bảo mật chuẩn công nghiệp**: Mọi token phiên được mã hóa an toàn bằng **Windows DPAPI** (`CurrentUser`). Không lưu mật khẩu; tự động che giấu (mask/sanitize) thông tin định danh và bí mật trong log.
- **Hiệu năng cao & Không chặn UI**: Sử dụng SQLite chế độ **Write-Ahead Logging (WAL)** và kết xuất ảo hóa qua `QAbstractTableModel` của PySide6, đảm bảo giao diện luôn mượt mà khi xử lý hàng ngàn bản ghi.

---

## 2. Cấu trúc Mã nguồn (Codebase Structure)

Dự án áp dụng mô hình **Pragmatic Clean Architecture** theo chuẩn đóng gói Python hiện đại (`src-layout`), tách biệt nghiêm ngặt các phân tầng:

```text
Xbox-Account-Manager/
├── docs/                                           # Tài liệu kiến trúc và đặc tả kỹ thuật
│   ├── PRD.md                                      # Yêu cầu sản phẩm (Product Requirements)
│   ├── TechSpec.md                                 # Đặc tả kỹ thuật nền tảng
│   ├── DatabaseSchema.md                           # Thiết kế CSDL SQLite & DDL
│   ├── Architecture.md                             # Tài liệu kiến trúc hệ thống
│   └── INFRA_IMPLEMENTATION_PLAN.md                # Kế hoạch triển khai hạ tầng chi tiết
│
├── src/
│   └── xbox_manager/
│       ├── __init__.py                             # Package metadata & __version__
│       ├── __main__.py                             # Entry point: python -m xbox_manager
│       │
│       ├── core/                                   # 1. CORE DOMAIN LAYER (Pure Python)
│       │   ├── entities.py                         # Dataclasses: Account, SyncBatch, SyncAccountError
│       │   ├── value_objects.py                    # Enums: AuthState, SyncStatus, TriggerType, ViewState
│       │   ├── protocols.py                        # Interfaces: AccountRepositoryProtocol, SecretStoreProtocol
│       │   └── exceptions.py                       # Phân cấp ngoại lệ chuẩn (AppError, ...)
│       │
│       ├── infrastructure/                         # 2. INFRASTRUCTURE LAYER (Adapters & I/O)
│       │   ├── db/
│       │   │   ├── schema.sql                      # DDL SQLite chuẩn (3 bảng, trigger, indexes)
│       │   │   ├── connection.py                   # Quản lý kết nối SQLite, 7 PRAGMAs & WAL mode
│       │   │   ├── migrations.py                   # Quản lý schema version qua PRAGMA user_version
│       │   │   └── sqlite_account_repo.py          # Triển khai AccountRepositoryProtocol
│       │   ├── security/
│       │   │   ├── sanitizer.py                    # Bộ lọc làm sạch dữ liệu và che giấu bí mật
│       │   │   └── dpapi_store.py                  # Windows DPAPI Secret Store (kèm dev fallback)
│       │   └── microsoft/                          # Reverse Login & Internal API adapters (giai đoạn sau)
│       │
│       ├── services/                               # 3. USE CASES / SERVICE LAYER (Điều phối nghiệp vụ)
│       │
│       ├── ui/                                     # 4. PRESENTATION LAYER (PySide6 MVVM)
│       │   ├── models/                             # QAbstractTableModel ảo hóa & QSortFilterProxyModel
│       │   ├── viewmodels/                         # Cầu nối Signals/Slots giữa Service và UI
│       │   └── views/                              # QTableView, Dialogs và giao diện người dùng
│       │
│       └── utils/                                  # TIỆN ÍCH DÙNG CHUNG
│           ├── time_utils.py                       # Xử lý thời gian chuẩn UTC ISO-8601 & Freshness
│           └── logging_config.py                   # Xoay vòng file log an toàn tại %LOCALAPPDATA%
│
├── tests/                                          # HỆ THỐNG KIỂM THỬ TOÀN DIỆN
│   ├── conftest.py                                 # Fixtures trung tâm (in-memory db, temp WAL db, mocks)
│   ├── unit/                                       # Unit tests cho entities, sanitizer, time utils, exceptions
│   ├── integration/                                # Integration tests cho SQLite WAL, repo, safe logging audit
│   └── perf/                                       # Benchmark hiệu năng ghi 1.000 bản ghi vào SQLite
│
├── pyproject.toml                                  # Cấu hình trung tâm (uv, hatchling, ruff, mypy, pytest)
└── uv.lock                                         # Lockfile cố định phiên bản dependencies
```

---

## 3. Yêu cầu & Cài đặt (Setup)

### 3.1. Yêu cầu tiên quyết
- **Hệ điều hành:** Windows 10 22H2 trở lên (hoặc Linux/macOS cho môi trường phát triển & kiểm thử).
- **Python:** Phiên bản 3.12 trở lên.
- **Trình quản lý gói:** Khuyến nghị sử dụng [uv](https://docs.astral.sh/uv/) để đạt tốc độ và tính nhất quán cao nhất.

### 3.2. Cài đặt môi trường ảo & dependencies
Khởi tạo môi trường ảo và cài đặt toàn bộ gói phụ thuộc (bao gồm nhóm dev/test):

```bash
# Clone repository
git clone https://github.com/your-repo/Xbox-Account-Manager.git
cd Xbox-Account-Manager

# Đồng bộ môi trường và dependencies với uv
uv sync
```

---

## 4. Hướng dẫn Phát triển & Kiểm thử (Development Workflow)

Tất cả các lệnh kiểm tra chất lượng mã nguồn và kiểm thử đều được cấu hình sẵn thông qua `uv run`:

### 4.1. Kiểm tra định dạng & Linter (`ruff`)
```bash
uv run ruff check
uv run ruff format --check
```

### 4.2. Kiểm tra kiểu tĩnh (`mypy` Strict Mode)
```bash
uv run mypy src/
```

### 4.3. Chạy bộ kiểm thử tự động (`pytest`)
Chạy toàn bộ 71+ bài kiểm thử đơn vị, kiểm thử tích hợp và kiểm toán an toàn dữ liệu log:
```bash
uv run pytest -v
```

Kiểm tra độ bao phủ mã nguồn (Code Coverage):
```bash
uv run pytest --cov=xbox_manager
```

Chạy riêng bài kiểm thử hiệu năng (Benchmark 1.000 tài khoản vào SQLite WAL):
```bash
uv run pytest tests/perf/test_db_batch_insert_perf.py -v -s
```

---

## 5. Chạy ứng dụng

Khởi chạy ứng dụng trực tiếp từ mã nguồn:

```bash
uv run python -m xbox_manager
```
*(Hiện tại tầng Presentation PySide6 đang trong lộ trình phát triển của các giai đoạn tiếp theo theo [INFRA_IMPLEMENTATION_PLAN.md](docs/INFRA_IMPLEMENTATION_PLAN.md)).*
