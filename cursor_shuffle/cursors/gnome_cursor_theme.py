"""Generate GNOME Shell scalable cursor assets from legacy Xcursor themes."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from .xcursor import decode_xcursor, resolve_theme_inheritance_chain

_MARKER_NAME = ".cursor-shuffle-generated.json"
_LEGACY_MARKER_NAME = ".cursorpack-manager-generated.json"


def _cursor_files(theme_path: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for theme_dir in resolve_theme_inheritance_chain(theme_path):
        cursor_dir = theme_dir / "cursors"
        if not cursor_dir.is_dir():
            continue
        try:
            theme_root = theme_dir.resolve()
            entries = sorted(cursor_dir.iterdir(), key=lambda path: path.name)
        except OSError:
            continue
        for path in entries:
            if path.name in {".", ".."} or not path.is_file():
                continue
            if path.is_symlink():
                try:
                    if not path.resolve(strict=True).is_relative_to(theme_root):
                        continue
                except OSError:
                    continue
            files.setdefault(path.name, path)
    return files


def _source_signature(cursor_files: dict[str, Path], preferred_size: int) -> str:
    sources = []
    for name, path in sorted(cursor_files.items()):
        stat = path.stat()
        sources.append((name, str(path.resolve()), stat.st_size, stat.st_mtime_ns))
    payload = json.dumps(
        # Changed whenever the assets are made differently, to replace older ones.
        {"version": 2, "preferred_size": preferred_size, "sources": sources},
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _svg_for_image(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        if not image.save(buffer, "PNG"):
            raise OSError("Could not encode cursor frame as PNG")
        png_data = base64.b64encode(bytes(buffer.data())).decode("ascii")
    finally:
        buffer.close()
    width, height = image.width(), image.height()
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}"><image width="{width}" height="{height}" '
        f'href="data:image/png;base64,{png_data}"/></svg>\n'
    ).encode("ascii")


def ensure_scalable_cursor_theme(
    theme_path: Path,
    theme_id: str,
    preferred_size: int,
    data_home: Path,
) -> tuple[bool, str]:
    """Make legacy Xcursor frames visible to GNOME Shell's scalable cursor loader."""
    theme_path = Path(theme_path)
    data_home = Path(data_home)
    if Path(theme_id).name != theme_id or theme_id in {"", ".", ".."}:
        return False, f"Invalid cursor theme ID: {theme_id!r}"
    destination = data_home / "icons" / theme_id / "cursors_scalable"
    source_scalable = theme_path / "cursors_scalable"
    if source_scalable.is_dir():
        if source_scalable.resolve() != destination.resolve():
            return True, "Theme already provides scalable cursor assets."
        if (
            not (source_scalable / _MARKER_NAME).is_file()
            and not (source_scalable / _LEGACY_MARKER_NAME).is_file()
        ):
            return True, "Existing scalable cursor assets were preserved."

    cursor_files = _cursor_files(theme_path)
    if not cursor_files:
        return False, f"No cursor files found for theme {theme_id}."

    try:
        signature = _source_signature(cursor_files, preferred_size)
    except OSError as exc:
        return False, f"Cannot inspect cursor theme {theme_id}: {exc}"

    parent = destination.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
        if destination.is_symlink():
            return False, f"Refusing to replace symlink: {destination}"
        if destination.exists():
            marker = destination / _MARKER_NAME
            if not marker.is_file() and (destination / _LEGACY_MARKER_NAME).is_file():
                marker = destination / _LEGACY_MARKER_NAME
            if not marker.is_file():
                return True, "Existing scalable cursor assets were preserved."
            saved = json.loads(marker.read_text(encoding="utf-8"))
            if not isinstance(saved, dict) or saved.get("version", 1) != 1:
                return False, f"Invalid generated cursor metadata marker: {marker}"
            if saved.get("signature") == signature:
                return True, "Scalable cursor assets are up to date."

        staging = Path(tempfile.mkdtemp(prefix=".cursors_scalable-", dir=parent))
    except (OSError, json.JSONDecodeError) as exc:
        return False, f"Cannot prepare scalable cursor theme {theme_id}: {exc}"

    generated = 0
    parsed_by_source: dict[tuple[int, int, int, int], tuple[int, list]] = {}
    try:
        shared = staging / "_shared"
        shared.mkdir()
        for name, path in sorted(cursor_files.items()):
            stat = path.stat()
            source_key = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            if source_key not in parsed_by_source:
                parsed_by_source[source_key] = decode_xcursor(path, preferred_size)
            nominal, frames = parsed_by_source[source_key]
            if not frames:
                continue

            cursor_dir = staging / name
            cursor_dir.mkdir()
            metadata = []
            for frame_index, (image, xhot, yhot, delay) in enumerate(frames):
                svg_data = _svg_for_image(image)
                asset_name = f"{hashlib.sha256(svg_data).hexdigest()}.svg"
                shared_asset = shared / asset_name
                if not shared_asset.exists():
                    shared_asset.write_bytes(svg_data)
                filename = f"frame-{frame_index:02d}.svg"
                target_asset = cursor_dir / filename
                try:
                    os.link(shared_asset, target_asset)
                except (OSError, NotImplementedError):
                    shutil.copyfile(shared_asset, target_asset)
                metadata.append(
                    {
                        "filename": filename,
                        "delay": delay,
                        "hotspot_x": xhot,
                        "hotspot_y": yhot,
                        # What the Shell scales by: the cursor size this image is for.
                        "nominal_size": nominal,
                    }
                )

            (cursor_dir / "metadata.json").write_text(
                json.dumps(metadata, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            generated += 1

        if not generated:
            shutil.rmtree(staging)
            return False, f"No valid cursor frames found for theme {theme_id}."

        (staging / _MARKER_NAME).write_text(
            json.dumps({"version": 1, "signature": signature}, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )

        backup: Path | None = None
        if destination.exists():
            backup = parent / f".cursors_scalable-old-{uuid.uuid4().hex}"
            os.replace(destination, backup)
        try:
            os.replace(staging, destination)
        except OSError:
            if backup is not None:
                os.replace(backup, destination)
            raise
        if backup is not None:
            shutil.rmtree(backup)
    except (OSError, ValueError) as exc:
        if staging.exists():
            shutil.rmtree(staging)
        return False, f"Cannot generate scalable cursor assets for {theme_id}: {exc}"

    return True, f"Generated scalable cursor assets for {generated} cursor names."
