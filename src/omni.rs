//! The trained detector — the `detector-only` trial.
//!
//! muvor's own model, in-process through [`owndet`] (plan.md §13.3 phase
//! 3.2). Until 2026-12-09 this was a socket to a Python helper, first
//! OmniParser's (AGPL, never linked) and then muvor's own.

use muvor_core::Rect;
use muvor_core::place::{BADGE_H, BADGE_W};

use crate::{frame, owndet};

/// The weakest box offered as a target. **Provisional**: chosen by eye on
/// the three screenshots of 2026-12-07 (most junk sat below it, most real
/// controls above), not tuned against a scorer.
pub const MIN_CONF: f32 = 0.25;

/// One box the model offered, in screen coordinates.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Found {
    pub rect: Rect,
    pub conf: f32,
}

/// The marker file that switches hints to the detector alone. The tree code
/// stays; it is skipped while this exists.
pub const MARKER: &str = "detector-only";

pub fn enabled() -> bool {
    std::env::var_os("HOME")
        .is_some_and(|h| enabled_at(&std::path::Path::new(&h).join(".local/state/muvor")))
}

pub fn enabled_at(dir: &std::path::Path) -> bool {
    dir.join(MARKER).exists()
}

/// The trained detector. Loading starts CUDA, which costs seconds, and a
/// daemon pays that once, when its session opens ([`Trained::warmed`]).
#[derive(Default)]
pub struct Trained {
    model: Option<owndet::Model>,
}

impl Trained {
    /// Loaded and run once now, when the detector is on: the first hint
    /// after a login otherwise paid ~700 ms for CUDA's start-up (12-14).
    /// A failure is said and left to the first hint, which retries the load
    /// and reports it where the user is looking.
    pub fn warmed() -> Self {
        let mut t = Self::default();
        if enabled() {
            let blank = frame::Rgb {
                pixels: vec![0; 1920 * 1080 * 3],
                w: 1920,
                h: 1080,
            };
            match t
                .model()
                .and_then(|m| m.detect(&blank).map(|_| m.provider.clone()))
            {
                Ok(provider) => println!("owndet: warmed, on {provider}"),
                Err(e) => println!("owndet: not warmed ({e}); the first hint will load it"),
            }
        }
        t
    }

    fn model(&mut self) -> Result<&mut owndet::Model, String> {
        match self.model {
            Some(ref mut m) => Ok(m),
            None => Ok(self.model.insert(owndet::Model::load(
                &owndet::dir().ok_or("owndet: HOME is not set")?,
            )?)),
        }
    }

    /// Every box in `rgb`, a frame whose top-left is at `origin` on screen
    /// and which holds `scale` image pixels per logical pixel.
    pub fn ask(
        &mut self,
        rgb: &frame::Rgb,
        origin: (i32, i32),
        scale: f64,
    ) -> Result<Vec<Found>, String> {
        let boxes = self.model()?.detect(rgb)?;
        Ok(found(&boxes, origin, scale))
    }
}

/// The model's boxes, from image pixels into screen coordinates.
pub fn found(boxes: &[owndet::ImageBox], origin: (i32, i32), scale: f64) -> Vec<Found> {
    let k = |v: i32| (f64::from(v) / scale).round() as i32;
    boxes
        .iter()
        .map(|&(x, y, w, h, conf)| Found {
            rect: Rect::new(origin.0 + k(x), origin.1 + k(y), k(w), k(h)),
            conf,
        })
        .collect()
}

/// The targets in one window: boxes at least `min_conf` sure, whose centre
/// is inside `area` and not under anything in `occupied`, and not crowded.
///
/// **Crowded** means the centre is less than one badge from a surer box's
/// centre. Two badges that close overlap, and a cluster of them reads as
/// overlay rather than as places to click (the user, 2026-12-10). On
/// coco4/val one badge dropped 6% of the boxes for 1.5 points of recall,
/// twice that cost 8 (a scratch measure, not a committed one).
pub fn items_in(found: &[Found], area: Rect, occupied: &[Rect], min_conf: f32) -> Vec<Rect> {
    let mut sure: Vec<&Found> = found
        .iter()
        .filter(|f| f.conf >= min_conf && f.rect.w > 0 && f.rect.h > 0)
        .filter(|f| {
            muvor_core::is_covered(f.rect.centre(), &[area])
                && !muvor_core::is_covered(f.rect.centre(), occupied)
        })
        .collect();
    sure.sort_by(|a, b| b.conf.total_cmp(&a.conf));
    let mut keep: Vec<&Found> = Vec::new();
    for f in sure {
        let (x, y) = f.rect.centre();
        let crowded = keep.iter().any(|k| {
            let (kx, ky) = k.rect.centre();
            (x - kx).abs() < BADGE_W && (y - ky).abs() < BADGE_H
        });
        if !crowded {
            keep.push(f);
        }
    }
    // The model's own order, which the callers had before this filter.
    found
        .iter()
        .filter(|f| keep.iter().any(|k| std::ptr::eq(*k, *f)))
        .map(|f| f.rect)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn found_moves_boxes_into_screen_space() {
        let got = found(
            &[(10, 20, 30, 40, 0.912), (0, 0, 5, 5, 0.05)],
            (100, 32),
            1.0,
        );
        assert_eq!(
            got,
            vec![
                Found {
                    rect: Rect::new(110, 52, 30, 40),
                    conf: 0.912
                },
                Found {
                    rect: Rect::new(100, 32, 5, 5),
                    conf: 0.05
                },
            ]
        );
    }

    #[test]
    fn found_divides_out_the_scale() {
        let got = found(&[(20, 40, 60, 80, 0.5)], (0, 0), 2.0);
        assert_eq!(got[0].rect, Rect::new(10, 20, 30, 40));
    }

    #[test]
    fn found_of_nothing_is_no_boxes() {
        assert_eq!(found(&[], (0, 0), 1.0), vec![]);
    }

    #[test]
    fn items_keep_only_sure_boxes_centred_in_the_free_window() {
        let f = |x, y, conf| Found {
            rect: Rect::new(x, y, 10, 10),
            conf,
        };
        let found = [
            f(10, 10, 0.9),  // kept
            f(30, 10, 0.1),  // too unsure
            f(500, 10, 0.9), // another window
            f(60, 60, 0.9),  // under a window on top
        ];
        let area = Rect::new(0, 0, 200, 200);
        let above = [Rect::new(50, 50, 40, 40)];
        assert_eq!(
            items_in(&found, area, &above, MIN_CONF),
            vec![Rect::new(10, 10, 10, 10)]
        );
    }

    #[test]
    fn the_confidence_asked_for_is_the_cut() {
        let found = [Found {
            rect: Rect::new(10, 10, 10, 10),
            conf: 0.4,
        }];
        let area = Rect::new(0, 0, 200, 200);
        assert_eq!(items_in(&found, area, &[], 0.4).len(), 1);
        assert_eq!(items_in(&found, area, &[], 0.5).len(), 0);
    }

    #[test]
    fn a_box_within_one_badge_of_a_surer_one_gets_no_label() {
        let f = |x, y, conf| Found {
            rect: Rect::new(x, y, 10, 10),
            conf,
        };
        let found = [
            f(10, 10, 0.5),                 // far from all: kept, still first
            f(200, 100, 0.9),               // the surest
            f(200 + BADGE_W - 1, 110, 0.4), // crowded by it
            f(200 + BADGE_W, 100, 0.6),     // one badge across: kept
            f(200, 100 + BADGE_H, 0.3),     // one badge down: kept
        ];
        let area = Rect::new(0, 0, 400, 400);
        assert_eq!(
            items_in(&found, area, &[], MIN_CONF),
            vec![
                Rect::new(10, 10, 10, 10),
                Rect::new(200, 100, 10, 10),
                Rect::new(200 + BADGE_W, 100, 10, 10),
                Rect::new(200, 100 + BADGE_H, 10, 10),
            ]
        );
    }

    #[test]
    fn marker_switches_the_trial_on() {
        let d = std::env::temp_dir().join(format!("muvor-omni-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        assert!(!enabled_at(&d));
        std::fs::write(d.join(MARKER), "").unwrap();
        assert!(enabled_at(&d));
        std::fs::remove_dir_all(&d).unwrap();
    }
}
