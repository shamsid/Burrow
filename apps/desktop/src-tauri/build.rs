use std::path::Path;

fn main() {
    write_placeholder_icon();
    tauri_build::build()
}

/// Writes a placeholder app icon (the burrow arch on the accent green) when
/// icons/icon.png is missing, so a fresh clone builds without binary files in
/// git. Add the real mark as icons/icon.png and run `tauri icon` to replace it.
///
/// A Windows build also needs icons/icon.ico for the executable's resources,
/// so when that is missing it is written too, wrapping icon.png.
fn write_placeholder_icon() {
    let png = Path::new("icons/icon.png");
    if !png.exists() {
        std::fs::create_dir_all("icons").expect("create icons/");
        std::fs::write(png, placeholder_png(128)).expect("write icons/icon.png");
    }
    let ico = Path::new("icons/icon.ico");
    if !ico.exists() {
        let bytes = std::fs::read(png).expect("read icons/icon.png");
        std::fs::write(ico, ico_from_png(&bytes)).expect("write icons/icon.ico");
    }
}

/// An ICO file holding one PNG image, which Windows has read since Vista.
fn ico_from_png(png: &[u8]) -> Vec<u8> {
    // Width and height sit in the IHDR chunk; ICO stores 256 and up as 0.
    let side = |at: usize| {
        let v = u32::from_be_bytes(png[at..at + 4].try_into().expect("PNG header"));
        u8::try_from(v).unwrap_or(0)
    };
    let mut out = Vec::with_capacity(22 + png.len());
    out.extend_from_slice(&[0, 0, 1, 0, 1, 0]); // reserved, type icon, one image
    out.extend_from_slice(&[side(16), side(20), 0, 0]); // width, height, palette, reserved
    out.extend_from_slice(&1u16.to_le_bytes()); // colour planes
    out.extend_from_slice(&32u16.to_le_bytes()); // bits per pixel
    out.extend_from_slice(&(png.len() as u32).to_le_bytes());
    out.extend_from_slice(&22u32.to_le_bytes()); // image starts after this header
    out.extend_from_slice(png);
    out
}

fn placeholder_png(n: u32) -> Vec<u8> {
    const ACCENT: [u8; 3] = [0x3E, 0x6A, 0x4F];
    const MARK: [u8; 3] = [0xFF, 0xFD, 0xF8];
    let s = n as f32 / 512.0; // shapes are drawn on a 512 grid, then scaled
    let radius = 96.0 * s;
    let mut raw = Vec::with_capacity(((n * 4 + 1) * n) as usize);
    for y in 0..n {
        raw.push(0); // PNG filter: none
        for x in 0..n {
            let (fx, fy) = (x as f32 + 0.5, y as f32 + 0.5);
            // rounded square
            let cx = fx.clamp(radius, n as f32 - radius);
            let cy = fy.clamp(radius, n as f32 - radius);
            if (fx - cx).powi(2) + (fy - cy).powi(2) > radius * radius {
                raw.extend_from_slice(&[0, 0, 0, 0]);
                continue;
            }
            // arch, legs and ground line, in 512-grid units
            let (gx, gy) = (fx / s, fy / s);
            let (dx, dy) = (gx - 256.0, gy - 330.0);
            let d2 = dx * dx + dy * dy;
            let arch = dy <= 0.0 && (110.0f32.powi(2)..=150.0f32.powi(2)).contains(&d2);
            let legs = dy > 0.0 && dy <= 40.0 && (106.0..=150.0).contains(&dx.abs());
            let ground = (370.0..=392.0).contains(&gy) && (96.0..=416.0).contains(&gx);
            let c = if arch || legs || ground { MARK } else { ACCENT };
            raw.extend_from_slice(&[c[0], c[1], c[2], 255]);
        }
    }

    let mut ihdr = Vec::new();
    ihdr.extend_from_slice(&n.to_be_bytes());
    ihdr.extend_from_slice(&n.to_be_bytes());
    ihdr.extend_from_slice(&[8, 6, 0, 0, 0]); // 8-bit RGBA

    let mut out = b"\x89PNG\r\n\x1a\n".to_vec();
    chunk(&mut out, b"IHDR", &ihdr);
    chunk(&mut out, b"IDAT", &zlib_stored(&raw));
    chunk(&mut out, b"IEND", &[]);
    out
}

fn chunk(out: &mut Vec<u8>, kind: &[u8; 4], data: &[u8]) {
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    let start = out.len();
    out.extend_from_slice(kind);
    out.extend_from_slice(data);
    let crc = crc32(&out[start..]);
    out.extend_from_slice(&crc.to_be_bytes());
}

/// A zlib stream of uncompressed deflate blocks. Big, but needs no crates.
fn zlib_stored(data: &[u8]) -> Vec<u8> {
    let mut out = vec![0x78, 0x01];
    let blocks: Vec<&[u8]> = data.chunks(65_535).collect();
    for (i, block) in blocks.iter().enumerate() {
        out.push(u8::from(i + 1 == blocks.len()));
        let len = block.len() as u16;
        out.extend_from_slice(&len.to_le_bytes());
        out.extend_from_slice(&(!len).to_le_bytes());
        out.extend_from_slice(block);
    }
    let (mut a, mut b) = (1u32, 0u32);
    for &byte in data {
        a = (a + byte as u32) % 65_521;
        b = (b + a) % 65_521;
    }
    out.extend_from_slice(&((b << 16) | a).to_be_bytes());
    out
}

fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xFFFF_FFFFu32;
    for &byte in data {
        crc ^= byte as u32;
        for _ in 0..8 {
            crc = if crc & 1 != 0 { (crc >> 1) ^ 0xEDB8_8320 } else { crc >> 1 };
        }
    }
    !crc
}
