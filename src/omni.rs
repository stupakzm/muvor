//! The trained detector — the `detector-only` trial.
//!
//! muvor's own model, in-process through [`owndet`] (plan.md §13.3 phase
//! 3.2). Until 2026-12-09 this was a socket to a Python helper, first
//! OmniParser's (AGPL, never linked) and then muvor's own.

use muvor_core::Rect;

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

/// The trained detector, loaded the first time a hint needs it: loading
/// starts CUDA, which costs seconds, and a daemon pays that once.
#[derive(Default)]
pub struct Trained {
    model: Option<owndet::Model>,
}

impl Trained {
    /// Every box in `png`, a frame whose top-left is at `origin` on screen
    /// and which holds `scale` image pixels per logical pixel.
    pub fn ask(
        &mut self,
        png: &[u8],
        origin: (i32, i32),
        scale: f64,
    ) -> Result<Vec<Found>, String> {
        let model = match &mut self.model {
            Some(m) => m,
            None => self.model.insert(owndet::Model::load(
                &owndet::dir().ok_or("owndet: HOME is not set")?,
            )?),
        };
        let boxes = model.detect(&frame::decode_rgb(png)?)?;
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

/// The targets in one window: boxes at least [`MIN_CONF`] sure, whose centre
/// is inside `area` and not under anything in `occupied`.
pub fn items_in(found: &[Found], area: Rect, occupied: &[Rect]) -> Vec<Rect> {
    found
        .iter()
        .filter(|f| f.conf >= MIN_CONF && f.rect.w > 0 && f.rect.h > 0)
        .map(|f| f.rect)
        .filter(|r| {
            muvor_core::is_covered(r.centre(), &[area])
                && !muvor_core::is_covered(r.centre(), occupied)
        })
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
            items_in(&found, area, &above),
            vec![Rect::new(10, 10, 10, 10)]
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
