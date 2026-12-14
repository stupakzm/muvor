//! Which road a capture for the detector takes (README "Capture").
//!
//! The setting lives in the extension's GNOME schema, so `gsettings` and
//! dconf-editor change it, and is read on every hint: one `gsettings`
//! call, ~2 ms. A road that cannot be used falls back to the next.

/// One way to get the screen's pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Road {
    /// The shell's screenshot, PNG-encoded in this many strips at once and
    /// handed over raw (extension v18).
    Strips(u32),
    /// mutter's ScreenCast, raw; GNOME shows its sharing icon meanwhile.
    Cast,
    /// The shell's screenshot as one PNG.
    Png,
}

const SCHEMA: &str = "org.gnome.shell.extensions.muvor";
/// Best on the 12-core machine it was measured on (README "Capture").
const STRIPS: u32 = 16;

impl Road {
    /// This road and the ones to try after it, fastest first, the PNG last
    /// because it works on every extension that can capture at all.
    pub fn and_fallbacks(self) -> Vec<Road> {
        match self {
            Road::Strips(_) => vec![self, Road::Cast, Road::Png],
            Road::Cast => vec![Road::Cast, Road::Png],
            Road::Png => vec![Road::Png],
        }
    }
}

/// The road `gsettings list-recursively SCHEMA` asks for. A key it does not
/// print (an extension installed before v18) is the default.
pub fn parse(listing: &str) -> Road {
    let value = |key: &str| {
        listing.lines().find_map(|l| {
            let mut f = l.split_whitespace();
            (f.next() == Some(SCHEMA) && f.next() == Some(key))
                .then(|| f.collect::<Vec<_>>().join(" "))
        })
    };
    let strips = value("capture-strips")
        .and_then(|v| v.parse().ok())
        .unwrap_or(STRIPS);
    match value("capture").as_deref() {
        Some("'cast'") => Road::Cast,
        Some("'png'") => Road::Png,
        _ => Road::Strips(strips),
    }
}

/// The road the user set; the default when the schema is not installed.
pub fn setting() -> Road {
    let Some(home) = std::env::var_os("HOME") else {
        return parse("");
    };
    let dir = std::path::Path::new(&home)
        .join(".local/share/gnome-shell/extensions/muvor@muvor.local/schemas");
    match std::process::Command::new("gsettings")
        .arg("--schemadir")
        .arg(dir)
        .args(["list-recursively", SCHEMA])
        .output()
    {
        Ok(out) if out.status.success() => parse(&String::from_utf8_lossy(&out.stdout)),
        _ => parse(""),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ALL: &str = "org.gnome.shell.extensions.muvor hint ['<Alt>semicolon']\n\
                       org.gnome.shell.extensions.muvor capture 'strips'\n\
                       org.gnome.shell.extensions.muvor capture-strips 16\n";

    #[test]
    fn the_setting_picks_the_road() {
        assert_eq!(parse(ALL), Road::Strips(16));
        assert_eq!(
            parse(&ALL.replace("capture-strips 16", "capture-strips 4")),
            Road::Strips(4)
        );
        assert_eq!(parse(&ALL.replace("'strips'", "'cast'")), Road::Cast);
        assert_eq!(parse(&ALL.replace("'strips'", "'png'")), Road::Png);
    }

    #[test]
    fn no_schema_is_the_default() {
        assert_eq!(parse(""), Road::Strips(STRIPS));
        // A schema from before v18 lists only the hotkey.
        assert_eq!(
            parse("org.gnome.shell.extensions.muvor hint ['<Alt>semicolon']\n"),
            Road::Strips(STRIPS)
        );
    }

    #[test]
    fn each_road_falls_back_to_the_slower_ones() {
        assert_eq!(
            Road::Strips(8).and_fallbacks(),
            vec![Road::Strips(8), Road::Cast, Road::Png]
        );
        assert_eq!(Road::Cast.and_fallbacks(), vec![Road::Cast, Road::Png]);
        assert_eq!(Road::Png.and_fallbacks(), vec![Road::Png]);
    }
}
