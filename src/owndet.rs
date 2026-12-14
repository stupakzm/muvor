//! muvor's own detector, in-process (plan.md §13.3 phase 3.2).
//!
//! The ONNX graph `tools/detexport.py` writes: D-FINE-S and its
//! postprocessor, batch 1. ONNX Runtime is loaded at run time from
//! [`dir`]`/ort` (`tools/owndet-install.sh` puts it there), on the CUDA
//! provider when it loads and on every CPU core when it does not. The CPU is
//! the slow road, kept so a machine without NVIDIA still gets a detector:
//! 377 ms a 1080p screen on 12 threads against CUDA's ~26, with the same
//! boxes to within a pixel (plan.md 2026-12-14 "CPU fallback").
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

/// One box in image pixels: x, y, w, h, confidence.
pub type ImageBox = (i32, i32, i32, i32, f32);

/// Where the model and its runtime live.
pub fn dir() -> Option<PathBuf> {
    std::env::var_os("HOME").map(|h| Path::new(&h).join(".local/share/muvor/owndet"))
}

pub struct Model {
    session: Session,
    /// Where it runs, for the logs: "CUDA" or "CPU, N threads".
    pub provider: String,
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
        let model = dir.join("model.onnx");
        let cuda = Session::builder()
            .and_then(|b| {
                b.with_execution_providers([CUDAExecutionProvider::default()
                    .build()
                    .error_on_failure()])
            })
            .and_then(|b| b.commit_from_file(&model));
        let (session, provider) = match cuda {
            Ok(s) => (s, "CUDA".to_owned()),
            Err(no_cuda) => {
                let threads = std::thread::available_parallelism().map_or(1, usize::from);
                let cpu = Session::builder()
                    .and_then(|b| b.with_intra_threads(threads))
                    .and_then(|b| b.commit_from_file(&model))
                    .map_err(|err| {
                        e(
                            &format!(
                                "no CUDA session ({no_cuda}; is LD_LIBRARY_PATH set? \
                                 `systemctl --user cat muvor-daemon`) and no CPU one"
                            ),
                            err,
                        )
                    })?;
                (cpu, format!("CPU, {threads} threads"))
            }
        };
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
            provider,
            size: (w as usize, h as usize),
        })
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

/// Pillow's `resize(..., BILINEAR)` on an RGB image, exactly: the same
/// coefficients, the same 22-bit fixed point, horizontal pass first, each
/// pass rounded to 8 bits. Rows are spread over the cores: on one, a 1080p
/// screen took 17 ms of the hint's 42 ms model step (plan.md 2026-12-14).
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
        by_rows(&mut pixels, w * 3, |y, out| {
            let row = &src.pixels[y * src.w * 3..(y + 1) * src.w * 3];
            for (x, (&(lo, n), kk)) in bounds.iter().zip(&k).enumerate() {
                let mut sum = [0i64; 3];
                for (px, &kv) in row[lo * 3..(lo + n) * 3].chunks_exact(3).zip(kk) {
                    for c in 0..3 {
                        sum[c] += i64::from(px[c]) * kv;
                    }
                }
                for c in 0..3 {
                    out[x * 3 + c] = clip8(sum[c]);
                }
            }
        });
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
    let stride = w * 3;
    let mut pixels = vec![0u8; stride * h];
    by_rows(&mut pixels, stride, |y, out| {
        let (lo, n) = bounds[y];
        let mut sum = vec![0i64; stride];
        for (i, &kv) in k[y].iter().enumerate().take(n) {
            let row = &wide.pixels[(lo + i) * stride..(lo + i + 1) * stride];
            for (s, &p) in sum.iter_mut().zip(row) {
                *s += i64::from(p) * kv;
            }
        }
        for (o, &s) in out.iter_mut().zip(&sum) {
            *o = clip8(s);
        }
    });
    Rgb { pixels, w, h }
}

/// `f(row index, row)` for every `row_len`-byte row of `out`, the rows split
/// into one contiguous run per core.
fn by_rows(out: &mut [u8], row_len: usize, f: impl Fn(usize, &mut [u8]) + Sync) {
    let rows = out.len() / row_len;
    let cores = std::thread::available_parallelism().map_or(1, usize::from);
    let per = rows.div_ceil(cores.min(rows).max(1)).max(1);
    std::thread::scope(|s| {
        for (run, chunk) in out.chunks_mut(per * row_len).enumerate() {
            let f = &f;
            s.spawn(move || {
                for (r, row) in chunk.chunks_mut(row_len).enumerate() {
                    f(run * per + r, row);
                }
            });
        }
    });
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
