//! The tray icon: one frame of the active theme's arrow, or a drawn pointer.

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

/// Decode only the first frame of the size whose pixel width is nearest to
/// `target` (the nominal size in the table of contents can differ from it).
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

    let mut firsts: Vec<(u32, u32)> = Vec::new(); // (nominal size, position)
    for _ in 0..entries {
        let (kind, nominal, position) = (word(reader)?, word(reader)?, word(reader)?);
        if kind == IMAGE_CHUNK && !firsts.iter().any(|&(size, _)| size == nominal) {
            firsts.push((nominal, position));
        }
    }

    let mut best: Option<(u32, u32, u32, u64)> = None; // distance-ordered choice
    for &(_, position) in &firsts {
        reader
            .seek(SeekFrom::Start(u64::from(position) + 16))
            .ok()?;
        let (width, height) = (word(reader)?, word(reader)?);
        if width == 0 || height == 0 || width > MAX_SIDE || height > MAX_SIDE {
            continue;
        }
        let distance = width.abs_diff(target);
        let better = best.is_none_or(|(d, w, ..)| (distance, w) < (d, width));
        if better {
            best = Some((distance, width, height, u64::from(position) + 36));
        }
    }
    let (_, width, height, pixels_at) = best?;
    reader.seek(SeekFrom::Start(pixels_at)).ok()?;
    let mut bytes = vec![0; (width * height * 4) as usize];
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

/// The same pointer shape the window draws when no theme is active.
pub fn pointer_image() -> Image {
    const POINTS: [(f32, f32); 7] = [
        (7.0, 4.0),
        (7.0, 25.0),
        (13.0, 20.0),
        (18.0, 28.0),
        (21.0, 26.0),
        (16.0, 18.0),
        (24.0, 18.0),
    ];
    let inside = |x: i32, y: i32| {
        let (px, py) = (x as f32 + 0.5, y as f32 + 0.5);
        let mut odd = false;
        for (i, &(x1, y1)) in POINTS.iter().enumerate() {
            let (x2, y2) = POINTS[(i + 1) % POINTS.len()];
            if (y1 > py) != (y2 > py) && px < (x2 - x1) * (py - y1) / (y2 - y1) + x1 {
                odd = !odd;
            }
        }
        odd
    };
    let side = TRAY_SIZE as i32;
    let argb = (0..side * side)
        .map(|i| {
            let (x, y) = (i % side, i / side);
            if !inside(x, y) {
                0
            } else if inside(x - 1, y) && inside(x + 1, y) && inside(x, y - 1) && inside(x, y + 1) {
                0xff4f_8cff
            } else {
                0xff1c_1c1c
            }
        })
        .collect();
    Image {
        width: TRAY_SIZE,
        height: TRAY_SIZE,
        argb,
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
    fn picks_by_pixel_width_and_reads_one_frame() {
        let file = xcursor(&[
            (24, 24, 0xff000001),
            (24, 24, 0xff000002), // second animation frame
            (32, 48, 0xff000003), // nominal 32 but 48 px wide
            (48, 36, 0xff000004),
        ]);
        let image = xcursor_frame(&mut Cursor::new(file), 32).unwrap();
        assert_eq!((image.width, image.argb[0]), (36, 0xff000004));
    }

    #[test]
    fn equal_distance_prefers_the_larger_frame() {
        let file = xcursor(&[(40, 40, 0xff000001), (24, 24, 0xff000002)]);
        assert_eq!(xcursor_frame(&mut Cursor::new(file), 32).unwrap().width, 40);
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
    fn draws_a_pointer() {
        let image = pointer_image();
        assert_eq!(image.argb.len(), 1024);
        assert_eq!(image.argb[0], 0);
        assert!(image.argb.contains(&0xff4f_8cff));
    }
}
