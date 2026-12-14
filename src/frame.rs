//! Turning a captured PNG into something the detector can read (§5.4b).
//!
//! The compositor can only hand back PNG — GJS cannot carry raw pixels and
//! two of the three routes that look like they can fail *silently*, which is
//! the whole of §5.4b. So the bytes arrive encoded and are decoded here,
//! where a decoder is an ordinary dependency rather than a marshalling
//! accident.
//!
//! Luma rather than RGB because everything downstream is a gradient: §5.4's
//! measured pipeline is grayscale → Sobel → threshold, and carrying three
//! channels to throw two away costs 3× the memory for nothing.

use muvor_core::Rect;

/// One decoded frame: single-channel luma, one byte per pixel, `w` bytes per
/// row.
pub struct Luma {
    pub pixels: Vec<u8>,
    pub w: usize,
    pub h: usize,
    /// Where this image's `0,0` sits in screen coordinates — the capture's
    /// own origin, so a rectangle found in image space comes back in the
    /// space every other rectangle in muvor already uses (D13).
    pub origin: (i32, i32),
}

impl Luma {
    pub const fn bounds(&self) -> Rect {
        Rect::new(self.origin.0, self.origin.1, self.w as i32, self.h as i32)
    }
}

/// One decoded frame in colour, 3 bytes per pixel, for the trained model,
/// which was trained on colour (plan.md §13).
pub struct Rgb {
    pub pixels: Vec<u8>,
    pub w: usize,
    pub h: usize,
}

/// Decode a captured PNG to RGB, dropping alpha as Pillow's `convert("RGB")`
/// does — the frame the model is fed must be the one it was scored on.
pub fn decode_rgb(png: &[u8]) -> Result<Rgb, String> {
    let (buf, w, h, channels) = read(png)?;
    let pixels = buf
        .chunks_exact(channels)
        .take(w * h)
        .flat_map(|px| [px[0], px[1], px[2]])
        .collect();
    Ok(Rgb { pixels, w, h })
}

/// The PNG's 8-bit RGB(A) bytes, width, height and channels per pixel.
fn read(png: &[u8]) -> Result<(Vec<u8>, usize, usize, usize), String> {
    let decoder = png::Decoder::new(std::io::Cursor::new(png));
    let mut reader = decoder
        .read_info()
        .map_err(|e| format!("capture is not a PNG: {e}"))?;
    let mut buf = vec![0; reader.output_buffer_size().unwrap_or(0)];
    let info = reader
        .next_frame(&mut buf)
        .map_err(|e| format!("PNG decode failed: {e}"))?;
    let (w, h) = (info.width as usize, info.height as usize);
    let channels = info.color_type.samples();

    // The compositor writes 8-bit RGBA today. Anything else is not a
    // failure to hide — a 16-bit or palette frame decoded as if it were
    // 8-bit RGBA would produce a plausible, wrong image, and §5.4b is a
    // whole section about plausible wrong images.
    if info.bit_depth != png::BitDepth::Eight {
        return Err(format!(
            "capture is {:?}-bit; muvor's decoder handles 8-bit only",
            info.bit_depth
        ));
    }
    if channels < 3 {
        return Err(format!(
            "capture has {channels} channel(s); muvor's decoder expects RGB or RGBA"
        ));
    }
    Ok((buf, w, h, channels))
}

/// Decode a captured PNG to luma.
///
/// Rec. 601 weights, in integers: the coefficients differ between 601 and
/// 709 by a few percent and nothing downstream is sensitive to it, but
/// picking one and saying so is cheaper than wondering later.
pub fn decode(png: &[u8], origin: (i32, i32)) -> Result<Luma, String> {
    let (buf, w, h, channels) = read(png)?;
    Ok(luma_of(&buf, w, h, channels, origin))
}

/// Luma and RGB from one read: the trained model wants colour and the
/// fingerprint wants luma, and inflating a 1080p PNG costs ~30 ms each time.
pub fn decode_both(png: &[u8], origin: (i32, i32)) -> Result<(Luma, Rgb), String> {
    let (buf, w, h, channels) = read(png)?;
    let luma = luma_of(&buf, w, h, channels, origin);
    let pixels = buf
        .chunks_exact(channels)
        .take(w * h)
        .flat_map(|px| [px[0], px[1], px[2]])
        .collect();
    Ok((luma, Rgb { pixels, w, h }))
}

/// One RGB frame from RGBA strips laid top to bottom, `w` pixels wide and
/// `h` tall in all (the shell's raw capture, extension v18). Alpha is
/// dropped as [`decode_rgb`] drops it. Strips that do not add up to the
/// frame are an error, never a frame with a seam in it.
pub fn rgb_from_strips(strips: &[Vec<u8>], w: usize, h: usize) -> Result<Rgb, String> {
    let bytes: usize = strips.iter().map(Vec::len).sum();
    if bytes != w * h * 4 || strips.iter().any(|s| s.len() % (w * 4).max(1) != 0) {
        return Err(format!(
            "raw capture: {} strips of {bytes} bytes for {w}x{h} RGBA",
            strips.len()
        ));
    }
    let pixels = strips
        .iter()
        .flat_map(|s| s.chunks_exact(4).flat_map(|px| [px[0], px[1], px[2]]))
        .collect();
    Ok(Rgb { pixels, w, h })
}

/// Luma of a frame that arrived as RGB (the ScreenCast road, `cast.rs`),
/// with the same weights as a decoded PNG's.
pub fn luma_from_rgb(rgb: &Rgb, origin: (i32, i32)) -> Luma {
    luma_of(&rgb.pixels, rgb.w, rgb.h, 3, origin)
}

fn luma_of(buf: &[u8], w: usize, h: usize, channels: usize, origin: (i32, i32)) -> Luma {
    let mut pixels = vec![0u8; w * h];
    for (out, px) in pixels.iter_mut().zip(buf.chunks_exact(channels)) {
        let (r, g, b) = (px[0] as u32, px[1] as u32, px[2] as u32);
        *out = ((r * 77 + g * 150 + b * 29) >> 8) as u8;
    }
    Luma {
        pixels,
        w,
        h,
        origin,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_join_into_the_frame_the_png_would_give() {
        // A 2x3 RGBA image, split 1 row + 2 rows, joins to the same RGB a
        // PNG of the whole image decodes to.
        let px: Vec<u8> = (0..2 * 3 * 4).map(|v| v as u8).collect();
        let (top, rest) = px.split_at(2 * 4);
        let joined = rgb_from_strips(&[top.to_vec(), rest.to_vec()], 2, 3).unwrap();
        let whole = decode_rgb(&rgba_png(2, 3, &px)).unwrap();
        assert_eq!((joined.w, joined.h), (2, 3));
        assert_eq!(joined.pixels, whole.pixels);
    }

    #[test]
    fn strips_that_do_not_make_the_frame_are_refused() {
        let row = vec![0u8; 2 * 4];
        // One row short.
        assert!(rgb_from_strips(&[row.clone(), row.clone()], 2, 3).is_err());
        // Right total, but a strip ends inside a row.
        assert!(rgb_from_strips(&[vec![0; 12], vec![0; 12]], 2, 3).is_err());
    }

    /// Encode a tiny RGBA PNG so the decoder can be tested without a
    /// compositor. `png` is already a dependency; using its encoder here
    /// costs nothing and keeps this test hermetic.
    fn rgba_png(w: u32, h: u32, px: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        {
            let mut enc = png::Encoder::new(std::io::Cursor::new(&mut out), w, h);
            enc.set_color(png::ColorType::Rgba);
            enc.set_depth(png::BitDepth::Eight);
            let mut writer = enc.write_header().expect("header");
            writer.write_image_data(px).expect("data");
        }
        out
    }

    #[test]
    fn decodes_to_luma_of_the_right_shape() {
        let px = vec![255u8; 4 * 4 * 4];
        let got = decode(&rgba_png(4, 4, &px), (0, 0)).expect("decodes");
        assert_eq!((got.w, got.h), (4, 4));
        assert_eq!(got.pixels.len(), 16);
        assert!(
            got.pixels.iter().all(|&p| p >= 254),
            "white should stay white"
        );
    }

    #[test]
    fn luma_weights_green_most() {
        // One pixel of each primary at full strength. Rec. 601 puts green
        // well above red and red above blue; a decoder that averaged the
        // channels would make these equal and nothing downstream would
        // notice until a green-on-grey theme stopped producing edges.
        let px = [255u8, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255];
        let got = decode(&rgba_png(3, 1, &px), (0, 0)).expect("decodes");
        let (r, g, b) = (got.pixels[0], got.pixels[1], got.pixels[2]);
        assert!(
            g > r && r > b,
            "expected green > red > blue, got {g} {r} {b}"
        );
    }

    #[test]
    fn rgb_drops_alpha_and_keeps_the_channels_in_order() {
        let px = [10u8, 20, 30, 0, 40, 50, 60, 255];
        let got = decode_rgb(&rgba_png(2, 1, &px)).expect("decodes");
        assert_eq!((got.w, got.h), (2, 1));
        assert_eq!(got.pixels, vec![10, 20, 30, 40, 50, 60]);
    }

    #[test]
    fn both_from_one_read_equal_each_decoded_alone() {
        let px = [10u8, 20, 30, 0, 40, 50, 60, 255, 200, 100, 0, 9, 1, 2, 3, 4];
        let png = rgba_png(2, 2, &px);
        let (luma, rgb) = decode_both(&png, (5, 7)).expect("decodes");
        let alone = decode(&png, (5, 7)).expect("decodes");
        assert_eq!(luma.pixels, alone.pixels);
        assert_eq!(
            (luma.w, luma.h, luma.origin),
            (alone.w, alone.h, alone.origin)
        );
        assert_eq!(rgb.pixels, decode_rgb(&png).expect("decodes").pixels);
        assert_eq!((rgb.w, rgb.h), (2, 2));
    }

    #[test]
    fn rgb_frames_weigh_like_png_frames() {
        let px = [10u8, 20, 30, 255, 200, 100, 0, 255];
        let png = rgba_png(2, 1, &px);
        let rgb = decode_rgb(&png).expect("decodes");
        let luma = luma_from_rgb(&rgb, (3, 4));
        assert_eq!(luma.pixels, decode(&png, (3, 4)).expect("decodes").pixels);
        assert_eq!(luma.origin, (3, 4));
    }

    #[test]
    fn bounds_are_in_screen_space() {
        let px = vec![0u8; 2 * 2 * 4];
        let got = decode(&rgba_png(2, 2, &px), (458, 293)).expect("decodes");
        assert_eq!(got.bounds(), Rect::new(458, 293, 2, 2));
    }

    #[test]
    fn refuses_something_that_is_not_a_png() {
        assert!(decode(b"not a png at all", (0, 0)).is_err());
    }
}
