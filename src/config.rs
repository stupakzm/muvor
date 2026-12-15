//! The user's settings, `~/.config/muvor/config.toml` (README "Configure").
//!
//! Read when a hint or movement mode starts, so an edit needs no restart.
//! What the shell half owns (the hotkey, the capture road) stays in the
//! extension's GNOME schema: the shell cannot read this file, and one
//! setting in two places is a setting that disagrees with itself.

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Mutex;

use muvor_core::motion;
use serde::Deserialize;

use crate::omni::MIN_CONF;

/// What muvor runs with, checked and in its own units.
#[derive(Debug, Clone, Copy)]
pub struct Config {
    pub motion: motion::Params,
    /// How sure the trained detector must be of a box to label it.
    pub min_confidence: f32,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            motion: motion::Params::default(),
            min_confidence: MIN_CONF,
        }
    }
}

/// The file. An unknown key is an error: a misspelt setting that is silently
/// ignored looks exactly like a setting that does not work.
#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct File {
    preset: Option<String>,
    motion: Speeds,
    detector: Detector,
    presets: BTreeMap<String, Speeds>,
}

/// Movement mode in units a person can picture. `None` is "not said here".
#[derive(Deserialize, Default, Clone, Copy)]
#[serde(deny_unknown_fields, default)]
struct Speeds {
    /// Pixels per 1/90 s without `s`; whole, see `motion::Params::slow_step`.
    slow_step: Option<i32>,
    /// Pixels a second when `s` goes down, and once it is up to speed.
    fast_start: Option<f32>,
    fast_max: Option<f32>,
    /// Wheel notches a second, without and with `s`.
    scroll_slow: Option<f32>,
    scroll_fast: Option<f32>,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Detector {
    min_confidence: Option<f32>,
}

/// The presets that need no file. `default` is `motion::Params::default`.
fn builtin(name: &str) -> Option<Speeds> {
    match name {
        "default" => Some(Speeds::default()),
        "precise" => Some(Speeds {
            fast_start: Some(120.0),
            fast_max: Some(600.0),
            scroll_slow: Some(5.0),
            scroll_fast: Some(15.0),
            ..Speeds::default()
        }),
        "fast" => Some(Speeds {
            slow_step: Some(2),
            fast_start: Some(400.0),
            fast_max: Some(2400.0),
            scroll_slow: Some(15.0),
            scroll_fast: Some(45.0),
        }),
        _ => None,
    }
}

impl Speeds {
    /// Lay what is said here over `p`.
    fn apply(self, p: &mut motion::Params) -> Result<(), String> {
        let hz = 1.0 / p.tick.as_secs_f32();
        if let Some(v) = self.slow_step {
            p.slow_step = within("slow_step", v, 1, 50)?;
        }
        if let Some(v) = self.fast_start {
            p.fast_base = within("fast_start", v, 90.0, 10_000.0)? / hz;
        }
        if let Some(v) = self.fast_max {
            p.fast_cap = within("fast_max", v, 90.0, 10_000.0)? / hz;
        }
        // The wheel turns on whole ticks, so a rate is the nearest one.
        #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
        let ticks = |name, v| Ok::<_, String>((hz / within(name, v, 1.0, 90.0)?).round() as u32);
        if let Some(v) = self.scroll_slow {
            p.scroll_slow_ticks = ticks("scroll_slow", v)?;
        }
        if let Some(v) = self.scroll_fast {
            p.scroll_fast_ticks = ticks("scroll_fast", v)?;
        }
        Ok(())
    }
}

fn within<T: PartialOrd + std::fmt::Display>(
    name: &str,
    v: T,
    low: T,
    high: T,
) -> Result<T, String> {
    if v >= low && v <= high {
        Ok(v)
    } else {
        Err(format!("{name} = {v} is outside {low}..{high}"))
    }
}

fn parse(text: &str) -> Result<Config, String> {
    let file: File = toml::from_str(text).map_err(|e| e.to_string().trim_end().to_owned())?;
    let mut config = Config::default();
    let name = file.preset.as_deref().unwrap_or("default");
    // The user's own first, so one can be redefined under its old name.
    let preset = file.presets.get(name).copied().or_else(|| builtin(name));
    let Some(preset) = preset else {
        let own: String = file.presets.keys().map(|k| format!(", {k}")).collect();
        return Err(format!(
            "no preset \"{name}\" (there is default, precise, fast{own})"
        ));
    };
    preset.apply(&mut config.motion)?;
    file.motion.apply(&mut config.motion)?;
    if config.motion.fast_base > config.motion.fast_cap {
        return Err("fast_start is above fast_max".into());
    }
    if let Some(v) = file.detector.min_confidence {
        config.min_confidence = within("min_confidence", v, 0.01, 1.0)?;
    }
    Ok(config)
}

pub fn path() -> Option<PathBuf> {
    let dir = std::env::var_os("XDG_CONFIG_HOME")
        .filter(|d| !d.is_empty())
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))?;
    Some(dir.join("muvor/config.toml"))
}

/// The settings, or what is wrong with them. No file is the defaults.
pub fn load() -> Result<Config, String> {
    let Some(path) = path() else {
        return Ok(Config::default());
    };
    let failed = |e: String| format!("{}: {e}", path.display());
    match std::fs::read_to_string(&path) {
        Ok(text) => parse(&text).map_err(failed),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Config::default()),
        Err(e) => Err(failed(e.to_string())),
    }
}

/// The settings, or the defaults when the file is wrong: a typo must not
/// take the hotkey away. The fault is logged once, not once per hint.
pub fn current() -> Config {
    static SAID: Mutex<Option<String>> = Mutex::new(None);
    let (config, fault) = match load() {
        Ok(c) => (c, None),
        Err(e) => (Config::default(), Some(e)),
    };
    let mut said = SAID.lock().expect("config lock");
    if *said != fault {
        if let Some(e) = &fault {
            eprintln!("muvor: using the default settings: {e}");
        }
        *said = fault;
    }
    config
}

#[cfg(test)]
mod tests {
    use super::*;

    fn near(a: f32, b: f32) -> bool {
        (a - b).abs() < 0.01
    }

    #[test]
    fn an_empty_file_and_the_default_preset_change_nothing() {
        let d = format!("{:?}", Config::default());
        assert_eq!(format!("{:?}", parse("").unwrap()), d);
        assert_eq!(format!("{:?}", parse("preset = \"default\"").unwrap()), d);
    }

    /// The units in the file are the ones the README gives for the defaults.
    #[test]
    fn the_defaults_written_out_are_the_defaults() {
        let c = parse(
            "[motion]\nslow_step = 1\nfast_start = 240\nfast_max = 1200\n\
             scroll_slow = 7.5\nscroll_fast = 30\n[detector]\nmin_confidence = 0.25",
        )
        .unwrap();
        let d = Config::default();
        assert_eq!(c.motion.slow_step, d.motion.slow_step);
        assert!(near(c.motion.fast_base, d.motion.fast_base));
        assert!(near(c.motion.fast_cap, d.motion.fast_cap));
        assert_eq!(c.motion.scroll_slow_ticks, d.motion.scroll_slow_ticks);
        assert_eq!(c.motion.scroll_fast_ticks, d.motion.scroll_fast_ticks);
        assert!(near(c.min_confidence, d.min_confidence));
    }

    #[test]
    fn motion_overrides_the_preset_and_a_preset_can_be_your_own() {
        let c = parse("preset = \"fast\"\n[motion]\nslow_step = 3").unwrap();
        assert_eq!(c.motion.slow_step, 3);
        assert!(near(c.motion.fast_cap, 2400.0 / 90.0));

        let mine = "preset = \"mine\"\n[presets.mine]\nfast_max = 900";
        assert!(near(parse(mine).unwrap().motion.fast_cap, 10.0));
        let redefined = "preset = \"fast\"\n[presets.fast]\nfast_max = 900";
        assert!(near(parse(redefined).unwrap().motion.fast_cap, 10.0));
    }

    #[test]
    fn every_builtin_preset_is_valid() {
        for name in ["default", "precise", "fast"] {
            parse(&format!("preset = \"{name}\"")).unwrap();
        }
    }

    #[test]
    fn a_mistake_is_named_rather_than_ignored() {
        for (text, says) in [
            ("[motion]\nfast_maxx = 900", "fast_maxx"),
            ("preset = \"fsat\"", "no preset \"fsat\""),
            ("[motion]\nslow_step = 0", "slow_step = 0"),
            ("[motion]\nscroll_fast = 0", "scroll_fast = 0"),
            ("[motion]\nfast_max = nan", "fast_max"),
            ("[motion]\nfast_start = 2000", "above fast_max"),
            ("[detector]\nmin_confidence = 25", "min_confidence = 25"),
            ("motion = ", "line 1"),
        ] {
            let e = parse(text).unwrap_err();
            assert!(e.contains(says), "{text:?} said {e:?}");
        }
    }
}
