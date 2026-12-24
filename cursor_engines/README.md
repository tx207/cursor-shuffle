# cursor_engines — hướng dẫn import các engine

Thư mục này chứa **implementation thật** của các engine dùng lại được,
đã chuyển hẳn ra khỏi package `cursor_shuffle` (app import ngược lại từ
đây), mỗi engine là **một file riêng**:

| File | Engine | Import chính |
|---|---|---|
| `folder_tree.py` | Thư mục lồng nhau (tạo/đổi tên/ungroup, collapse, kéo-thả, reconcile) trên các item id bất kỳ | `from cursor_engines.folder_tree import FolderTree` |
| `pack_folders.py` | Quản lý thư mục pack trên store (`MappingStore`, `JsonFileStore`), dòng hiển thị, lọc | `from cursor_engines.pack_folders import PackFolders` |
| `windows_pack.py` | Import pack Windows: bảng role/alias, parse `install.inf`, map role, build theme (giữ nguyên `.cur`/`.ani` hoặc convert) | `from cursor_engines.windows_pack import build_windows_theme` |
| `wincursor/` | Decode `.cur`/`.ani` cấp thấp + encode Xcursor (`decode_cur`, `encode_xcursor`, `read_xcursor`, `ConvertOptions`) | `from cursor_engines.wincursor import convert_cursor_file` |
| `windows_to_xcursor.py` | Chuyển pack Windows `.cur`/`.ani` (folder, ZIP, `.inf`, file lẻ) → theme Xcursor | `from cursor_engines.windows_to_xcursor import convert_windows_pack_to_xcursor` |
| `xcursor_to_windows.py` | Chuyển theme Xcursor → pack Windows `.cur`/`.ani` (kèm `install.inf`) | `from cursor_engines.xcursor_to_windows import convert_xcursor_theme_to_windows` |
| `service.py` / `remote.py` | Dispatch JSON + client gọi instance đang chạy ở tray (mục 5) | `from cursor_engines.service import handle_engine_request` |
| `archive.py` | Giải nén ZIP an toàn cho pack importer (chặn traversal/symlink, giới hạn kích thước) | `from cursor_engines.archive import extract_archive_safely` |

`__init__.py` re-export sẵn các tên chính, nên import gọn theo kiểu sau cũng được:

```python
from cursor_engines import FolderTree, convert_windows_pack_to_xcursor, convert_xcursor_theme_to_windows
```

## Chuẩn bị

Yêu cầu Python ≥ 3.10. Các engine **không cần Qt** để chạy (riêng chiều
Windows → Xcursor có thể dùng Pillow, hoặc Qt dự phòng, chỉ khi gặp cursor
nén PNG). Hai cách để import được:

```bash
# Cách 1: chạy trong clone của repo này (thư mục làm việc = gốc repo)
cd /duong/dan/cursor-shuffle

# Cách 2: cài project vào môi trường Python của bạn (có sẵn cả cursor_engines)
pip install /duong/dan/cursor-shuffle
```

Nếu project của bạn nằm ngoài repo, thêm gốc repo vào `sys.path` trước khi
import — hoặc dùng Cách 2. Toàn bộ thư mục này **độc lập với app**: không
module nào import `cursor_shuffle` (hay Qt), kể cả `windows_pack` (bảng
`CANONICAL_ROLES`, thông điệp lỗi và bộ giải nén ZIP an toàn đều nằm trong
engine — xem `archive.py`). Một app khác import và chạy engine trực tiếp
được, không cần khởi động Cursor Shuffle. Ngược lại, chính app lại import
các engine này (kể cả lấy `CANONICAL_ROLES` từ `windows_pack`).

Thông điệp của engine mặc định là tiếng Anh. Host muốn bản dịch của mình thì
đăng ký translator `(key, **kwargs) -> str` qua
`cursor_engines.windows_pack.set_translator(...)` và
`cursor_engines.archive.set_translator(...)` — Cursor Shuffle tự làm việc
này mỗi khi đổi ngôn ngữ (`set_default_language`), nên trải nghiệm trong app
vẫn tiếng Việt/Anh như trước.

## 1. Folder engine — `folder_tree.py`

Engine tổ chức **item id bất kỳ** (id pack, tên cursor, id file…) thành cây
thư mục có thứ tự, collapse được. Qt-free, chỉ dùng stdlib.

```python
from cursor_engines.folder_tree import FolderTree, ROOT_ID

# Nạp cấu trúc đã lưu trong settings/JSON (hỏng cũng không crash, chỉ bị làm sạch)
tree = FolderTree.from_dict(settings.get("pack_folders"))

# Đồng bộ với dữ liệu thật: bỏ item đã mất, thêm item mới vào cuối, giữ nguyên vị trí cũ
tree.reconcile([theme["id"] for theme in themes])

folder_id = tree.create_folder("Favorites")          # -> "folder-…"
tree.move_into("pack-b", folder_id)                  # kéo-thả vào thư mục
tree.move_before("pack-a", "pack-c")                 # sắp xếp lại thứ tự
tree.set_collapsed(folder_id, True)
tree.rename_folder(folder_id, "Yêu thích")

# Duyệt theo thứ tự hiển thị (header thư mục + item, kể cả item bị ancestor đóng)
for row in tree.flatten(include_collapsed=True):
    print(row.kind, row.node_id, row.depth, row.under_collapsed)

# Lưu lại: dict JSON-ready, ném vào settings là xong
settings["pack_folders"] = tree.to_dict()
```

Các thao tác chính: `create_folder`, `rename_folder`, `delete_folder`
(ungroup — item con được đẩy lên thay vị trí thư mục, không xoá dữ liệu),
`set_collapsed`/`toggle_collapsed`, `move`/`move_into`/`move_before`,
`parent_of`, `descendant_item_ids`, `flatten(include_collapsed=...)`.
Dữ liệu vào luôn được sanitize: id item trùng bị loại, độ sâu tối đa 8,
`FolderTree.sanitize_data(data)` dùng ở tầng settings.

**Vendoring một file:** FolderTree không phụ thuộc gì khác, nên mang sang
project khác chỉ cần copy nguyên file `cursor_engines/folder_tree.py`
thành `folder_tree.py` của bạn và sửa import tương ứng — không cần cả
`cursor_engines`.

### Quản lý thư mục pack — `pack_folders.py`

`PackFolders` gom mọi thao tác thư mục của thư viện pack trên một **store**:
`MappingStore(dict)` (ví dụ `settings`) hoặc `JsonFileStore(path)` (file JSON,
ghi nguyên tử, giữ các khóa khác). Không cần Qt.

```python
from cursor_engines.pack_folders import JsonFileStore, PackFolders

folders = PackFolders(JsonFileStore("settings.json", "pack_folders"),
                      on_change=lambda: print("đổi rồi"))
known = ["pack-a", "pack-b", "pack-c"]                 # các pack đang có

fid = folders.create("Yêu thích", with_item="pack-a", known_ids=known)
folders.move("pack-b", "into", fid, known)              # mode: into | before | after
folders.toggle(fid, known)                              # đóng/mở, trả về trạng thái collapsed
rows = folders.rows(known)                              # thứ tự hiển thị, cả con của thư mục đóng
shown = folders.visible({"pack-b"}, known)              # id hiển thị khi tìm kiếm (mở mọi thư mục khớp)
```

Từ app khác, gọi các action tương ứng qua `cursor_engines.remote`
(`pack_folders_get`, `pack_folders_move`, `pack_folders_create`, …) hoặc
`ENGINE:<json>`. Xem `AGENTS.md` để biết ranh giới độc lập và danh sách action.

## 2. Windows → Xcursor — `windows_to_xcursor.py`

```python
from pathlib import Path
from cursor_engines.windows_to_xcursor import (
    ConvertOptions,
    convert_windows_pack_to_xcursor,
    convert_windows_file_to_xcursor,
)

def progress(percent: int, message: str) -> None:   # tuỳ chọn; raise để huỷ
    print(percent, message)

result = convert_windows_pack_to_xcursor(
    "pack.zip",                 # folder, ZIP, file .inf, hoặc file .cur/.ani lẻ
    "installed-themes",         # thư mục đích (install root)
    theme_name=None,            # tên hiển thị/tên thư mục; mặc định theo INF/tên pack
    options=ConvertOptions(inherit_theme="Adwaita", scale=1.0),
    progress=progress,
)
print(result.theme_path)     # installed-themes/<ThemeName>  (index.theme + cursors/)
print(result.roles_found)    # ['default', 'pointer', ...]   role tìm được
print(result.warnings)       # file hỏng, role thiếu đã dùng fallback, scheme bị bỏ qua…
print(result.converted_files, result.copied_files, result.other_schemes)
```

- File lẻ: `convert_windows_file_to_xcursor("Arrow.cur", "left_ptr")` —> một file Xcursor.
- ZIP: `convert_windows_zip_to_xcursor("pack.zip", root)` (gọi lại hàm trên).
- Pack nhiều scheme theo `.inf`: engine chọn scheme của `install.inf` được
  chỉ định (hoặc scheme đầu tiên); số scheme còn lại nằm ở `result.other_schemes`.
- `ConvertOptions` gồm: `shadow`, `scale`, `default_jiffy_rate`, `min_delay_ms`,
  `inherit_theme`, `xor_policy` — xem `cursor_engines/wincursor/models.py`.

## 3. Xcursor → Windows — `xcursor_to_windows.py`

Chiều ngược lại, dùng để xuất pack cho Windows:

```python
from cursor_engines.xcursor_to_windows import (
    convert_xcursor_theme_to_windows,
    convert_xcursor_file_to_windows,
)

result = convert_xcursor_theme_to_windows(
    "MyTheme",                  # thư mục theme Xcursor (index.theme + cursors/)
    "installed-themes",         # install root, giống chiều Windows -> Xcursor
    theme_name=None,
    progress=lambda p, m: print(p, m),
)
print(result.theme_path)        # installed-themes/<ThemeName>/
print(result.roles_found)       # role đọc được từ theme gốc
print(result.warnings)          # role thiếu -> đã điền bằng bản default
```

Cấu trúc kết quả — đúng layout theme Windows native của ứng dụng, nên
import/inspect lại bằng chính codebase này được ngay:

```
<ThemeName>/
├── index.theme        # Platform=Windows, CursorFormat=cur-ani
├── install.inf        # scheme theo đúng thứ tự slot Windows (Arrow, Help, …)
└── cursors/
    ├── Arrow.cur  Help.cur  AppStarting.ani  Wait.ani  Hand.cur  …
```

- Cursor tĩnh → `.cur` (mỗi kích thước một entry ICONDIR), cursor động → `.ani`
  (RIFF/ACON giữ nguyên thứ tự frame và delay). Role thiếu được điền từ
  `default` (hoặc role đầu tiên có) và ghi warning; `pin`/`person` giữ nguyên
  nếu theme gốc có.
- Theme kế thừa (`Inherits=`) được resolve như trong app: role thiếu được lấy
  từ theme cha.
- File lẻ: `convert_xcursor_file_to_windows("left_ptr", "Arrow.cur")`
  (bỏ qua `destination` thì tự thêm đuôi `.cur`/`.ani` đúng loại). Có sẵn cả
  encoder mức bytes nếu bạn tự quản lý file: `encode_windows_cursor(decoded)`,
  `encode_cur(decoded)`, `encode_ani(decoded)` — đầu vào là `DecodedCursor`
  của `cursor_engines.wincursor` (đọc bằng `read_xcursor`).
- Giới hạn định dạng Windows: ảnh > 256 px không đặt tên được trong CUR
  directory, nên converter **bỏ qua các size đó kèm warning** thay vì fail cả pack.

## 4. Round-trip hai chiều

```python
from cursor_engines import convert_windows_pack_to_xcursor, convert_xcursor_theme_to_windows

win = convert_windows_pack_to_xcursor("pack.zip", "out-xcursor")
back = convert_xcursor_theme_to_windows(win.theme_path, "out-windows")
assert back.roles_found  # theme Windows xuất ra lại import về Xcursor được
```

## 5. Gọi engine khi app đang chạy trong system tray (không mở cửa sổ)

Các engine có thể được app khác điều khiển trong lúc Cursor Shuffle đang
thường trú ở tray — kể cả khi cửa sổ đang ẩn. Cơ chế dùng đúng kênh IPC sẵn
có của ứng dụng (local socket theo user ở GUI process, named pipe trên
Windows), mở rộng thêm một loại lệnh `ENGINE:<json>`:

```
app khác ── cursor-shuffle --engine '<json>' ──┬─ GUI đang thường trú (ẩn ở tray)
        (CLI tiến trình ngắn)                   │   → QLocalSocket "ENGINE:<json>"
                                                │   → MainWindow: thư mục chạy ngay,
                                                │     conversion chạy nền (_BackgroundTask)
                                                └─ không có GUI (chỉ Rust tray agent,
                                                   hoặc không chạy gì) → chính CLI đó
                                                   chạy dispatch headless, không hiện cửa sổ
```

Từ Python, bọc sẵn client (không cần Qt trong app gọi):

```python
from cursor_engines.remote import ping, pack_folders_get, pack_folders_set
from cursor_engines.remote import convert_windows_pack_to_xcursor, convert_xcursor_theme_to_windows

print(ping())   # {'pong': True, 'version': '…', 'mode': 'window', 'window_visible': False}
                # mode == 'headless' nếu không có cửa sổ thường trú

folders = pack_folders_get()                 # đọc pack_folders của instance đang chạy
pack_folders_set(folders["tree"])            # ghi vào instance đang chạy (list cập nhật ngay)

result = convert_windows_pack_to_xcursor("pack.zip", "installed-themes")
result = convert_xcursor_theme_to_windows("MyTheme", "installed-themes")
```

Từ ngôn ngữ khác, gọi thẳng CLI (in đúng một dòng JSON ra stdout, sai thì
exit khác 0 và JSON lỗi ở stderr):

```bash
cursor-shuffle --engine-ping
cursor-shuffle --engine '{"action":"convert.xcursor_to_windows","params":{"source":"MyTheme","install_root":"installed-themes"}}'
```

Protocol: request `{"id": tuỳ chọn, "action": "...", "params": {...}}` →
reply `{"id": ..., "ok": true, "result": {...}}` hoặc
`{"id": ..., "ok": false, "error": {"code": "...", "message": "..."}}`.
Action gồm `ping`, `capabilities`, `folder.sanitize`, `folder.reconcile`,
`folder.flatten`, `pack_folders.get`, `pack_folders.set`,
`convert.windows_to_xcursor`, `convert.windows_zip_to_xcursor`,
`convert.windows_file_to_xcursor`, `convert.xcursor_to_windows`,
`convert.xcursor_file_to_windows` (tham số như các mục 2–3 ở trên). Phần
dispatch dùng chung nằm ở `cursor_engines/service.py`; cửa sổ thường trú
nối vào ở `MainWindow._handle_engine_ipc`.

**Trên Windows cũng vậy:** endpoint là named pipe
`\\.\pipe\cursor-shuffle-<user>` mà Qt tự quản lý phía sau `QLocalSocket`
(tên user được sanitize ở `cursor_shuffle/core/ipc.py` — `DOMAIN\user`
thành `DOMAIN_user` — và mọi phía dùng chung một tên). Gọi bằng
`cursor-shuffle-cli --engine …` (entry point console), còn client
`remote` tự chọn binary này, giải mã stdout UTF-8 và truyền
`CREATE_NO_WINDOW` để app GUI gọi không nháy cửa sổ console. JSON trả về
luôn là UTF-8 bytes bất kể code page của console Windows.

Lưu ý:

- Conversion chạy trên tiến trình thường trú nên trả lời có thể mất vài giây
  tới vài phút với pack lớn (timeout mặc định 10 phút phía client); trong lúc
  đó UI không bị khóa và các lệnh IPC khác vẫn được xử lý.
- `pack_folders.set` qua cửa sổ thường trú có hiệu lực tức thì trong library;
  ở chế độ headless nó ghi vào settings file và GUI sẽ reconcile khi mở lần tới.
- Kênh là local socket theo từng user (`cursor-shuffle-<user>`), tức chỉ app
  cùng user gọi được — không có bề mặt mạng. Khi chỉ còn Rust tray agent
  thường trú (GUI đã thoát), agent không proxy lệnh này; CLI `--engine` tự
  chạy headless thay thế, cho kết quả y hệt.

## 6. Ghi chú

- Tên role nội bộ thống nhất 15 role chuẩn (`default`, `pointer`, `text`,
  `wait`, `progress`, `help`, `crosshair`, `not-allowed`, `pencil`, `fleur`,
  `size_ver`, `size_hor`, `size_fdiag`, `size_bdiag`, `up-arrow`) cộng hai
  role phụ `pin`/`person`. Bảng ánh xạ tên file ↔ role ↔ slot Windows nằm ở
  `cursor_engines/windows_pack.py` (`XCURSOR_ROLE_NAMES`, `SYMLINK_ALIASES`)
  và `WINDOWS_ROLE_SLOTS` trong `xcursor_to_windows.py`.
- Cả hai converter đều cài **nguyên tử** (staging + đổi tên) và tự đánh số
  nếu tên thư mục đã tồn tại — không ghi đè dữ liệu cũ.
- Test mẫu cho cả ba engine: `tests/unit/test_cursor_engines.py`.
