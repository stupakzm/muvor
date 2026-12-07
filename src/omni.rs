//! The trained detector, through `tools/omnid.py` — the `detector-only` trial.
//!
//! A stopgap: OmniParser v2's icon detector is AGPL and runs in Python, so it
//! is reached over a local socket and never linked or shipped. muvor's own
//! licence-free model replaces it in-process (plan.md, 2026-12-07).

use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::time::Duration;

use muvor_core::Rect;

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

/// Ask omnid for every box in `png`, a frame whose top-left is at `origin`
/// on screen and which holds `scale` image pixels per logical pixel.
pub fn ask(png: &[u8], origin: (i32, i32), scale: f64) -> Result<Vec<Found>, String> {
    let path = std::path::Path::new(
        &std::env::var_os("XDG_RUNTIME_DIR").ok_or("omni: XDG_RUNTIME_DIR is not set")?,
    )
    .join("muvor-omni.sock");
    let mut s = UnixStream::connect(&path).map_err(|e| {
        format!(
            "omni: cannot reach {} ({e}) — is muvor-omni.service running? \
             `systemctl --user status muvor-omni`",
            path.display()
        )
    })?;
    // A cold GPU answers in seconds; a hung helper must not hang the hint.
    s.set_read_timeout(Some(Duration::from_secs(5)))
        .map_err(|e| format!("omni: {e}"))?;
    let len = u32::try_from(png.len()).map_err(|_| "omni: frame too large")?;
    s.write_all(&len.to_be_bytes())
        .and_then(|()| s.write_all(png))
        .map_err(|e| format!("omni: send: {e}"))?;
    let mut n = [0u8; 4];
    s.read_exact(&mut n)
        .map_err(|e| format!("omni: reply: {e}"))?;
    let mut body = vec![0u8; u32::from_be_bytes(n) as usize];
    s.read_exact(&mut body)
        .map_err(|e| format!("omni: reply: {e}"))?;
    parse(
        std::str::from_utf8(&body).map_err(|e| format!("omni: reply: {e}"))?,
        origin,
        scale,
    )
}

/// omnid's reply: one `x y w h conf` line per box, in image pixels.
pub fn parse(text: &str, origin: (i32, i32), scale: f64) -> Result<Vec<Found>, String> {
    if let Some(e) = text.strip_prefix("error ") {
        return Err(format!("omni: helper failed: {}", e.trim_end()));
    }
    let k = |v: f64| (v / scale).round() as i32;
    text.lines()
        .map(|line| {
            let f: Vec<f64> = line
                .split_whitespace()
                .map(str::parse)
                .collect::<Result<_, _>>()
                .map_err(|e| format!("omni: bad line {line:?}: {e}"))?;
            let [x, y, w, h, c] = f[..] else {
                return Err(format!("omni: bad line {line:?}: want 5 fields"));
            };
            Ok(Found {
                rect: Rect::new(origin.0 + k(x), origin.1 + k(y), k(w), k(h)),
                conf: c as f32,
            })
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
    fn parse_reads_boxes_into_screen_space() {
        let got = parse("10 20 30 40 0.912\n0 0 5 5 0.050\n", (100, 32), 1.0).unwrap();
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
    fn parse_divides_out_the_scale() {
        let got = parse("20 40 60 80 0.5\n", (0, 0), 2.0).unwrap();
        assert_eq!(got[0].rect, Rect::new(10, 20, 30, 40));
    }

    #[test]
    fn parse_surfaces_the_helpers_error() {
        let e = parse("error ValueError: bad png\n", (0, 0), 1.0).unwrap_err();
        assert!(e.contains("ValueError: bad png"), "{e}");
    }

    #[test]
    fn parse_refuses_a_short_line() {
        assert!(parse("1 2 3\n", (0, 0), 1.0).is_err());
    }

    #[test]
    fn parse_of_nothing_is_no_boxes() {
        assert_eq!(parse("", (0, 0), 1.0).unwrap(), vec![]);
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
