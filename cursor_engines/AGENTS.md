# AGENTS.md — cursor_engines

Hướng dẫn cho người và agent làm việc trong `cursor_engines/`. Đọc cùng
`README.md` (cách dùng) và `../AGENTS.md` (kiến trúc toàn repo).

## 1. Nguyên tắc: engine độc lập với app

`cursor_engines` là thư viện **đứng riêng**. Mọi thứ trong thư mục này có thể
được một ứng dụng khác import và chạy, mà không cần cài hay khởi động Cursor
Shuffle.

- Không module nào trong `cursor_engines/` được import `cursor_shuffle` hoặc
  PySide6/Qt. Đây là ràng buộc cứng. `tests/unit/test_engine_independence.py`
  chặn hai package đó rồi chạy từng engine, nên vi phạm sẽ làm test đỏ.
- Chiều phụ thuộc chỉ một hướng: `cursor_shuffle` **import từ** `cursor_engines`,
  không ngược lại. Phần nào của app cần logic thư mục, conversion, import pack
  hay IPC engine thì gọi vào đây.
- Chuỗi hiển thị của engine là tiếng Anh. Host đăng ký translator qua
  `set_translator` (`windows_pack`, `archive`); app làm việc này khi đổi ngôn ngữ.
- Dữ liệu engine nhận vào và trả ra là kiểu thuần (`dict`, `list`, `str`, `Path`).
  Không giữ tham chiếu tới widget, cấu hình UI hay trạng thái cửa sổ.

## 2. Các tính năng trong engine

| Module | Việc làm | Ghi chú độc lập |
|---|---|---|
| `folder_tree.py` | Cây thư mục lồng nhau trên item id bất kỳ: tạo, đổi tên, ungroup, collapse, chuyển item vào thư mục hoặc trước/sau một nút, reconcile với danh sách item thật, làm sạch dữ liệu hỏng. | Chỉ stdlib. Giới hạn `MAX_DEPTH = 8`, `MAX_NODES = 10 000`, format `version: 1`. |
| `pack_folders.py` | Quản lý thư mục pack trên một **store** (`PackFolders`): đọc cây, dòng hiển thị, tập id hiển thị khi lọc, move/create/rename/toggle/ungroup/replace. Có sẵn hai store: `MappingStore` (một dict, ví dụ `settings`, ghi ngược qua `on_write`) và `JsonFileStore` (file JSON, ghi nguyên tử, giữ nguyên các khóa khác). | Không biết về UI. Store là `Protocol` (`load`/`save`), host có thể cắm store của riêng mình. |
| `service.py` | Dispatch JSON cho mọi action (xem mục 3). | `EngineContext.folder_store` quyết định action thư mục có ghi được không. |
| `remote.py` | Client Python gọi instance đang chạy qua IPC, kèm hàm bọc cho từng action. | Chỉ dùng thư viện chuẩn, không cần Qt ở phía gọi. |
| `windows_pack.py`, `wincursor/` | Import pack Windows `.cur`/`.ani`, bảng role, parse `install.inf`, decode/encode cursor. | |
| `windows_to_xcursor.py`, `xcursor_to_windows.py` | Hai chiều chuyển đổi pack. | |
| `archive.py` | Giải nén ZIP an toàn (chặn traversal và symlink, giới hạn kích thước). | |

Quy tắc cho thư mục pack: **toàn bộ** logic cây, lọc theo cây và ghi dữ liệu
nằm ở `folder_tree.py` và `pack_folders.py`. UI chỉ vẽ kết quả và gọi
`PackFolders`. Mixed pack và pack sinh tự động không nằm trong cây.

## 3. IPC cho app ngoài

Mọi action đi qua `handle_engine_request(request, context)` trong `service.py`,
và cũng qua kênh `ENGINE:<json>` của app đang chạy (CLI `cursor-shuffle --engine`).

Action thuần (không cần store):
- `folder.sanitize`, `folder.reconcile`, `folder.flatten`

Action cần `folder_store`:
- `pack_folders.get`, `pack_folders.set`, `pack_folders.move`,
  `pack_folders.create`, `pack_folders.rename`, `pack_folders.toggle`,
  `pack_folders.ungroup`

Ngữ cảnh có store:
- **Cửa sổ thường trú** (`MainWindow._engine_context`): store là `settings` của
  cửa sổ. Thay đổi làm cửa sổ vẽ lại ngay, giữ nguyên vị trí cuộn.
- **Headless** (`cursor_shuffle/app.py::_headless_engine_context`): store là
  `JsonFileStore` trên file settings. Cửa sổ mở lần sau sẽ đồng bộ cây từ file.
- Không có store: action ghi trả `no_pack_library`.

Mã lỗi: `bad_request`, `unknown_action`, `invalid_params`, `no_pack_library`,
`unknown_folder`.

Thêm action mới: viết logic trong engine trước, rồi thêm nhánh trong `service.py`,
khai báo vào `ENGINE_ACTIONS` (hoặc `_FOLDER_ACTIONS`, `_SLOW_ACTIONS`), thêm
wrapper trong `remote.py`, cập nhật `README.md` và thêm khẳng định trong
`tests/unit/test_engine_independence.py` và `tests/unit/test_engine_service.py`.

## 4. Dữ liệu được lưu

- Khóa settings `pack_folders`: `{"version": 1, "children": [...]}`.
- Node là `{"kind": "item", "id": ...}` hoặc
  `{"kind": "folder", "id", "name", "collapsed", "children": [...]}`.
- Dữ liệu hỏng được làm sạch khi nạp, không gây lỗi.

## 5. Kiểm thử

```bash
pytest -q tests/unit/test_folder_tree.py tests/unit/test_engine_service.py \
       tests/unit/test_engine_independence.py tests/unit/test_engine_*.py
```

Test trong `tests/ui/test_pack_folders_ui.py` kiểm tra phần app (cây hiển thị,
lọc, kéo thả, IPC đi vào cửa sổ). Cần Qt GUI stack.
