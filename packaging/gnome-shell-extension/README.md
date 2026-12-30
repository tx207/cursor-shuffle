# Cursor Shuffle GNOME Shell bridge

This small GNOME Shell extension is the compositor-side half of system-wide
"hide cursor while typing" on GNOME Wayland. The Rust agent remains responsible
for the gesture timer and settings. It receives AT-SPI text-change events and
calls this extension over the session D-Bus to hide or restore the pointer.

The extension does **not** read or store text. Its D-Bus API accepts only a
boolean visibility request. It also watches the Rust agent's D-Bus name and
restores the pointer if that name disappears, and restores it again when the
extension is disabled.

## Install manually (source builds)

Copy this directory to:

`~/.local/share/gnome-shell/extensions/cursor-shuffle@tx207.github.io`

Then enable it:

```sh
gnome-extensions enable cursor-shuffle@tx207.github.io
```

On Wayland, log out and back in if GNOME Shell does not load a newly copied
extension in the current session. The AppImage launcher installs and enables
the bundled copy automatically on GNOME Wayland.

The extension uses Mutter's `inhibit_cursor_visibility()` /
`uninhibit_cursor_visibility()` API where available. Older GNOME releases use
the legacy `set_pointer_visible()` compatibility path. Other Wayland
compositors are not supported by this bridge.
