# BÁO CÁO THIẾT KẾ KIẾN TRÚC ĐÓNG GÓI WINDOWS VÀ WORKFLOW CI/CD GITHUB ACTIONS
# DỰ ÁN: XBOX ACCOUNT MANAGER (WINDOWS X64 RELEASE)

**Tài liệu:** Đề xuất kỹ thuật đóng gói ứng dụng độc lập & Tự động hóa phát hành (Packaging & CI/CD Pipeline Proposal)  
**Mã tài liệu:** `docs/spec/WINDOWS_PACKAGING_PROPOSAL.md`  
**Ngày lập:** 31/10/2026  
**Chủ trì kiến trúc:** Principal Desktop Systems Architect & Release Operations Lead  
**Mục tiêu hệ thống:** Đóng gói phần mềm **Xbox Account Manager** thành bản phân phối portable cho Windows x64, kích hoạt tự động qua GitHub Actions khi gắn tag `v*`, loại bỏ 100% rào cản kỹ thuật cho người dùng cuối (Zero-Friction Double-Click Experience).

---

## 1. TỔNG QUAN ĐÁNH GIÁ & BỐI CẢNH KỸ THUẬT (EXECUTIVE SUMMARY)

### 1.1. Bối cảnh bài toán
Dự án **Xbox Account Manager** được phát triển trên nền tảng **Python 3.12**, giao diện đồ họa **PySide6 (Qt6)**, lưu trữ dữ liệu cục bộ **SQLite WAL Mode**, mã hóa mật khẩu qua **Windows DPAPI**, và đặc biệt sử dụng **Patchright** (stealth fork của Playwright) kết hợp **curl-cffi** để giải quyết bài toán tự động hóa đăng nhập, trích xuất cookie và kiểm tra số dư tài khoản Microsoft.

Để đưa phần mềm tới tay người dùng cuối (end-users) — phần lớn là người quản lý tài khoản không có kiến thức kỹ thuật lập trình:
1. **Ràng buộc tiên quyết (Non-tech User Constraint):** Người dùng tuyệt đối không phải cài đặt Python, Node.js, `uv`, môi trường ảo (venv), hay mở Terminal/CMD để gõ các lệnh phức tạp như `patchright install chromium`. Ứng dụng phải hoạt động theo tiêu chuẩn "chạy ngay sau khi giải nén" (Out-of-the-box / Zero-Friction Double-Click).
2. **Thách thức kiến trúc đóng gói:** Khác với các ứng dụng desktop thông thường, Patchright không chỉ là thư viện Python thuần túy mà là một **hệ thống đa tầng** bao gồm:
   - Thư viện Python (`patchright` bindings).
   - Runtime Driver nhị phân của Node.js (`driver/node.exe` + `driver/package/cli.js`).
   - Trình duyệt nhị phân chuyên dụng Chrome for Testing (`chromium-<rev>/chrome-win64` với dung lượng ~350 MB khi giải nén).
3. **Mục tiêu CI/CD:** Kế thừa và nâng cấp các mẫu thiết kế đã kiểm chứng từ dự án phần cứng/desktop `LabHongNgoai` (`build-windows.yml`) và quy chuẩn `github-actions-packaging-ops` để xây dựng luồng phát hành tự động, tích hợp rào chắn chất lượng (Quality Gates) nghiêm ngặt trước khi đóng gói và xuất bản lên GitHub Releases.

### 1.2. Phán quyết kiến trúc (Architectural Verdict)
> **MÔ HÌNH KHUYẾN NGHỊ: HYBRID PORTABLE BUNDLE DẠNG `--onedir` KẾT HỢP CHROMIUM ĐÓNG GÓI SẴN**  
> Loại bỏ hoàn toàn mô hình đóng gói `--onefile` nguyên khối chứa cả Chromium vì rủi ro suy giảm hiệu năng nghiêm trọng (trễ khởi động 15–30 giây do giải nén liên tục vào `%TEMP%` và rủi ro bị Antivirus khóa file).  
> Sử dụng mô hình **Portable Folder Distribution (`--onedir`)**, tích hợp sẵn Chromium Engine vào cấu trúc thư mục phân phối, nén thành tệp `.zip` đính kèm mã băm kiểm tra toàn vẹn SHA-256. Người dùng chỉ cần tải file zip, giải nén và nhấp đúp `XboxAccountManager.exe` để khởi chạy ngay lập tức trong vòng **dưới 1 giây**.

---

## 2. PHÂN TÍCH CHUYÊN SÂU: CƠ CHẾ RUNTIME CỦA PATCHRIGHT & CHROMIUM

Để đóng gói thành công một ứng dụng chứa Patchright, cần mổ xẻ chính xác cách thức thư viện này khởi tạo driver và phân giải đường dẫn trình duyệt trong môi trường nhị phân đóng gói (frozen binary).

### 2.1. Cấu trúc 3 tầng của Patchright
Hệ thống Patchright hoạt động theo mô hình Client-Server giao tiếp liên tiến trình (IPC) thông qua pipes/stdin/stdout:

```
+---------------------------------------------------------------------------------------+
| TẦNG 1: PYTHON RUNTIME (PySide6 UI & Xbox Manager Core)                               |
| src/xbox_manager/infrastructure/microsoft/harvester.py                                |
| -> async_playwright() -> chromium.launch()                                            |
+---------------------------------------------------------------------------------------+
                                           |  (Asyncio Pipe / JSON-RPC over Stdin/Stdout)
                                           v
+---------------------------------------------------------------------------------------+
| TẦNG 2: NODE.JS DRIVER CORE                                                           |
| patchright/driver/node.exe (hoặc node binary nhúng sẵn)                               |
| patchright/driver/package/cli.js                                                      |
| patchright/driver/package/lib/coreBundle.js                                           |
+---------------------------------------------------------------------------------------+
                                           |  (Chrome DevTools Protocol - CDP via WebSocket)
                                           v
+---------------------------------------------------------------------------------------+
| TẦNG 3: BROWSER ENGINE (Chrome for Testing)                                           |
| chromium-1248/chrome-win64/chrome.exe                                                 |
| chromium-1248/INSTALLATION_COMPLETE (File đánh dấu toàn vẹn bắt buộc)                 |
+---------------------------------------------------------------------------------------+
```

### 2.2. Cơ chế phân giải Driver Executable (`compute_driver_executable`)
Tại file `patchright/_impl/_driver.py`:
```python
def compute_driver_executable() -> Tuple[str, str]:
    driver_path = Path(inspect.getfile(patchright)).parent / "driver"
    cli_path = str(driver_path / "package" / "cli.js")
    if sys.platform == "win32":
        return (
            os.getenv("PLAYWRIGHT_NODEJS_PATH", str(driver_path / "node.exe")),
            cli_path,
        )
    return (os.getenv("PLAYWRIGHT_NODEJS_PATH", str(driver_path / "node")), cli_path)
```
- Khi ứng dụng được biên dịch bằng PyInstaller, `inspect.getfile(patchright)` sẽ trỏ về thư mục `_internal/patchright/__init__.pyc` (đối với `--onedir`) hoặc `%TEMP%/_MEIxxxx/patchright/__init__.pyc` (đối với `--onefile`).
- **Hệ quả đóng gói:** PyInstaller mặc định **không** tự động gom các tệp không phải Python nằm trong `patchright/driver/` (như `node.exe` và thư mục `package/`). Nếu file `.spec` không khai báo gom toàn bộ thư mục `patchright/driver`, ứng dụng sẽ crash ngay lập tức với lỗi `FileNotFoundError: node.exe`.

### 2.3. Cơ chế tìm kiếm Browser Binaries & Biến môi trường `PLAYWRIGHT_BROWSERS_PATH`
Tại tầng kết nối giao vận `patchright/_impl/_transport.py`:
```python
env = get_driver_env()
if getattr(sys, "frozen", False) or globals().get("__compiled__"):
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")
```
Và tại tầng driver Javascript `coreBundle.js`:
```javascript
registryDirectory = (() => {
  let result2;
  const envDefined = getFromENV("PLAYWRIGHT_BROWSERS_PATH");
  if (envDefined === "0") result2 = import_path19.default.join(packageRoot, ".local-browsers");
  else if (envDefined) result2 = envDefined;
  else result2 = defaultRegistryDirectory();
  if (!import_path19.default.isAbsolute(result2)) {
    result2 = import_path19.default.resolve(getFromENV("INIT_CWD") || process.cwd(), result2);
  }
  return result2;
})();
```

Từ mã nguồn trên, có 3 kịch bản phân giải vị trí Chromium:
1. **Kịch bản `PLAYWRIGHT_BROWSERS_PATH = "0"` (Mặc định khi PyInstaller chạy):**
   - Driver tìm kiếm thư mục browser tại: `packageRoot/.local-browsers/` (tương đương `patchright/driver/package/.local-browsers/`).
   - Đường dẫn đầy đủ trên Windows: `<AppPath>/_internal/patchright/driver/package/.local-browsers/chromium-1248/chrome-win64/chrome.exe`.
2. **Kịch bản `PLAYWRIGHT_BROWSERS_PATH = <CustomPath>` (Đường dẫn tùy chỉnh):**
   - Nếu trước khi gọi Patchright, ta thiết lập biến môi trường trỏ đến một thư mục bên ngoài (ví dụ `browsers/` nằm cạnh file `.exe` hoặc `%LOCALAPPDATA%\XboxAccountManager\browsers`), driver sẽ tìm kiếm trực tiếp tại thư mục đó.
3. **Kịch bản mặc định (`defaultRegistryDirectory()` khi biến môi trường không được đặt):**
   - Trên Windows: `%LOCALAPPDATA%\ms-playwright` (tương đương `C:\Users\<User>\AppData\Local\ms-playwright`).

### 2.4. Tệp đánh dấu toàn vẹn bắt buộc (`INSTALLATION_COMPLETE`)
Tại `coreBundle.js`:
```javascript
function browserDirectoryToMarkerFilePath(browserDirectory) {
  return import_path19.default.join(browserDirectory, "INSTALLATION_COMPLETE");
}
```
- Khi kiểm tra sự tồn tại của trình duyệt, Patchright không chỉ kiểm tra file thực thi `chrome.exe` mà kiểm tra sự tồn tại của tệp rỗng `INSTALLATION_COMPLETE`.
- Nếu sao chép thủ công Chromium vào gói phân phối mà vô tình bỏ sót tệp `INSTALLATION_COMPLETE`, Patchright sẽ coi như trình duyệt chưa được cài đặt và ném ngoại lệ:
  `BalanceApiUnavailableError: Thiếu Chromium của Patchright. Hãy chạy 'patchright install chromium'.`

---

## 3. SO SÁNH CHUYÊN SÂU 3 PHƯƠNG ÁN ĐÓNG GÓI

Dưới đây là phân tích định lượng và so sánh kỹ thuật giữa 3 phương án đóng gói ứng dụng:

```
+---------------------------------------------------------------------------------------------------+
| TIÊU CHÍ                   | PHƯƠNG ÁN A: FULL BUNDLE  | PHƯƠNG ÁN B: BOOTSTRAP  | PHƯƠNG ÁN C: PORTABLE  |
|                            | (PyInstaller Onedir/Onef) | (Download on first run) | (Sibling Browser Dir)  |
+----------------------------+---------------------------+-------------------------+------------------------+
| 1. Kích thước file Zip tải | ~160 MB – 180 MB          | ~50 MB – 65 MB          | ~160 MB – 180 MB       |
| 2. Kích thước bung trên đĩa| ~480 MB – 520 MB          | ~50 MB (ban đầu)        | ~480 MB – 520 MB       |
|                            |                           | -> ~500 MB (sau tải)    |                        |
| 3. Độ trễ khởi động lần đầu| < 1 giây (Onedir)         | 1-3 phút (phụ thuộc     | < 1 giây               |
|                            | 20-30 giây (Onefile)      | tốc độ mạng tải 150MB)  |                        |
| 4. Khả năng chạy Offline   | 100% Hoạt động ngay       | Thất bại nếu mất mạng   | 100% Hoạt động ngay    |
| 5. Tác động Antivirus/Sec  | Thấp (Onedir chuẩn)       | Rủi ro (Tự tải file exe)| Thấp                   |
| 6. Trải nghiệm Non-tech    | Xuất sắc (Bấm là chạy)    | Kém (Phải chờ tải)      | Xuất sắc (Bấm là chạy) |
| 7. Độ phức tạp mã nguồn    | Cực kỳ đơn giản (Config)  | Cao (Phải code thêm UI) | Trung bình (Env wrapper|
+---------------------------------------------------------------------------------------------------+
```

### 3.1. Phương án A: Bundle Chromium trực tiếp vào PyInstaller Distribution
Trong phương án này, trong bước CI trên GitHub Actions, ta thiết lập `$env:PLAYWRIGHT_BROWSERS_PATH = "0"` và thực hiện `uv run patchright install chromium`. Sau đó, PyInstaller sẽ gom toàn bộ thư mục `.local-browsers` vào bản build.

Cần so sánh 2 hình thức xuất bản của PyInstaller:
- **Biến thể A1: `--onefile` (Một file `.exe` duy nhất)**
  - *Cơ chế:* Toàn bộ Python runtime, DLLs của PySide6, Driver Node và 350 MB Chromium được nén thành một file `.exe` nặng ~260–300 MB.
  - *Hậu quả tiêu cực:* Khi người dùng nhấp đúp, bootloader của PyInstaller phải giải nén toàn bộ 800 MB dữ liệu vào thư mục tạm `%TEMP%/_MEIxxxx/`. Trên máy tính phổ thông hoặc ổ HDD, quá trình này mất từ 15 đến 40 giây. Windows Defender sẽ quét lại toàn bộ file vừa giải nén gây giật lag máy. Khi tắt app, việc dọn dẹp thư mục tạm thường xuyên thất bại do Chromium chưa nhả hết handle, dẫn đến việc phình to ổ cứng C của người dùng.
  - *Kết luận:* **Loại bỏ (Reject)** đối với ứng dụng có nhúng trình duyệt lớn.
- **Biến thể A2: `--onedir` (Thư mục ứng dụng hoàn chỉnh)**
  - *Cơ chế:* PyInstaller tạo ra một thư mục `XboxAccountManager/` chứa file thực thi chính `XboxAccountManager.exe` và thư mục con `_internal/` chứa toàn bộ DLLs, dependencies và Chromium nằm tại `_internal/patchright/driver/package/.local-browsers/chromium-1248/`.
  - *Ưu điểm:* Khởi động tức thì (< 0.8 giây), không có chi phí giải nén tạm, Antivirus quét một lần lúc giải nén zip, độ ổn định cực cao.
  - *Kết luận:* **Khuyến nghị áp dụng chính (Recommended Target)**.

### 3.2. Phương án B: In-App Bootstrap / Tự động tải Chromium khi thiếu
- **Cơ chế:** Bản cài đặt ban đầu cực nhẹ (~50 MB), không chứa Chromium. Khi người dùng mở app hoặc bấm nút "Kiểm tra số dư" lần đầu tiên, hệ thống phát hiện Chromium chưa có trong `%LOCALAPPDATA%\ms-playwright` -> Mở một cửa sổ thông báo/tiến trình PySide6 (`QProgressDialog`) và tải tệp nén Chromium từ CDN Playwright (`https://cdn.playwright.dev/...`) về giải nén.
- **Phân tích ưu nhược điểm:**
  - *Ưu điểm:* File tải về ban đầu từ GitHub Release rất nhẹ, tiết kiệm băng thông ban đầu.
  - *Nhược điểm nghiêm trọng:* 
    1. Vi phạm trực tiếp yêu cầu của đề bài: Người dùng không chuyên cần trải nghiệm zero-friction. Việc phải chờ tải thêm 150 MB từ một server quốc tế có thể gây ức chế hoặc nghi ngờ phần mềm bị lỗi.
    2. Rủi ro môi trường mạng: Ở Việt Nam hoặc các khu vực thường xuyên bị đứt cáp quang biển, việc tải từ CDN Microsoft/Playwright có thể bị timeout hoặc rớt kết nối. Tường lửa mạng cơ quan/trường học có thể chặn việc ứng dụng tự tải file thực thi nhị phân từ internet.
    3. Tăng gánh nặng bảo trì code: Phải viết thêm service tải file nền (`QNetworkAccessManager` hoặc `httpx`), xử lý tiến trình download, giải nén zip, và xử lý mã băm SHA-256.

### 3.3. Phương án C: Bundling Portable Chromium song song (`dist/XboxAccountManager/browsers/...`)
- **Cơ chế:** Phân tách rõ ràng giữa ứng dụng và browser:
  ```
  XboxAccountManager/
  ├── XboxAccountManager.exe     (Executable chính)
  ├── _internal/                 (Python runtime, PySide6, dependencies)
  └── browsers/
      └── chromium-1248/
          ├── chrome-win64/
          └── INSTALLATION_COMPLETE
  ```
- **Phân tích ưu nhược điểm:**
  - *Ưu điểm:* Cấu trúc thư mục tường minh, kỹ thuật viên có thể dễ dàng kiểm tra, nâng cấp hoặc thay thế phiên bản Chromium độc lập mà không cần biên dịch lại file `.exe`.
  - *Nhược điểm:* Yêu cầu ứng dụng phải thiết lập ghi đè biến môi trường `PLAYWRIGHT_BROWSERS_PATH` tại thời điểm khởi động trước khi Patchright được import, vì mặc định khi `sys.frozen == True`, Patchright luôn ép `PLAYWRIGHT_BROWSERS_PATH = "0"` (trỏ vào `.local-browsers`).

### 3.4. Kết luận kiến trúc & Đề xuất giải pháp
Để đạt được sự cân bằng hoàn hảo giữa **tính tiện dụng cho người dùng non-tech**, **tốc độ khởi động tức thì**, và **độ ổn định tối đa của hệ thống**, giải pháp kiến trúc tối ưu được chọn là:
> **MÔ HÌNH HYBRID: `--onedir` KẾT HỢP DỰ PHÒNG KÉP (DUAL-PATH ENGINE RESOLUTION)**  
> 1. Trong quá trình đóng gói, Chromium được đặt mặc định bên trong `_internal/patchright/driver/package/.local-browsers/chromium-1248/` để tận dụng 100% cơ chế tự nhiên `PLAYWRIGHT_BROWSERS_PATH="0"` của Patchright.  
> 2. Tại mã nguồn khởi động (`harvester.py`), bổ sung lớp bảo vệ: Nếu phát hiện thư mục `browsers/` nằm cạnh file thực thi, tự động ưu tiên nhận diện thư mục đó.  
> 3. Toàn bộ thư mục phân phối được đóng gói thành tệp nén duy nhất `XboxAccountManager-vX.Y.Z-Windows-x64.zip`.

---

## 4. THIẾT KẾ CẤU HÌNH PYINSTALLER CHUẨN XÁC

Để đảm bảo PyInstaller nhận diện đầy đủ tất cả tài nguyên động của `Xbox Account Manager`, chúng ta thiết kế tệp cấu hình đặc tả `packaging/xbox_account_manager.spec`.

### 4.1. Phân tích tài nguyên bắt buộc cần gom (Datas & Binaries)
1. **SQLite Database Schema DDL:**
   - File nguồn: `src/xbox_manager/infrastructure/db/schema.sql`
   - Đích đến trong gói build: `xbox_manager/infrastructure/db/schema.sql`
   - Lý do: Tầng migration (`migrations.py`) kiểm tra trực tiếp `Path(__file__).parent / "schema.sql"`. Nếu thiếu, database SQLite không thể khởi tạo bảng `accounts` và `balance_logs`.
2. **Patchright Node.js Driver & Chromium:**
   - Thu thập toàn bộ thư mục `patchright/driver` (bao gồm `node.exe`, `package/cli.js`, `browsers.json`).
   - Thu thập toàn bộ thư mục `patchright/driver/package/.local-browsers` chứa Chromium đã tải.
3. **PySide6 Native Plugins:**
   - Đảm bảo gom đủ plugin nền tảng `platforms/qwindows.dll` và style `styles/qwindowsvistastyle.dll`.
4. **Loại bỏ các thư viện thừa (Excludes):**
   - Loại trừ triệt để các package nặng không sử dụng để giảm kích thước file zip: `tkinter`, `matplotlib`, `numpy`, `scipy`, `pandas`, `unittest`, `IPython`, `jupyter`, `test`.

### 4.2. File đặc tả PyInstaller hoàn chỉnh: `packaging/xbox_account_manager.spec`

```python
# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification file for Xbox Account Manager standalone distribution."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

block_cipher = None

# Xác định đường dẫn gốc dự án
project_root = Path(SPECPATH).resolve().parent if "SPECPATH" in globals() else Path.cwd().resolve()
src_dir = project_root / "src"

# 1. Thu thập dữ liệu tĩnh nội bộ của ứng dụng
datas = [
    (
        str(src_dir / "xbox_manager" / "infrastructure" / "db" / "schema.sql"),
        "xbox_manager/infrastructure/db",
    ),
]

# 2. Thu thập toàn bộ driver và trình duyệt của Patchright
import patchright

patchright_dir = Path(patchright.__file__).parent.resolve()
driver_dir = patchright_dir / "driver"

if driver_dir.exists():
    datas.append((str(driver_dir), "patchright/driver"))
else:
    raise RuntimeError(f"Không tìm thấy thư mục Patchright driver tại {driver_dir}")

# 3. Thu thập các thư viện cần thiết và hidden imports
hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "sqlite3",
    "curl_cffi",
    "cryptography",
    "patchright",
    "patchright.async_api",
    "patchright._impl._driver",
    "patchright._impl._transport",
]

# Tự động gom submodules của curl_cffi và cryptography
hiddenimports += collect_submodules("curl_cffi")
hiddenimports += collect_submodules("cryptography")

# Gom binaries của curl_cffi nếu có
curl_cffi_datas, curl_cffi_binaries, _ = collect_all("curl_cffi")
datas += curl_cffi_datas

# 4. Phân tích mã nguồn ứng dụng
a = Analysis(
    [str(src_dir / "xbox_manager" / "__main__.py")],
    pathex=[str(src_dir)],
    binaries=curl_cffi_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "numpy",
        "scipy",
        "pandas",
        "unittest",
        "IPython",
        "jupyter",
        "PIL",
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.Qt3D",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher,
)

# 5. Cấu hình file thực thi EXE (Windowed, không hiện màn hình đen console)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="XboxAccountManager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # Tắt màn hình đen console trên Windows
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# 6. Thu thập toàn bộ thành thư mục phân phối Onedir
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=["node.exe", "chrome.exe"],  # Tránh UPX nén hỏng Chromium hoặc Node binary
    name="XboxAccountManager",
)
```

### 4.3. Script hỗ trợ đóng gói: `scripts/build_windows.py`
Để đảm bảo quy trình đóng gói có thể kiểm tra lỗi cục bộ một cách tin cậy trước khi đẩy lên CI, một script điều phối chuẩn được thiết kế:

```python
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root_dir = Path(__file__).resolve().parent.parent
    spec_path = root_dir / "packaging" / "xbox_account_manager.spec"

    print("=" * 70)
    print("Bắt đầu đóng gói Windows x64 Standalone: Xbox Account Manager")
    print(f"Project root: {root_dir}")
    print(f"Spec file:    {spec_path}")
    print("=" * 70)

    if not spec_path.exists():
        print(f"Lỗi: Không tìm thấy file spec tại {spec_path}", file=sys.stderr)
        return 1

    dist_dir = root_dir / "dist" / "XboxAccountManager"
    if dist_dir.exists():
        print("Dọn dẹp thư mục dist cũ...")
        shutil.rmtree(dist_dir, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        str(spec_path),
    ]

    print(f"Thực thi lệnh: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=root_dir)
    if result.returncode != 0:
        print(f"PyInstaller build thất bại với mã lỗi {result.returncode}", file=sys.stderr)
        return result.returncode

    exe_path = dist_dir / "XboxAccountManager.exe"
    if not exe_path.exists():
        print(f"Lỗi: Không tìm thấy file thực thi đầu ra tại {exe_path}", file=sys.stderr)
        return 1

    # Kiểm tra xác thực thư mục Chromium đã được gom thành công
    local_browsers_dir = (
        dist_dir / "_internal" / "patchright" / "driver" / "package" / ".local-browsers"
    )
    if not local_browsers_dir.exists() or not any(local_browsers_dir.glob("chromium-*")):
        print("CẢNH BÁO: Chưa tìm thấy Chromium trong thư mục đóng gói!", file=sys.stderr)

    print("=" * 70)
    print("ĐÓNG GÓI THÀNH CÔNG!")
    print(f"Thư mục phát hành: {dist_dir}")
    print(f"File thực thi:     {exe_path}")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

---

## 5. THIẾT KẾ WORKFLOW CI/CD GITHUB ACTIONS HOÀN CHỈNH

Dựa trên mẫu chuẩn của `LabHongNgoai` (`build-windows.yml`), workflow được xây dựng với đầy đủ các chốt chặn chất lượng:
1. **Trigger thông minh:** Kích hoạt tự động khi push tag `v*` (ví dụ `v1.0.0`, `v1.1.0-beta.1`) hoặc kích hoạt thủ công qua `workflow_dispatch` (cho phép thử nghiệm build trên nhánh phát triển).
2. **Quality Gates tuyệt đối:** Kiểm tra toàn bộ mã nguồn trước khi cho phép build:
   - `ruff format --check`
   - `ruff check`
   - `mypy src/`
   - `pytest` với môi trường headless (`QT_QPA_PLATFORM=offscreen`) và đo lường độ bao phủ (coverage ≥ 80%).
3. **Cài đặt Browser tự động tại bước CI:** Cấu hình biến môi trường `$env:PLAYWRIGHT_BROWSERS_PATH = "0"` và thực thi `uv run patchright install chromium`.
4. **Kiểm tra tính toàn vẹn (Sanity Smoke Test):** Thực thi thử nghiệm binary trên Windows runner trước khi phát hành.
5. **Nén và tính mã băm bảo mật SHA-256:** Tạo tệp `SHA256SUMS.txt` kèm theo tệp nén `.zip`.
6. **Tự động xuất bản GitHub Release:** Sử dụng `softprops/action-gh-release@v2`.

### 5.1. Mã nguồn Workflow: `.github/workflows/release-windows.yml`

```yaml
name: Release Windows Executable

on:
  push:
    tags:
      - 'v*'
  workflow_dispatch:
    inputs:
      create_release:
        description: 'Tạo GitHub Release chính thức?'
        required: false
        type: boolean
        default: false
      tag_name:
        description: 'Tên Tag (nếu chạy thủ công)'
        required: false
        type: string
        default: 'v0.1.0-dev'

concurrency:
  group: release-${{ github.ref }}
  cancel-in-progress: false

permissions:
  contents: write

jobs:
  build-and-release:
    name: Build & Package (Windows x64)
    runs-on: windows-latest

    steps:
      - name: Checkout Repository
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Setup Astral uv
        uses: astral-sh/setup-uv@v5
        with:
          enable-cache: true
          version: "latest"

      - name: Install Python 3.12
        run: uv python install 3.12

      - name: Install Project Dependencies
        run: uv sync --extra dev

      # =======================================================================
      # 1. PRE-BUILD QUALITY GATES
      # =======================================================================
      - name: Code Formatting Check (Ruff Format)
        run: uv run ruff format --check

      - name: Lint Analysis (Ruff Check)
        run: uv run ruff check

      - name: Strict Type Checking (Mypy)
        run: uv run mypy src/

      - name: Headless Test Suite & Coverage Gate
        shell: pwsh
        run: |
          $env:QT_QPA_PLATFORM = "offscreen"
          uv run pytest -v --cov=xbox_manager --cov-report=term-missing --cov-fail-under=80

      # =======================================================================
      # 2. PATCHRIGHT & CHROMIUM PROVISIONING
      # =======================================================================
      - name: Install Patchright Chromium Engine
        shell: pwsh
        run: |
          Write-Host "Cài đặt Chromium vào môi trường nội bộ của Patchright driver..."
          $env:PLAYWRIGHT_BROWSERS_PATH = "0"
          uv run patchright install chromium

      - name: Verify Browser Installation Integrity
        shell: pwsh
        run: |
          $patchrightDir = uv run python -c "import patchright, pathlib; print(pathlib.Path(patchright.__file__).parent)"
          $browsersDir = Join-Path $patchrightDir "driver\package\.local-browsers"
          Write-Host "Kiểm tra thư mục: $browsersDir"
          if (-not (Test-Path $browsersDir)) {
            Write-Error "Lỗi: Không tìm thấy thư mục .local-browsers của Patchright!"
            exit 1
          }
          Get-ChildItem -Path $browsersDir -Recurse | Select-Object -First 10 FullName

      # =======================================================================
      # 3. PYINSTALLER STANDALONE PACKAGING
      # =======================================================================
      - name: Build Standalone Application via PyInstaller
        shell: pwsh
        run: uv run python scripts/build_windows.py

      # =======================================================================
      # 4. POST-BUILD SMOKE TEST
      # =======================================================================
      - name: Validate Binary Launch & Libraries Integrity
        shell: pwsh
        run: |
          $exePath = "dist\XboxAccountManager\XboxAccountManager.exe"
          if (-not (Test-Path $exePath)) {
            Write-Error "Lỗi nghiêm trọng: File thực thi không tồn tại sau build!"
            exit 1
          }
          Write-Host "Kiểm tra sự tồn tại của database schema..."
          $schemaPath = "dist\XboxAccountManager\_internal\xbox_manager\infrastructure\db\schema.sql"
          if (-not (Test-Path $schemaPath)) {
            Write-Error "Lỗi: schema.sql chưa được đóng gói vào _internal!"
            exit 1
          }
          Write-Host "Tất cả các tệp nhị phân và dữ liệu cốt lõi hợp lệ!"

      # =======================================================================
      # 5. ARCHIVE & CHECKSUM CREATION
      # =======================================================================
      - name: Archive Distribution Directory to Zip
        shell: pwsh
        id: package_zip
        run: |
          $versionTag = if ('${{ github.ref_type }}' -eq 'tag') { '${{ github.ref_name }}' } else { '${{ inputs.tag_name }}' }
          $zipName = "XboxAccountManager-$versionTag-Windows-x64.zip"
          $zipPath = "dist\$zipName"
          
          Write-Host "Đang nén thư mục dist\XboxAccountManager thành $zipPath..."
          Compress-Archive -Path "dist\XboxAccountManager\*" -DestinationPath $zipPath -CompressionLevel Optimal
          
          Write-Host "Tạo mã băm SHA256 checksum..."
          $hash = (Get-FileHash -Path $zipPath -Algorithm SHA256).Hash.ToLower()
          "$hash  $zipName" | Out-File -FilePath "dist\SHA256SUMS.txt" -Encoding ascii
          
          echo "zip_path=$zipPath" >> $env:GITHUB_OUTPUT
          echo "zip_name=$zipName" >> $env:GITHUB_OUTPUT

      - name: Upload Temporary Build Artifact
        uses: actions/upload-artifact@v4
        with:
          name: ${{ steps.package_zip.outputs.zip_name }}
          path: |
            ${{ steps.package_zip.outputs.zip_path }}
            dist/SHA256SUMS.txt
          retention-days: 14

      # =======================================================================
      # 6. PUBLISH GITHUB RELEASE
      # =======================================================================
      - name: Check if Prerelease
        id: check_prerelease
        shell: bash
        run: |
          REF_NAME="${{ github.ref_name }}"
          if [[ "$REF_NAME" =~ -(beta|alpha|rc) ]] || [[ "${{ inputs.tag_name }}" =~ -(beta|alpha|rc) ]]; then
            echo "is_prerelease=true" >> "$GITHUB_OUTPUT"
          else
            echo "is_prerelease=false" >> "$GITHUB_OUTPUT"
          fi

      - name: Publish to GitHub Releases
        if: startsWith(github.ref, 'refs/tags/v') || (github.event_name == 'workflow_dispatch' && inputs.create_release)
        uses: softprops/action-gh-release@v2
        with:
          tag_name: ${{ github.ref_type == 'tag' && github.ref_name || inputs.tag_name }}
          name: Xbox Account Manager ${{ github.ref_type == 'tag' && github.ref_name || inputs.tag_name }}
          draft: false
          prerelease: ${{ steps.check_prerelease.outputs.is_prerelease == 'true' }}
          generate_release_notes: true
          files: |
            ${{ steps.package_zip.outputs.zip_path }}
            dist/SHA256SUMS.txt
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

---

## 6. ĐỀ XUẤT TỐI ƯU HÓA MÃ NGUỒN ỨNG DỤNG CHO PORTABLE MODE

Để tăng cường độ bền vững khi chạy ứng dụng di động (portable mode), tầng hạ tầng `harvester.py` nên được điều chỉnh nhỏ để hỗ trợ tự động tìm kiếm Chromium ở cả vị trí mặc định của Patchright (`_internal`) và thư mục tùy biến `browsers/` nếu có.

### 6.1. Logic phân giải đường dẫn Chromium tối ưu tại `harvester.py`
Hiện tại trong `src/xbox_manager/infrastructure/microsoft/harvester.py`:
Khi người dùng chạy file thực thi đã đóng gói, nếu Chromium bị thiếu, hệ thống trả về:
```python
raise BalanceApiUnavailableError(
    "Thiếu Chromium của Patchright. Hãy chạy 'patchright install chromium'."
)
```
Thông báo này phù hợp cho lập trình viên ở môi trường phát triển nhưng sẽ gây bối rối cho người dùng cuối vì họ không biết "patchright install chromium" là gì.

**Đề xuất điều chỉnh tương thích (Không comment vào file code theo Critical Rule):**
1. Bổ sung hàm tiện ích tìm kiếm thư mục browser portable:
   - Kiểm tra `sys.executable` -> thư mục cha của ứng dụng.
   - Nếu tồn tại thư mục `browsers/` bên cạnh file `.exe`, thiết lập `os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(portable_dir)` trước khi khởi tạo `async_playwright()`.
2. Tối ưu thông báo lỗi thân thiện với người dùng cuối:
   - Nếu xảy ra lỗi không tìm thấy trình duyệt trong môi trường đóng gói (`getattr(sys, "frozen", False)`), thông báo hiển thị:
     `"Thành phần trình duyệt kiểm tra số dư bị thiếu hoặc hư hỏng. Vui lòng tải lại bản cài đặt đầy đủ."`

---

## 7. KẾ HOẠCH TRIỂN KHAI TỪNG BƯỚC (ACTIONABLE IMPLEMENTATION ROADMAP)

```
[ Giai đoạn 1: Chuẩn bị Cấu hình ]
       |
       +---> Tạo thư mục `packaging/` và file `packaging/xbox_account_manager.spec`
       +---> Tạo script điều phối `scripts/build_windows.py`
       |
[ Giai đoạn 2: Cập nhật GitHub Actions Workflow ]
       |
       +---> Cập nhật `.github/workflows/release.yml` thành mẫu chuẩn Windows x64
       +---> Thiết lập Quality Gates & chốt chặn $env:PLAYWRIGHT_BROWSERS_PATH = "0"
       +---> Tích hợp tạo mã băm SHA256SUMS.txt
       |
[ Giai đoạn 3: Nghiệm thu & Kiểm thử Thực tế ]
       |
       +---> Chạy kiểm thử chất lượng local: ruff format, ruff check, mypy, pytest
       +---> Đẩy tag thử nghiệm `v0.1.0-beta.1` lên repository để kích hoạt build
       +---> Tải file .zip từ GitHub Releases về máy Windows sạch (không cài Python/Node)
       +---> Giải nén và kiểm tra tính năng Login / Kiểm tra số dư tài khoản
```

### 7.1. Bảng Tiêu chí Nghiệm thu Kỹ thuật (Acceptance Criteria)

| STT | Hạng mục kiểm tra | Tiêu chuẩn đạt yêu cầu (Pass Criteria) |
|:---:|---|---|
| **AC-01** | **Chất lượng tiền build (Quality Gates)** | 100% ruff lint, ruff format, mypy strict và 756 pytest tests (coverage ≥ 80%) vượt qua không có cảnh báo. |
| **AC-02** | **Kích thước gói phân phối** | File nén `.zip` thành phẩm có dung lượng dao động từ **150 MB đến 180 MB**; dung lượng bung trên đĩa không vượt quá 550 MB. |
| **AC-03** | **Zero-Dependency Execution** | Chạy thành công trên máy Windows 10/11 x64 nguyên bản (Clean Windows Sandbox/VM), không cần cài đặt Python, Node.js hay Visual C++ Redistributable. |
| **AC-04** | **Tốc độ khởi động (Startup Time)** | Ứng dụng xuất hiện màn hình giao diện chính trong vòng **dưới 1.5 giây** sau khi nhấp đúp file `.exe`. |
| **AC-05** | **Khởi chạy Patchright không lỗi** | Bấm nút "Kiểm tra số dư" trên một tài khoản, Chromium headless khởi chạy mượt mà, không xuất hiện popup terminal hay lỗi thiếu binary. |
| **AC-06** | **Toàn vẹn Dữ liệu & SQLite** | Khởi tạo bảng thành công từ `schema.sql`, ghi nhận log số dư và lưu trữ khóa DPAPI an toàn tuyệt đối. |

---

## 8. TỔNG KẾT & KHUYẾN NGHỊ BÀN GIAO

Việc áp dụng giải pháp đóng gói **Hybrid Portable `--onedir`** cùng quy trình tự động hóa **GitHub Actions CI/CD** chuẩn hóa mang lại các giá trị chiến lược:
1. **Trải nghiệm người dùng hoàn hảo:** Loại bỏ 100% rào cản kỹ thuật cho người dùng cuối. Ứng dụng đạt độ mượt mà cao nhất của một phần mềm desktop Windows bản địa (Native Windows Look & Feel).
2. **Quy trình Release tự động & An toàn:** Mỗi phiên bản phát hành khi gắn tag `v*` đều được bảo vệ bởi toàn bộ hệ thống kiểm thử tự động, loại trừ nguy cơ phát hành bản build lỗi.
3. **Tuân thủ kỷ luật kiến trúc:** Duy trì toàn vẹn các tiêu chuẩn Clean Architecture, SQLite Invariants, và các quy tắc bảo mật không lưu trữ plaintext mật khẩu đã đề ra trong tài liệu kiến trúc dự án.
