//! muvor's own detector, in-process (plan.md §13.3 phase 3.2).
//!
//! The ONNX graph `tools/detexport.py` writes: D-FINE-S and its
//! postprocessor, batch 1. ONNX Runtime is loaded at run time from
//! [`dir`]`/ort` (`tools/owndet-install.sh` puts it there), with the CUDA
//! provider or not at all — on the CPU one screen costs ~900 ms, and a hint
//! that slow is a broken hint, not a slower one.
//!
//! The input must be the one the model was scored on: Pillow's bilinear
//! resize of the RGB screen. [`resize`] is that resize, bit for bit, so the
//! held-out numbers measured in Python hold here.

use std::path::{Path, PathBuf};

use ort::execution_providers::CUDAExecutionProvider;
use ort::session::Session;
use ort::value::Tensor;

use crate::frame::Rgb;

/// Boxes under this are not returned at all (detpredict's FLOOR); the cut
/// that makes a box a target is `omni::MIN_CONF`, later.
const FLOOR: f64 = 0.01;
/// Two boxes overlapping more than this are one answer (detpredict's).
const OVERLAP: f64 = 0.5;

/// The tile pass answers for targets up to this longer side; the
/// whole-screen pass owns the rest (detpredict's SMALL).
const SMALL: i32 = 32;
/// Tile overlap, wider than [`SMALL`]: a target cut by one tile is whole in
/// the next (detpredict's SEAM).
const SEAM: usize = 64;
/// A box this close to an edge a tile shares is a cut-off part (EDGE).
const EDGE: i32 = 2;
/// A whole-screen box this sure has answered for what is under it (CLAIM).
const CLAIM: f32 = 0.25;
/// A box longer than this is a card or panel and claims nothing (CONTAINER).
const CONTAINER: i32 = 100;
/// A grey step this large between neighbours is an edge (STEP).
const STEP: i16 = 24;
/// A tile runs only when more than this share of its pixels are unclaimed
/// edges: on coco6/val it runs ~3 of 6 tiles and keeps 86% of the gain for
/// targets <= 16 px (.372 -> .558 found; plan.md "Gate").
const GATE: f64 = 0.025;

/// One box in image pixels: x, y, w, h, confidence.
pub type ImageBox = (i32, i32, i32, i32, f32);

/// Where the model and its runtime live.
pub fn dir() -> Option<PathBuf> {
    std::env::var_os("HOME").map(|h| Path::new(&h).join(".local/share/muvor/owndet"))
}

pub struct Model {
    session: Session,
    /// The input the graph was exported at: (w, h).
    size: (usize, usize),
}

impl Model {
    pub fn load(dir: &Path) -> Result<Self, String> {
        let lib = dir.join("ort/libonnxruntime.so.1.22.0");
        let e = |what: &str, err: ort::Error| format!("owndet: {what}: {err}");
        ort::init_from(lib.display().to_string())
            .commit()
            .map_err(|err| e(&format!("cannot load {}", lib.display()), err))?;
        let session = Session::builder()
            .and_then(|b| {
                b.with_execution_providers([CUDAExecutionProvider::default()
                    .build()
                    .error_on_failure()])
            })
            .and_then(|b| b.commit_from_file(dir.join("model.onnx")))
            .map_err(|err| {
                e(
                    "no CUDA session (is LD_LIBRARY_PATH set? `systemctl --user cat muvor-daemon`)",
                    err,
                )
            })?;
        let shape = session
            .inputs
            .first()
            .and_then(|i| i.input_type.tensor_shape().map(|s| s.to_vec()))
            .ok_or("owndet: the model has no image input")?;
        let [1, 3, h, w] = shape[..] else {
            return Err(format!(
                "owndet: image input is {shape:?}, want [1, 3, H, W]"
            ));
        };
        Ok(Self {
            session,
            size: (w as usize, h as usize),
        })
    }

    /// [`Model::detect`], plus the small boxes of the model run at the
    /// screen's own resolution over every tile that is busy but unclaimed.
    /// The model's input halves a 1920 px screen, so a 14 px radio reached
    /// it as 7 px (plan.md "Tile pass").
    pub fn detect_tiled(&mut self, rgb: &Rgb) -> Result<Vec<ImageBox>, String> {
        let mut found = self.detect(rgb)?;
        let open = unclaimed(edges(&grey(rgb), rgb.w), rgb.w, &found);
        for t in tiles(rgb.w, rgb.h, self.size) {
            if busy(&open, rgb.w, t) {
                let part = self.detect(&crop(rgb, t))?;
                found.extend(from_tile(&part, t, rgb.w, rgb.h));
            }
        }
        Ok(dedupe(found))
    }

    /// Every box the model returns at or above [`FLOOR`], deduplicated, in
    /// the image's pixels.
    pub fn detect(&mut self, rgb: &Rgb) -> Result<Vec<ImageBox>, String> {
        let (w, h) = self.size;
        let small = resize(rgb, w, h);
        let mut x = vec![0f32; 3 * w * h];
        for (i, px) in small.pixels.chunks_exact(3).enumerate() {
            for c in 0..3 {
                x[c * w * h + i] = f32::from(px[c]) / 255.0;
            }
        }
        let e = |err: ort::Error| format!("owndet: {err}");
        let images = Tensor::from_array(([1usize, 3, h, w], x)).map_err(e)?;
        let sizes =
            Tensor::from_array(([1usize, 2], vec![rgb.w as i64, rgb.h as i64])).map_err(e)?;
        let out = self
            .session
            .run(ort::inputs!["images" => images, "orig_target_sizes" => sizes])
            .map_err(e)?;
        let (_, boxes) = out["boxes"].try_extract_tensor::<f32>().map_err(e)?;
        let (_, scores) = out["scores"].try_extract_tensor::<f32>().map_err(e)?;
        let (_, labels) = out["labels"].try_extract_tensor::<i64>().map_err(e)?;
        Ok(to_boxes(boxes, scores, labels))
    }
}

/// A tile: x0, y0, x1, y1 in image pixels.
type Tile = (usize, usize, usize, usize);

/// Starts of tiles of `size` covering `0..length`, overlapping by at least [`SEAM`].
fn tile_starts(length: usize, size: usize) -> Vec<usize> {
    if length <= size {
        return vec![0];
    }
    let n = (length - SEAM).div_ceil(size - SEAM);
    let last = (length - size) as f64;
    (0..n)
        .map(|i| (i as f64 * last / (n - 1) as f64).round_ties_even() as usize)
        .collect()
}

/// Tiles of the model's input `size` (w, h) covering a `w` x `h` image.
fn tiles(w: usize, h: usize, (tw, th): (usize, usize)) -> Vec<Tile> {
    let xs = tile_starts(w, tw);
    tile_starts(h, th)
        .into_iter()
        .flat_map(|y| {
            xs.iter()
                .map(move |&x| (x, y, (x + tw).min(w), (y + th).min(h)))
        })
        .collect()
}

/// A tile's boxes in image pixels: only the small ones, and none touching an
/// edge the tile shares with a neighbour, whose target is cut.
fn from_tile(boxes: &[ImageBox], (x0, y0, x1, y1): Tile, w: usize, h: usize) -> Vec<ImageBox> {
    let (tw, th) = ((x1 - x0) as i32, (y1 - y0) as i32);
    boxes
        .iter()
        .filter(|&&(bx, by, bw, bh, _)| {
            bw.max(bh) <= SMALL
                && !(x0 > 0 && bx <= EDGE)
                && !(y0 > 0 && by <= EDGE)
                && !(x1 < w && bx + bw >= tw - EDGE)
                && !(y1 < h && by + bh >= th - EDGE)
        })
        .map(|&(bx, by, bw, bh, c)| (bx + x0 as i32, by + y0 as i32, bw, bh, c))
        .collect()
}

/// Pillow's `convert("L")`: ITU-R 601-2 luma in its 16-bit fixed point.
fn grey(rgb: &Rgb) -> Vec<u8> {
    rgb.pixels
        .chunks_exact(3)
        .map(|p| {
            ((u32::from(p[0]) * 19595 + u32::from(p[1]) * 38470 + u32::from(p[2]) * 7471 + 0x8000)
                >> 16) as u8
        })
        .collect()
}

/// Edge map of a grey image `w` wide: a step of [`STEP`] to the right or below.
fn edges(grey: &[u8], w: usize) -> Vec<bool> {
    let g = |i: usize| i16::from(grey[i]);
    let step = |i: usize, j: usize| (g(j) - g(i)).abs() >= STEP;
    (0..grey.len())
        .map(|i| (i % w + 1 < w && step(i, i + 1)) || (i + w < grey.len() && step(i, i + w)))
        .collect()
}

/// `edge` with every pixel under a sure, non-container box cleared.
fn unclaimed(mut edge: Vec<bool>, w: usize, boxes: &[ImageBox]) -> Vec<bool> {
    let h = edge.len() / w;
    let clamp = |v: i32, hi: usize| (v.max(0) as usize).min(hi);
    for &(x, y, bw, bh, c) in boxes {
        if c >= CLAIM && bw.max(bh) <= CONTAINER {
            for row in clamp(y, h)..clamp(y + bh, h) {
                edge[row * w + clamp(x, w)..row * w + clamp(x + bw, w)].fill(false);
            }
        }
    }
    edge
}

/// Whether more than [`GATE`] of a tile's pixels are unclaimed edges.
fn busy(open: &[bool], w: usize, (x0, y0, x1, y1): Tile) -> bool {
    let n: usize = (y0..y1)
        .map(|r| open[r * w + x0..r * w + x1].iter().filter(|&&e| e).count())
        .sum();
    n as f64 > GATE * ((x1 - x0) * (y1 - y0)) as f64
}

/// The part of `rgb` under a tile.
fn crop(rgb: &Rgb, (x0, y0, x1, y1): Tile) -> Rgb {
    let mut pixels = Vec::with_capacity((x1 - x0) * (y1 - y0) * 3);
    for r in y0..y1 {
        pixels.extend_from_slice(&rgb.pixels[(r * rgb.w + x0) * 3..(r * rgb.w + x1) * 3]);
    }
    Rgb {
        pixels,
        w: x1 - x0,
        h: y1 - y0,
    }
}

/// Pillow's `resize(..., BILINEAR)` on an RGB image, exactly: the same
/// coefficients, the same 22-bit fixed point, horizontal pass first, each
/// pass rounded to 8 bits.
pub fn resize(src: &Rgb, w: usize, h: usize) -> Rgb {
    let wide = if w == src.w {
        Rgb {
            pixels: src.pixels.clone(),
            w: src.w,
            h: src.h,
        }
    } else {
        let (bounds, k) = coeffs(src.w, w);
        let mut pixels = vec![0u8; w * src.h * 3];
        for y in 0..src.h {
            let row = &src.pixels[y * src.w * 3..(y + 1) * src.w * 3];
            for (x, &(lo, n)) in bounds.iter().enumerate() {
                let kk = &k[x];
                for c in 0..3 {
                    let s = (0..n).map(|i| i64::from(row[(lo + i) * 3 + c]) * kk[i]);
                    pixels[(y * w + x) * 3 + c] = clip8(s.sum());
                }
            }
        }
        Rgb {
            pixels,
            w,
            h: src.h,
        }
    };
    if h == wide.h {
        return wide;
    }
    let (bounds, k) = coeffs(wide.h, h);
    let mut pixels = vec![0u8; w * h * 3];
    for (y, &(lo, n)) in bounds.iter().enumerate() {
        let kk = &k[y];
        for x in 0..w * 3 {
            let s = (0..n).map(|i| i64::from(wide.pixels[(lo + i) * w * 3 + x]) * kk[i]);
            pixels[y * w * 3 + x] = clip8(s.sum());
        }
    }
    Rgb { pixels, w, h }
}

const PRECISION_BITS: u32 = 32 - 8 - 2;

fn clip8(sum: i64) -> u8 {
    ((sum + (1 << (PRECISION_BITS - 1))) >> PRECISION_BITS).clamp(0, 255) as u8
}

/// Pillow's `precompute_coeffs` for the triangle filter, then its
/// `normalize_coeffs_8bpc`: per output pixel, the first source pixel, how
/// many, and their fixed-point weights.
fn coeffs(inp: usize, out: usize) -> (Vec<(usize, usize)>, Vec<Vec<i64>>) {
    let scale = inp as f64 / out as f64;
    let filterscale = scale.max(1.0);
    let support = filterscale;
    let mut bounds = Vec::with_capacity(out);
    let mut all = Vec::with_capacity(out);
    for xx in 0..out {
        let center = (xx as f64 + 0.5) * scale;
        let xmin = ((center - support + 0.5) as i64).max(0) as usize;
        let xmax = ((center + support + 0.5) as i64).min(inp as i64) as usize - xmin;
        let k: Vec<f64> = (0..xmax)
            .map(|x| {
                let t = ((x + xmin) as f64 - center + 0.5) / filterscale;
                (1.0 - t.abs()).max(0.0)
            })
            .collect();
        let ww: f64 = k.iter().sum();
        let one = f64::from(1u32 << PRECISION_BITS);
        all.push(
            k.iter()
                .map(|&v| {
                    let v = if ww != 0.0 { v / ww } else { v };
                    if v < 0.0 {
                        (-0.5 + v * one).trunc() as i64
                    } else {
                        (0.5 + v * one).trunc() as i64
                    }
                })
                .collect(),
        );
        bounds.push((xmin, xmax));
    }
    (bounds, all)
}

/// The class of text no click is meant for (plan.md §13.7 A4).
const TEXT: i64 = 1;

/// The model's corners, scores and labels -> deduplicated target boxes in
/// whole pixels, rounded as Python's `round` does (half to even), so this
/// matches `tools/detpredict.py`'s `to_boxes` box for box.
///
/// The postprocessor ranks every (query, class) pair, so one query's box can
/// come back as a target and as text at identical corners: it is a target
/// only if its target score beats its text score. A one-class model labels
/// everything 0 and keeps everything.
pub fn to_boxes(xyxy: &[f32], scores: &[f32], labels: &[i64]) -> Vec<ImageBox> {
    let r = |v: f32| f64::from(v).round_ties_even() as i32;
    let found = || xyxy.chunks_exact(4).zip(scores).zip(labels);
    let text = |b: &[f32]| {
        found()
            .filter(|&((t, _), &k)| k == TEXT && t == b)
            .map(|((_, &s), _)| s)
            .fold(0f32, f32::max)
    };
    let found = found()
        .filter(|&((b, &s), &k)| k != TEXT && s > text(b))
        .map(|(bs, _)| bs)
        .filter(|&(_, &s)| f64::from(s) >= FLOOR)
        .map(|(b, &s)| {
            let (x, y) = (r(b[0]), r(b[1]));
            (x, y, r(b[2]) - x, r(b[3]) - y, s)
        })
        .collect();
    dedupe(found)
}

/// Keep the surest of boxes that would click the same thing: a box goes if
/// a surer one overlaps it by IoU > [`OVERLAP`], or if each would click the
/// other — two boxes that land the same click are one label to the user.
pub fn dedupe(mut boxes: Vec<ImageBox>) -> Vec<ImageBox> {
    boxes.sort_by(|a, b| b.4.total_cmp(&a.4));
    let mut keep: Vec<ImageBox> = Vec::new();
    for b in boxes {
        if !keep
            .iter()
            .any(|k| iou(b, *k) > OVERLAP || (clicks(b, *k) && clicks(*k, b)))
        {
            keep.push(b);
        }
    }
    keep
}

fn iou(a: ImageBox, b: ImageBox) -> f64 {
    let w = (a.0 + a.2).min(b.0 + b.2) - a.0.max(b.0);
    let h = (a.1 + a.3).min(b.1 + b.3) - a.1.max(b.1);
    if w <= 0 || h <= 0 {
        return 0.0;
    }
    let inter = f64::from(w * h);
    inter / (f64::from(a.2 * a.3) + f64::from(b.2 * b.3) - inter)
}

/// `pred`'s centre is on `target` and `target`'s on `pred` (detscore's rule).
fn clicks(pred: ImageBox, target: ImageBox) -> bool {
    let centre = |b: ImageBox| {
        (
            f64::from(b.0) + f64::from(b.2) / 2.0,
            f64::from(b.1) + f64::from(b.3) / 2.0,
        )
    };
    let holds = |b: ImageBox, (x, y): (f64, f64)| {
        f64::from(b.0) <= x
            && x < f64::from(b.0 + b.2)
            && f64::from(b.1) <= y
            && y < f64::from(b.1 + b.3)
    };
    holds(pred, centre(target)) && holds(target, centre(pred))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The pattern the Pillow fixtures were made from.
    fn pattern(w: usize, h: usize) -> Rgb {
        let mut pixels = Vec::with_capacity(w * h * 3);
        for y in 0..h {
            for x in 0..w {
                pixels.push(((x * 7 + y * 13) % 256) as u8);
                pixels.push(((x * x + 3 * y) % 256) as u8);
                pixels.push(((x * y * 5 + 11) % 256) as u8);
            }
        }
        Rgb { pixels, w, h }
    }

    /// FNV-1a of the bytes: the fixtures are Pillow 13.0's output for
    /// [`pattern`], kept as digests because no image is committed (CLAUDE.md:
    /// pixels are never retained; tools/security-check.sh). Regenerate with
    /// `Image.new("RGB",(w,h))` + putdata(pattern) + `.resize(..., BILINEAR)`.
    fn fnv(bytes: &[u8]) -> u64 {
        bytes.iter().fold(0xcbf2_9ce4_8422_2325, |h, &b| {
            (h ^ u64::from(b)).wrapping_mul(0x0100_0000_01b3)
        })
    }

    #[test]
    fn resize_down_is_pillows_byte_for_byte() {
        let got = resize(&pattern(50, 30), 17, 11).pixels;
        assert_eq!((got.len(), fnv(&got)), (561, 0xa8ff_c4da_dd42_8298));
    }

    #[test]
    fn resize_up_is_pillows_byte_for_byte() {
        let got = resize(&pattern(7, 5), 13, 9).pixels;
        assert_eq!((got.len(), fnv(&got)), (351, 0x49f9_85f1_4742_ee25));
    }

    const BUTTON: ImageBox = (100, 100, 40, 20, 0.9);

    #[test]
    fn tiles_match_detpredict() {
        // test_detpredict.py's grid, so the two passes run the same tiles.
        assert_eq!(
            tiles(1920, 1048, (960, 960)),
            vec![
                (0, 0, 960, 960),
                (480, 0, 1440, 960),
                (960, 0, 1920, 960),
                (0, 88, 960, 1048),
                (480, 88, 1440, 1048),
                (960, 88, 1920, 1048)
            ]
        );
        assert_eq!(tiles(800, 600, (960, 960)), vec![(0, 0, 800, 600)]);
    }

    #[test]
    fn a_tile_gives_only_whole_small_boxes() {
        let mid = (480, 88, 1440, 1048);
        let got = from_tile(
            &[
                (100, 100, 14, 14, 0.4),
                (10, 10, SMALL + 1, 20, 0.9),
                (0, 300, 14, 14, 0.5),
                (950, 300, 10, 14, 0.5),
                (100, 100, SMALL, 10, 0.5),
            ],
            mid,
            1920,
            1048,
        );
        assert_eq!(
            got,
            vec![(580, 188, 14, 14, 0.4), (580, 188, SMALL, 10, 0.5)]
        );
        // At the image's own border nothing is cut.
        let corner = (0, 0, 960, 960);
        assert_eq!(
            from_tile(&[(0, 0, 14, 14, 0.5)], corner, 1920, 1048),
            vec![(0, 0, 14, 14, 0.5)]
        );
    }

    #[test]
    fn the_gate_runs_a_tile_only_over_unclaimed_edges() {
        // Dark vertical stripes, 2 px every 4, over an 80 px square in the right
        // half of a flat grey 200 x 100 image: busy enough to pass the gate.
        let (w, h) = (200, 100);
        let mut rgb = Rgb {
            pixels: vec![200; w * h * 3],
            w,
            h,
        };
        for y in 10..90 {
            for x in (110..190).filter(|x| x % 4 < 2) {
                rgb.pixels[(y * w + x) * 3..(y * w + x) * 3 + 3].fill(40);
            }
        }
        let e = edges(&grey(&rgb), w);
        let (left, right) = ((0, 0, 100, 100), (100, 0, 200, 100));
        assert!(busy(&e, w, right) && !busy(&e, w, left));
        // A sure small box claims it; an unsure one or a container does not.
        let open_right = |b: ImageBox| busy(&unclaimed(e.clone(), w, &[b]), w, right);
        assert!(!open_right((108, 8, 84, 84, 0.9)));
        assert!(open_right((108, 8, 84, 84, 0.1)));
        assert!(open_right((99, 0, 101, 100, 0.9)));
    }

    #[test]
    fn grey_is_pillows_luma() {
        // Pillow: Image.new("RGB", (1, 1), c).convert("L").getpixel((0, 0)).
        let one = |c: [u8; 3]| {
            grey(&Rgb {
                pixels: c.to_vec(),
                w: 1,
                h: 1,
            })[0]
        };
        assert_eq!(one([255, 0, 0]), 76);
        assert_eq!(one([0, 255, 0]), 150);
        assert_eq!(one([0, 0, 255]), 29);
        assert_eq!(one([12, 200, 77]), 130);
    }

    #[test]
    fn crop_takes_the_tile_rows() {
        let rgb = Rgb {
            pixels: (0..4 * 3 * 3).map(|v| v as u8).collect(),
            w: 4,
            h: 3,
        };
        let c = crop(&rgb, (1, 1, 3, 3));
        assert_eq!((c.w, c.h), (2, 2));
        assert_eq!(
            c.pixels,
            vec![15, 16, 17, 18, 19, 20, 27, 28, 29, 30, 31, 32]
        );
    }

    #[test]
    fn dedupe_keeps_one_label_per_click() {
        // A near-copy of a surer box goes, whichever order they arrive in.
        assert_eq!(dedupe(vec![(102, 101, 40, 20, 0.6), BUTTON]), vec![BUTTON]);
        // Low IoU, but each would click the other: still one label.
        assert_eq!(dedupe(vec![BUTTON, (95, 95, 70, 30, 0.5)]), vec![BUTTON]);
        // A card around a button is another target, not a copy.
        let card = (60, 60, 400, 300, 0.5);
        assert_eq!(dedupe(vec![BUTTON, card]), vec![BUTTON, card]);
        // Two neighbours in a row both stay.
        let right = (150, 100, 40, 20, 0.8);
        assert_eq!(dedupe(vec![BUTTON, right]), vec![BUTTON, right]);
    }

    #[test]
    fn to_boxes_rounds_like_python_and_drops_the_floor() {
        let got = to_boxes(
            &[
                100.4, 100.6, 140.4, 120.6, 101.0, 101.0, 141.0, 121.0, 0.0, 0.0, 5.0, 5.0,
            ],
            &[0.9, 0.6, 0.005],
            &[0, 0, 0],
        );
        assert_eq!(got, vec![(100, 101, 40, 20, 0.9)]);
        // Half to even, as Python's round: 100.5 -> 100, 101.5 -> 102.
        let got = to_boxes(&[100.5, 101.5, 140.5, 121.5], &[0.9], &[0]);
        assert_eq!(got, vec![(100, 102, 40, 20, 0.9)]);
    }

    #[test]
    fn a_box_is_a_target_only_where_its_target_score_beats_text() {
        // detpredict's test, case for case: a heading called text first
        // goes, a link called target first stays at its target score, a
        // box only ever named text is never a target.
        let (heading, link, para) = (
            [10.0, 10.0, 200.0, 40.0],
            [10.0, 60.0, 80.0, 76.0],
            [10.0, 90.0, 300.0, 106.0],
        );
        let xyxy = [heading, heading, link, link, para].concat();
        let got = to_boxes(&xyxy, &[0.8, 0.5, 0.7, 0.2, 0.9], &[1, 0, 0, 1, 1]);
        assert_eq!(got, vec![(10, 60, 70, 16, 0.7)]);
    }
}
