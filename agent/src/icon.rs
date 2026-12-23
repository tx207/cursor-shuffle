//! The tray icon: one frame of the active theme's arrow, or the app's glyph.

use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

const IMAGE_CHUNK: u32 = 0xfffd_0002;
const MAX_SIDE: u32 = 512;
/// Trays draw icons around this size.
pub const TRAY_SIZE: u32 = 32;

/// Straight (not premultiplied) ARGB pixels, row by row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Image {
    pub width: u32,
    pub height: u32,
    pub argb: Vec<u32>,
}

fn word(reader: &mut impl Read) -> Option<u32> {
    let mut bytes = [0; 4];
    reader.read_exact(&mut bytes).ok()?;
    Some(u32::from_le_bytes(bytes))
}

fn unpremultiply(pixel: u32) -> u32 {
    let alpha = pixel >> 24;
    if alpha == 0 || alpha == 255 {
        return pixel;
    }
    let channel = |shift: u32| ((((pixel >> shift) & 0xff) * 255 + alpha / 2) / alpha).min(255);
    (alpha << 24) | (channel(16) << 16) | (channel(8) << 8) | channel(0)
}

/// The first image of the size that programs show when asked for `target`,
/// chosen as `decode_xcursor` in `cursors/xcursor.py` does: by nominal size,
/// as libXcursor does. The image itself is often larger (room for a shadow).
/// Only that image is decoded.
pub fn xcursor_frame<R: Read + Seek>(reader: &mut R, target: u32) -> Option<Image> {
    let mut magic = [0; 4];
    reader.read_exact(&mut magic).ok()?;
    if &magic != b"Xcur" {
        return None;
    }
    let header_size = word(reader)?;
    let _version = word(reader)?;
    let entries = word(reader)?.min(4096);
    reader.seek(SeekFrom::Start(header_size.into())).ok()?;

    let mut images: Vec<(u32, u32)> = Vec::new(); // (nominal size, position)
    let mut positions: Vec<u32> = Vec::new();
    for _ in 0..entries {
        let (kind, nominal, position) = (word(reader)?, word(reader)?, word(reader)?);
        positions.push(position);
        if kind == IMAGE_CHUNK {
            images.push((nominal, position));
        }
    }
    // Sizes in the order the file first lists them, which breaks a tie.
    let mut sizes: Vec<u32> = Vec::new();
    for &(nominal, _) in &images {
        if !sizes.contains(&nominal) {
            sizes.push(nominal);
        }
    }
    sizes.sort_by_key(|size| size.abs_diff(target));
    // The next best size only counts if a file is damaged.
    for size in sizes {
        for &(nominal, position) in &images {
            if nominal == size {
                // A chunk ends where the next one begins.
                let end = positions.iter().filter(|&&p| p > position).min();
                let image = xcursor_image(reader, position, nominal, end.copied());
                if image.is_some() {
                    return image;
                }
            }
        }
    }
    None
}

/// The image chunk at `position`, if it is sound.
fn xcursor_image<R: Read + Seek>(
    reader: &mut R,
    position: u32,
    nominal: u32,
    end: Option<u32>,
) -> Option<Image> {
    reader.seek(SeekFrom::Start(position.into())).ok()?;
    let mut header = [0; 9];
    for value in &mut header {
        *value = word(reader)?;
    }
    let [length, kind, subtype, version, width, height, x_hot, y_hot, _delay] = header;
    if length != 36 || kind != IMAGE_CHUNK || subtype != nominal || version != 1 {
        return None;
    }
    if width == 0 || height == 0 || width > MAX_SIDE || height > MAX_SIDE {
        return None;
    }
    let size = width * height * 4;
    let past_the_chunk =
        end.is_some_and(|end| u64::from(end) < u64::from(position) + 36 + u64::from(size));
    if x_hot > width || y_hot > height || past_the_chunk {
        return None;
    }
    let mut bytes = vec![0; size as usize];
    reader.read_exact(&mut bytes).ok()?;
    let argb = bytes
        .chunks_exact(4)
        .map(|c| unpremultiply(u32::from_le_bytes([c[0], c[1], c[2], c[3]])))
        .collect();
    Some(Image {
        width,
        height,
        argb,
    })
}

/// The `left_ptr` (or `default`) file of a theme in the first root that has it.
pub fn theme_arrow(roots: &[PathBuf], theme_id: &str) -> Option<PathBuf> {
    // The id is a directory name; never let settings point elsewhere.
    if theme_id.is_empty() || Path::new(theme_id).file_name() != Some(theme_id.as_ref()) {
        return None;
    }
    roots.iter().find_map(|root| {
        let cursors = root.join(theme_id).join("cursors");
        [
            "left_ptr",
            "default",
            "left_ptr.cur",
            "left_ptr.ani",
            "default.cur",
            "default.ani",
        ]
        .iter()
        .map(|name| cursors.join(name))
        .find(|path| path.is_file())
    })
}

pub fn theme_image(roots: &[PathBuf], theme_id: &str) -> Option<Image> {
    let file = std::fs::File::open(theme_arrow(roots, theme_id)?).ok()?;
    xcursor_frame(&mut std::io::BufReader::new(file), TRAY_SIZE)
}

/// The glyph the window shows in the tray when no theme pointer is in use.
/// `scripts/render_agent_icon.py` renders it from the window's SVG, as
/// little-endian ARGB words.
pub fn default_image() -> Image {
    const PIXELS: &[u8] = include_bytes!("tray_icon.argb");
    const _: () = assert!(PIXELS.len() == (TRAY_SIZE * TRAY_SIZE * 4) as usize);
    Image {
        width: TRAY_SIZE,
        height: TRAY_SIZE,
        argb: PIXELS
            .chunks_exact(4)
            .map(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]]))
            .collect(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    /// An Xcursor file with one solid frame per (nominal, width, color).
    fn xcursor(frames: &[(u32, u32, u32)]) -> Vec<u8> {
        let mut out = b"Xcur".to_vec();
        for v in [16, 1, frames.len() as u32] {
            out.extend(v.to_le_bytes());
        }
        let mut position = 16 + 12 * frames.len() as u32;
        for &(nominal, width, _) in frames {
            for v in [IMAGE_CHUNK, nominal, position] {
                out.extend(v.to_le_bytes());
            }
            position += 36 + width * width * 4;
        }
        for &(nominal, width, color) in frames {
            for v in [36, IMAGE_CHUNK, nominal, 1, width, width, 0, 0, 0] {
                out.extend(v.to_le_bytes());
            }
            for _ in 0..width * width {
                out.extend(color.to_le_bytes());
            }
        }
        out
    }

    #[test]
    fn picks_by_nominal_size_and_reads_one_image() {
        let file = xcursor(&[
            (24, 24, 0xff000001),
            (32, 48, 0xff000002), // nominal 32 but 48 px wide (shadow room)
            (32, 48, 0xff000003), // second animation frame
            (48, 36, 0xff000004),
        ]);
        let image = xcursor_frame(&mut Cursor::new(file), 32).unwrap();
        assert_eq!((image.width, image.argb[0]), (48, 0xff000002));
    }

    #[test]
    fn equal_distance_takes_the_size_the_file_lists_first() {
        let file = xcursor(&[(40, 40, 0xff000001), (24, 24, 0xff000002)]);
        assert_eq!(xcursor_frame(&mut Cursor::new(file), 32).unwrap().width, 40);
        let file = xcursor(&[(24, 24, 0xff000002), (40, 40, 0xff000001)]);
        assert_eq!(xcursor_frame(&mut Cursor::new(file), 32).unwrap().width, 24);
    }

    #[test]
    fn a_damaged_image_gives_way_to_the_next_best() {
        // The nearest size says it is wider than its chunk holds.
        let mut file = xcursor(&[(32, 8, 0xff000001), (48, 8, 0xff000002)]);
        let width_at = 16 + 2 * 12 + 16;
        file[width_at..width_at + 4].copy_from_slice(&9u32.to_le_bytes());
        let image = xcursor_frame(&mut Cursor::new(file), 32).unwrap();
        assert_eq!(image.argb[0], 0xff000002);
    }

    #[test]
    fn unpremultiplies_and_rejects_junk() {
        assert_eq!(unpremultiply(0x80_40_00_80), 0x80_80_00_ff);
        assert!(xcursor_frame(&mut Cursor::new(b"junk".to_vec()), 32).is_none());
        let mut truncated = xcursor(&[(24, 24, 1)]);
        truncated.truncate(100);
        assert!(xcursor_frame(&mut Cursor::new(truncated), 32).is_none());
    }

    #[test]
    fn theme_ids_cannot_leave_the_theme_dirs() {
        let roots = [PathBuf::from("/")];
        for id in ["", "..", "a/b", "/etc"] {
            assert!(theme_arrow(&roots, id).is_none(), "{id:?}");
        }
    }

    #[test]
    fn the_default_glyph_is_a_white_pointer_with_a_blue_arrow() {
        let image = default_image();
        assert_eq!(image.argb.len(), 1024);
        assert_eq!(image.argb[0], 0);
        assert!(image.argb.contains(&0xffff_ffff));
        assert!(image.argb.contains(&0xff25_63eb));
    }
}
