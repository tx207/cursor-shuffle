"""App picker: .desktop parsing, installed-app scanning, input validation."""

from __future__ import annotations

from pathlib import Path


from cursor_shuffle.core.app_picker import (
    InstalledApp,
    app_id_from_desktop_exec,
    app_id_from_exe_path,
    classify_foreground_failure,
    dedupe_installed_apps,
    default_desktop_dirs,
    filter_installed_apps,
    parse_desktop_entry,
    scan_desktop_apps,
    scan_windows_installed_apps,
    validate_manual_app_id,
    windows_app_from_uninstall_values,
)

DESKTOP_ENTRY = """[Desktop Entry]
Type=Application
Name=Firefox
Exec=/usr/bin/firefox --new-window %U
Icon=firefox
StartupWMClass=Firefox
"""


def make_desktop(tmp_path: Path, name: str, body: str) -> Path:
    target = tmp_path / name
    target.write_text(body, encoding="utf-8")
    return target


def make_app(name: str, app_id: str, detail: str = "") -> InstalledApp:
    return InstalledApp(display_name=name, app_id=app_id, detail=detail)


def test_parse_desktop_entry_prefers_startup_wm_class():
    app = parse_desktop_entry(DESKTOP_ENTRY, desktop_id="firefox.desktop")
    assert app is not None
    assert app.display_name == "Firefox"
    assert app.app_id == "firefox"
    assert app.detail == "firefox.desktop"


def test_parse_desktop_entry_falls_back_to_exec_binary():
    text = """[Desktop Entry]
Type=Application
Name=Some Editor
Exec=/opt/some-editor/some-editor --flag
"""
    app = parse_desktop_entry(text, desktop_id="some-editor.desktop")
    assert app is not None
    assert app.app_id == "some-editor"


def test_parse_desktop_entry_skips_hidden_entries():
    assert parse_desktop_entry(
        "[Desktop Entry]\nType=Application\nName=Hidden App\nNoDisplay=true\nExec=/usr/bin/hidden\n",
        desktop_id="hidden.desktop",
    ) is None
    assert parse_desktop_entry(
        "[Desktop Entry]\nType=Application\nName=Hidden App\nHidden=1\nExec=/usr/bin/hidden\n",
        desktop_id="hidden.desktop",
    ) is None
    assert parse_desktop_entry(
        "[Desktop Entry]\nType=Link\nName=Link App\nExec=/usr/bin/link\n",
        desktop_id="link.desktop",
    ) is None


def test_parse_desktop_entry_ignores_other_sections_and_localized_keys():
    text = """[Desktop Entry]
Name[vi]=L Dun
Name=Firefox
Exec=/usr/bin/ignored
[Other Section]
Name=Not A Desktop Entry
Exec=/usr/bin/ignored-2
"""
    app = parse_desktop_entry(text, desktop_id="firefox.desktop")
    assert app is not None
    assert app.display_name == "Firefox"
    assert app.app_id == "ignored"


def test_parse_desktop_entry_uses_desktop_id_as_fallback_name():
    app = parse_desktop_entry(
        "[Desktop Entry]\nType=Application\nExec=/usr/bin/my-tool\n",
        desktop_id="my-tool.desktop",
    )
    assert app is not None
    assert app.display_name == "my-tool"


def test_parse_desktop_entry_with_no_usable_identifier_returns_none():
    assert parse_desktop_entry("[Desktop Entry]\nType=Application\nName=Nothing\n", "x.desktop") is None
    assert parse_desktop_entry("", "x.desktop") is None
    assert parse_desktop_entry(None, "x.desktop") is None


def test_parse_desktop_entry_rejects_unsafe_startup_wm_class():
    app = parse_desktop_entry(
        "[Desktop Entry]\nType=Application\nName=Bad\nStartupWMClass=Bad/Unsafe\nExec=/usr/bin/good\n",
        desktop_id="bad.desktop",
    )
    assert app is not None
    assert app.app_id == "good"


def test_app_id_from_desktop_exec_strips_field_codes_and_args():
    assert app_id_from_desktop_exec("firefox %U") == "firefox"
    assert app_id_from_desktop_exec("firefox --new-window %F") == "firefox"
    assert app_id_from_desktop_exec("/usr/bin/code") == "code"
    assert app_id_from_desktop_exec("/usr/bin/code --some-flag") == "code"
    assert app_id_from_desktop_exec('"/opt/my app/myapp"') == "myapp"
    assert app_id_from_desktop_exec("flatpak run com.example.MyApp") == "com.example.myapp"
    assert app_id_from_desktop_exec("flatpak run --no-shell com.example.MyApp") == "com.example.myapp"
    assert app_id_from_desktop_exec("env VAR=value /usr/bin/mytool") == "mytool"
    assert app_id_from_desktop_exec("") == ""
    assert app_id_from_desktop_exec(None) == ""


def test_validate_manual_app_id_normalizes_and_rejects_paths():
    assert validate_manual_app_id("Firefox") == "firefox"
    assert validate_manual_app_id("  firefox  ") == "firefox"
    assert validate_manual_app_id("'Firefox'") == "firefox"
    assert validate_manual_app_id("/home/user/firefox") == "firefox"
    assert validate_manual_app_id("C:\\Apps\\Firefox.exe") == "firefox"
    assert validate_manual_app_id("") == ""
    # .exe is stripped regardless of platform (the Linux foreground report
    # never includes an .exe suffix either).
    assert validate_manual_app_id("Firefox.EXE") == "firefox"
    assert validate_manual_app_id("   ") == ""
    assert validate_manual_app_id(".") == ""
    assert validate_manual_app_id("..") == ""
    assert validate_manual_app_id("/") == ""
    assert validate_manual_app_id("a/b/c") == "c"
    assert validate_manual_app_id("bad:name") == ""
    assert validate_manual_app_id("bad*name") == ""
    assert validate_manual_app_id("bad**name") == ""
    assert validate_manual_app_id("bad\u0007name") == ""
    assert validate_manual_app_id("x" * 129) == ""
    assert validate_manual_app_id(None) == ""
    assert validate_manual_app_id(123) == ""


def test_validate_manual_app_id_strips_exe_suffix():
    assert validate_manual_app_id("Firefox.exe") == "firefox"
    assert validate_manual_app_id("Firefox.EXE") == "firefox"
    assert validate_manual_app_id("code.exe") == "code"


def test_app_id_from_exe_path():
    assert app_id_from_exe_path("C:\\Program Files\\Code\\code.exe") == "code"
    assert app_id_from_exe_path("/usr/bin/firefox") == "firefox"
    assert app_id_from_exe_path("") == ""
    assert app_id_from_exe_path(None) == ""
    assert app_id_from_exe_path("C:\\Apps\\no-extension") == "no-extension"


def test_dedupe_installed_apps_sorts_and_keeps_one_per_app_id():
    apps = [
        make_app("Beta", "beta", "beta.desktop"),
        make_app("alpha", "alpha", "alpha.desktop"),
        make_app("Alpha Copy", "alpha", "alpha2.desktop"),
        make_app("Beta", "", "whatever"),
    ]
    assert dedupe_installed_apps(apps) == [
        make_app("alpha", "alpha", "alpha.desktop"),
        make_app("Beta", "beta", "beta.desktop"),
    ]


def test_filter_installed_apps_matches_name_id_and_detail():
    apps = [
        make_app("Firefox", "firefox", "firefox.desktop"),
        make_app("Visual Studio Code", "code", "code.desktop"),
        make_app("Terminal", "gnome-terminal", "terminal.desktop"),
    ]
    assert [app.app_id for app in filter_installed_apps(apps, "")] == [
        "firefox",
        "gnome-terminal",
        "code",
    ]
    assert [app.app_id for app in filter_installed_apps(apps, "fire")] == ["firefox"]
    assert [app.app_id for app in filter_installed_apps(apps, "CODE")] == ["code"]
    assert [app.app_id for app in filter_installed_apps(apps, "terminal.desktop")] == [
        "gnome-terminal"
    ]
    assert filter_installed_apps(apps, "zzz") == []
    assert filter_installed_apps(apps, None) == [
        make_app("Firefox", "firefox", "firefox.desktop"),
        make_app("Terminal", "gnome-terminal", "terminal.desktop"),
        make_app("Visual Studio Code", "code", "code.desktop"),
    ]


def test_scan_desktop_apps_reads_directories_in_order(tmp_path):
    user_dir = tmp_path / "user"
    sys_dir = tmp_path / "system"
    user_dir.mkdir()
    sys_dir.mkdir()
    make_desktop(
        user_dir,
        "firefox.desktop",
        "[Desktop Entry]\nName=Firefox (user)\nExec=/usr/bin/firefox\nStartupWMClass=firefox\n",
    )
    make_desktop(
        sys_dir,
        "firefox.desktop",
        "[Desktop Entry]\nName=Firefox (system)\nExec=/usr/bin/firefox\nStartupWMClass=firefox\n",
    )
    make_desktop(
        sys_dir,
        "vim.desktop",
        "[Desktop Entry]\nName=Vim\nExec=/usr/bin/vim\n",
    )
    make_desktop(
        sys_dir,
        "hidden.desktop",
        "[Desktop Entry]\nName=Hidden\nNoDisplay=true\nExec=/usr/bin/hidden\n",
    )
    apps = scan_desktop_apps([user_dir, sys_dir])
    assert [(app.app_id, app.display_name) for app in apps] == [
        ("firefox", "Firefox (user)"),
        ("vim", "Vim"),
    ]


def test_scan_desktop_apps_skips_unreadable_directories(tmp_path):
    apps = scan_desktop_apps([tmp_path / "missing", tmp_path])
    assert apps == []


def test_default_desktop_dirs_honours_xdg_variables():
    dirs = default_desktop_dirs(
        home="/home/demo",
        environ={"HOME": "/home/demo", "XDG_DATA_HOME": "", "XDG_DATA_DIRS": "/usr/local/share:/usr/share"},
    )
    assert dirs[0] == Path("/home/demo/.local/share/applications")
    assert dirs[1] == Path("/usr/local/share/applications")
    assert dirs[2] == Path("/usr/share/applications")

    no_dirs = default_desktop_dirs(
        home="/home/demo", environ={"HOME": "/home/demo", "XDG_DATA_HOME": "", "XDG_DATA_DIRS": ""}
    )
    assert no_dirs[0] == Path("/home/demo/.local/share/applications")
    assert no_dirs[1] == Path("/usr/share/applications")


def test_windows_app_from_uninstall_values_from_display_icon():
    app = windows_app_from_uninstall_values(
        "Visual Studio Code", "C:\\Program Files\\Code\\code.exe,0"
    )
    assert app is not None
    assert app.app_id == "code"
    assert app.display_name == "Visual Studio Code"


def test_windows_app_from_uninstall_values_skips_uninstall_bundle():
    app = windows_app_from_uninstall_values(
        "Cursor Shuffle", "", "", "C:\\Apps\\unins000.exe"
    )
    assert app is None

    app = windows_app_from_uninstall_values(
        "My App", "", "", '"C:\\Apps\\MyApp.exe" /quiet'
    )
    assert app is not None
    assert app.app_id == "myapp"

    assert windows_app_from_uninstall_values("", "C:\\Apps\\code.exe,0") is None
    assert windows_app_from_uninstall_values("X") is None


def test_scan_windows_installed_apps_merges_registry_and_shortcuts(tmp_path):
    def fake_registry():
        return [make_app("Registry App", "registry-app", "C:\\apps\\registry-app.exe")]

    shortcut_dir = tmp_path / "Programs"
    shortcut_dir.mkdir()
    (shortcut_dir / "ShortcutApp.lnk").write_text("x", encoding="utf-8")
    (shortcut_dir / "NoExe.lnk").write_text("x", encoding="utf-8")

    def fake_resolver(paths):
        return {shortcut_dir / "ShortcutApp.lnk": "C:\\Apps\\shortcut-app.exe"}

    apps = scan_windows_installed_apps(
        registry_reader=fake_registry,
        start_menu_dirs=[shortcut_dir],
        lnk_resolver=fake_resolver,
    )
    ids = [app.app_id for app in apps]
    assert "registry-app" in ids
    assert "shortcut-app" in ids
    # No executable info: the shortcut falls back to the filename.
    assert "noexe" in ids


def test_scan_windows_installed_apps_skips_shortcuts_with_unresolvable_target(tmp_path):
    start_dir = tmp_path / "Programs"
    start_dir.mkdir()
    (start_dir / "App.lnk").write_text("x", encoding="utf-8")

    apps = scan_windows_installed_apps(
        registry_reader=lambda: [],
        start_menu_dirs=[start_dir],
        lnk_resolver=lambda paths: {},
    )
    # Falls back to the shortcut filename as the id ("app").
    assert [app.app_id for app in apps] == ["app"]


def test_classify_foreground_failure():
    from cursor_shuffle.core.app_picker import (
        FOREGROUND_NO_WINDOW,
        FOREGROUND_UNAVAILABLE,
        FOREGROUND_WAYLAND_UNSUPPORTED,
    )

    # Hyprland reports focus via hyprctl; a failure here is "no window".
    assert classify_foreground_failure(is_wayland=True, has_display=True, is_hyprland=True) == FOREGROUND_NO_WINDOW
    # Plain Wayland without a display cannot report focus.
    assert classify_foreground_failure(is_wayland=True, has_display=False) == FOREGROUND_WAYLAND_UNSUPPORTED
    # Headless (no display at all, neither X nor Hyprland).
    assert classify_foreground_failure(is_wayland=False, has_display=False) == FOREGROUND_UNAVAILABLE
    # X11 focus failed (or X11 present but focus lost).
    assert classify_foreground_failure(is_wayland=False, has_display=True) == FOREGROUND_NO_WINDOW
    # GNOME/KDE Wayland export DISPLAY for XWayland; XGetInputFocus cannot see
    # native windows there, so this is a Wayland session, not "no window".
    assert classify_foreground_failure(is_wayland=True, has_display=True) == FOREGROUND_WAYLAND_UNSUPPORTED


def test_session_is_wayland_reads_the_real_session_markers():
    from cursor_shuffle.core.app_picker import session_is_wayland

    # XWayland keeps DISPLAY set on Wayland; it must not decide the session.
    assert session_is_wayland({"DISPLAY": ":0"}) is False
    assert session_is_wayland({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}) is True
    assert session_is_wayland({"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"}) is True
    assert session_is_wayland({"DISPLAY": ":0", "XDG_SESSION_TYPE": " Wayland "}) is True
    assert session_is_wayland({"DISPLAY": ":0", "QT_QPA_PLATFORM": "wayland"}) is True
    assert session_is_wayland({"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}) is False
    assert session_is_wayland({}) is False


def test_self_app_ids_reject_cursorshuffle_windows():
    from cursor_shuffle.core.app_picker import is_self_app_id, self_app_ids

    assert "cursor-shuffle" in self_app_ids()
    assert "io.github.tx207.cursor-shuffle" in self_app_ids()
    assert is_self_app_id("Cursor Shuffle") is True
    assert is_self_app_id("io.github.tx207.cursor-shuffle") is True
    # A source checkout runs as python; that must stay pickable for other apps.
    assert is_self_app_id("python3") is False
    assert is_self_app_id("firefox") is False
    assert is_self_app_id("") is False
    assert is_self_app_id(None) is False


def test_scan_desktop_apps_is_deterministic(tmp_path):
    make_desktop(
        tmp_path,
        "b.desktop",
        "[Desktop Entry]\nName=B\nExec=/usr/bin/b\n",
    )
    make_desktop(
        tmp_path,
        "a.desktop",
        "[Desktop Entry]\nName=A\nExec=/usr/bin/a\n",
    )
    apps = scan_desktop_apps([tmp_path])
    assert [app.app_id for app in apps] == ["a", "b"]
