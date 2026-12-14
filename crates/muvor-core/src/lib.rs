//! muvor's pure half: what a target is *called*, and what happens as it is
//! typed.
//!
//! Nothing here talks to a bus, a socket or a compositor. It is given
//! positions and returns labels, which is why its tests can prove their
//! claims outright rather than measure them (§8).
//!
//! `plan.md` §5.3 and D5 are normative.

pub mod detect;
pub mod free;
pub mod label;
pub mod motion;
pub mod occlude;
pub mod place;

pub use detect::{
    Claim as CvClaim, Fingerprint, Found, MAX_DRIFT, MIN_IOU, Params, Rect, Verdict as CvVerdict,
    grid, looks_the_same, opaque_block, revalidate, shapes, targets_in, targets_in_window,
};
pub use free::{Dir, Free};
pub use label::{Alphabet, Labels, Point, Progress, Typing};
pub use motion::{Button, Cmd as MotionCmd, Ev as MotionEv, Key as MotionKey, Motion};
pub use occlude::{is_covered, visible_fraction};
pub use place::{BADGE_H, BADGE_W, Placement, Side, place, place_all};
