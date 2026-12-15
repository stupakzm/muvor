//! How far a GTK4 application's positions are from where it drew.
//!
//! GTK answers `GetExtents(Window)` by adding up every ancestor's own
//! bounds (`gtkatspiutils.c`), and since 4.15 the sum is wrong twice (4.15.0
//! to 4.22.0 and `main` read on 2026-12-15):
//!
//! - bounds are the *border* box, but a child is placed in its parent's
//!   *content* box, so each ancestor's padding and border is lost and the
//!   target reads too far up and left;
//! - a `GtkStack` page is an object of its own that answers with its child's
//!   bounds, so that child's offset is added twice and everything inside
//!   reads too far down and right.
//!
//! `GetAccessibleAtPoint` uses the same sums, so §4.5's hit-test agrees with
//! the wrong position: on a small target that is a wrong click, not a
//! refusal. In 12 programs, 221 of 414 controls were off by 6 px or more.
//!
//! The page is recognised exactly. Padding is not in AT-SPI at all and is
//! *estimated* from the gap children leave, so a target keeps only the part
//! of its rectangle that is inside both the estimate and the raw answer
//! ([`Drift::apply`]): a click there lands whichever of the two is right.

use std::collections::{HashMap, HashSet};

use atspi::State;

use crate::mirror::{AppTree, DEPTH_LIMIT};
use crate::target::WindowRect;

/// Does this toolkit, by AT-SPI's name and version for it, have the fault?
/// Up to 4.14 GTK summed content corners, and repairing that moved 24 of 68
/// controls off their centres on Ubuntu 24.04.
pub(crate) fn drifts(toolkit: &str, version: &str) -> bool {
    let mut parts = version.split('.').map(str::parse::<u32>);
    let (Some(Ok(major)), Some(Ok(minor))) = (parts.next(), parts.next()) else {
        return false;
    };
    toolkit == "GTK" && major == 4 && minor >= 15
}

/// A wider gap is free space after the last child rather than padding.
const MAX_GAP: i32 = 48;

/// An overlap thinner than this is inside both rectangles only on paper.
const MIN_OVERLAP: i32 = 4;

/// Reported position minus drawn position.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub(crate) struct Drift {
    /// From stack pages. Certain.
    page: (i32, i32),
    /// From lost padding. An estimate.
    padding: (i32, i32),
}

impl Drift {
    /// The rectangle to label and click, and how far GTK's own coordinates
    /// are from it.
    pub(crate) fn apply(self, reported: WindowRect) -> (WindowRect, (i32, i32)) {
        let by = (self.page.0 + self.padding.0, self.page.1 + self.padding.1);
        let sure = shifted(reported, self.page);
        let guess = shifted(reported, by);
        let x = sure.x.max(guess.x);
        let y = sure.y.max(guess.y);
        let w = (sure.x + sure.w).min(guess.x + guess.w) - x;
        let h = (sure.y + sure.h).min(guess.y + guess.h) - y;
        let bounds = if w >= MIN_OVERLAP && h >= MIN_OVERLAP {
            WindowRect::new(x, y, w, h)
        } else {
            guess
        };
        (bounds, by)
    }
}

fn shifted(r: WindowRect, by: (i32, i32)) -> WindowRect {
    WindowRect::new(r.x.saturating_sub(by.0), r.y.saturating_sub(by.1), r.w, r.h)
}

/// The part of a tree the candidates' positions were summed over: their
/// ancestors up to the frame, and every showing child of each.
#[derive(Debug, Default)]
pub(crate) struct Kin {
    parent: HashMap<String, String>,
    children: HashMap<String, Vec<String>>,
}

impl Kin {
    pub(crate) fn of<'a>(
        tree: &AppTree,
        frame: &str,
        candidates: impl Iterator<Item = &'a str>,
    ) -> Self {
        let mut kin = Self::default();
        for path in candidates {
            let mut cur = path;
            for _ in 0..DEPTH_LIMIT {
                if cur == frame || kin.parent.contains_key(cur) {
                    break;
                }
                let Some(node) = tree.get(cur) else { break };
                kin.parent.insert(cur.to_owned(), node.parent.clone());
                cur = &node.parent;
            }
        }
        let parents: HashSet<&String> = kin.parent.values().collect();
        for (path, node) in tree.iter() {
            if node.has_component
                && node.states.contains(State::Showing)
                && parents.contains(&node.parent)
            {
                kin.children
                    .entry(node.parent.clone())
                    .or_default()
                    .push(path.to_owned());
            }
        }
        kin
    }

    /// Every node whose rectangle [`Self::drift`] may read.
    pub(crate) fn paths(&self) -> Vec<&str> {
        let mut all: HashSet<&str> = self.children.keys().map(String::as_str).collect();
        all.extend(self.children.values().flatten().map(String::as_str));
        all.into_iter().collect()
    }

    /// `rects` are raw `Window` extents by path. A missing one adds nothing.
    pub(crate) fn drift(&self, path: &str, rects: &HashMap<String, WindowRect>) -> Drift {
        let mut d = Drift::default();
        let mut cur = path;
        for _ in 0..DEPTH_LIMIT {
            let Some(parent) = self.parent.get(cur) else {
                break;
            };
            if let Some(off) = self.page_offset(cur, parent, rects) {
                d.page.0 += off.0;
                d.page.1 += off.1;
            } else {
                let pad = self.padding(parent, rects);
                d.padding.0 -= pad.0;
                d.padding.1 -= pad.1;
            }
            cur = parent;
        }
        d
    }

    /// The offset `page` repeats from `child`, if it is a stack page: an only
    /// child, as big as its parent and yet not at its corner. No widget can
    /// be laid out like that inside another.
    fn page_offset(
        &self,
        child: &str,
        page: &str,
        rects: &HashMap<String, WindowRect>,
    ) -> Option<(i32, i32)> {
        if self.children.get(page)?.len() != 1 {
            return None;
        }
        let (c, p) = (rects.get(child)?, rects.get(page)?);
        let stack = rects.get(self.parent.get(page)?)?;
        let off = (c.x - p.x, c.y - p.y);
        let same = (c.w, c.h) == (p.w, p.h) && off == (p.x - stack.x, p.y - stack.y);
        (same && off != (0, 0)).then_some(off)
    }

    /// Children that start exactly at the parent's corner and stop short of
    /// its far edge: with no padding they would be off-centre by that gap, so
    /// half of it is the padding. An axis with more free space than
    /// [`MAX_GAP`] says nothing by itself and takes the other axis's value.
    fn padding(&self, parent: &str, rects: &HashMap<String, WindowRect>) -> (i32, i32) {
        let Some(p) = rects.get(parent) else {
            return (0, 0);
        };
        let kids: Vec<&WindowRect> = self
            .children
            .get(parent)
            .into_iter()
            .flatten()
            .filter_map(|c| rects.get(c))
            .filter(|r| r.w > 0 && r.h > 0)
            .collect();
        if kids.is_empty() {
            return (0, 0);
        }
        let gap = |start: fn(&WindowRect) -> i32, size: fn(&WindowRect) -> i32| {
            let first = kids.iter().map(|r| start(r)).min()?;
            let last = kids.iter().map(|r| start(r) + size(r)).max()?;
            let gap = start(p) + size(p) - last;
            (first == start(p) && gap > 0).then_some(gap)
        };
        let known = |g: Option<i32>| g.filter(|g| *g <= MAX_GAP && g % 2 == 0).map(|g| g / 2);
        let (gx, gy) = (gap(|r| r.x, |r| r.w), gap(|r| r.y, |r| r.h));
        let free = |g: Option<i32>| g.is_some_and(|g| g > MAX_GAP);
        match (known(gx), known(gy)) {
            (Some(x), Some(y)) => (x, y),
            (Some(x), None) => (x, if free(gy) { x } else { 0 }),
            (None, Some(y)) => (if free(gx) { y } else { 0 }, y),
            (None, None) => (0, 0),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mirror::{Node, WarmSource};
    use atspi::{Role, StateSet};

    type Row = (&'static str, &'static str, (i32, i32, i32, i32));

    /// (path, parent, raw `Window` extents); the first row is the frame.
    fn drift_of(target: &str, rows: &[Row]) -> Drift {
        let mut tree = AppTree::new(WarmSource::Walk);
        let mut rects = HashMap::new();
        for (path, parent, rect) in rows {
            tree.insert(
                (*path).into(),
                Node {
                    parent: (*parent).into(),
                    role: Role::Panel,
                    name: String::new(),
                    states: StateSet::new(State::Showing),
                    has_component: true,
                },
            );
            rects.insert((*path).to_owned(), WindowRect::from(*rect));
        }
        let kin = Kin::of(&tree, rows[0].0, std::iter::once(target));
        let asked = kin.paths();
        rects.retain(|p, _| asked.contains(&p.as_str()));
        kin.drift(target, &rects)
    }

    #[test]
    fn only_gtk_from_4_15_is_repaired() {
        assert!(drifts("GTK", "4.15.0"));
        assert!(drifts("GTK", "4.18.6"));
        for (toolkit, version) in [
            ("GTK", "4.14.5"),
            ("GTK", "3.24.49"),
            ("GTK", ""),
            ("Gecko", "4.20.0"),
        ] {
            assert!(!drifts(toolkit, version), "{toolkit} {version}");
        }
    }

    /// gnome-calculator 48.1 as it answered. '7' was drawn at 12,416.
    #[test]
    fn a_stack_page_does_not_count_its_childs_offset_twice() {
        let d = drift_of(
            "7",
            &[
                ("frame", "", (0, 0, 360, 616)),
                ("stack", "frame", (0, 356, 360, 260)),
                ("page", "stack", (12, 368, 336, 236)),
                ("bin", "page", (24, 380, 336, 236)),
                ("grid", "bin", (24, 380, 336, 236)),
                ("7", "grid", (24, 428, 64, 44)),
                ("=", "grid", (296, 524, 64, 92)),
            ],
        );
        let (bounds, by) = d.apply(WindowRect::new(24, 428, 64, 44));
        assert_eq!(by, (12, 12));
        // Certain, so nothing is cut off the rectangle.
        assert_eq!(bounds, WindowRect::new(12, 416, 64, 44));
    }

    /// A box with 10 px of padding, filled by a 34 px button and a spacer.
    #[test]
    fn padding_is_half_the_gap_and_the_click_is_inside_both_rectangles() {
        let d = drift_of(
            "b",
            &[
                ("frame", "", (0, 0, 500, 400)),
                ("box", "frame", (0, 40, 500, 54)),
                ("b", "box", (0, 40, 74, 34)),
                ("spacer", "box", (74, 40, 406, 34)),
            ],
        );
        let (bounds, by) = d.apply(WindowRect::new(0, 40, 74, 34));
        assert_eq!(by, (-10, -10));
        assert_eq!(bounds, WindowRect::new(10, 50, 64, 24));
    }

    #[test]
    fn an_axis_with_free_space_takes_the_other_axis_padding() {
        let d = drift_of(
            "b",
            &[
                ("frame", "", (0, 0, 500, 400)),
                ("bar", "frame", (0, 0, 500, 46)),
                ("b", "bar", (0, 0, 78, 34)),
            ],
        );
        assert_eq!(d.padding, (-6, -6));
    }

    #[test]
    fn children_that_fill_or_are_centred_are_left_alone() {
        let frame = ("frame", "", (0, 0, 500, 400));
        let filled = [frame, ("b", "frame", (0, 0, 500, 400))];
        assert_eq!(drift_of("b", &filled), Drift::default());
        let centred = [frame, ("b", "frame", (10, 10, 480, 380))];
        assert_eq!(drift_of("b", &centred), Drift::default());
        let scrolled = [frame, ("b", "frame", (0, -30, 500, 4000))];
        assert_eq!(drift_of("b", &scrolled), Drift::default());
    }

    /// Two 14 px boxes 12 px apart share 2 px: too thin to click, so the
    /// estimate stands alone. On either axis.
    #[test]
    fn a_sliver_of_overlap_is_not_a_target() {
        for padding in [(-12, 0), (0, -12)] {
            let d = Drift {
                page: (0, 0),
                padding,
            };
            let (bounds, _) = d.apply(WindowRect::new(0, 0, 14, 14));
            assert_eq!(bounds, WindowRect::new(-padding.0, -padding.1, 14, 14));
        }
    }
}
