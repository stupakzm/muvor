# muvor

Keyboard-driven pointer control for Linux, built for Wayland rather than
retrofitted onto it. Label every clickable thing on screen, type the label,
the pointer goes there.

> **Status:** in development. The architecture below is built; the product
> is not finished.

---

## The problem

Wayland deliberately denies clients two things X11 gave away freely: the
ability to read the global input stream, and the ability to know where
anything is on screen. That is a security win and a serious obstacle for
any pointer-control tool. The usual workarounds are to run the whole thing
as root, or to give the binary membership in the `input` group.

Both are worse than they look. `/dev/uinput` is `0660 root:input`, and
Linux permissions are UID + GID + mode — so the kernel cannot gate that
device per-binary. **Any process running as a user in the `input` group can
inject input and read `/dev/input/event*`.** A pointer-control tool that
asks for that permission is asking to be trusted as a keylogger, and it has
no way to prove it isn't one.

muvor doesn't ask.

## How it's put together

Three crates and a GNOME Shell extension, with the privileges pushed to one
end and the logic kept at the other.

```
  extension/          GNOME Shell (JS) — overlay, hotkey grab, screen capture
        │                                zbus
        ▼
  src/                the daemon binary — the only place a bus is touched
        │
        ├── muvor-atspi   reads the accessibility tree → targets + provenance
        ├── muvor-core    pure: what a target is called, what typing does
        └── muvor-uictl   client for the uictl broker → all movement, all clicks
                              │
                              ▼  AF_UNIX
                          uictld    holds /dev/uinput, alone
```

**`muvor-core`** never talks to a bus, a socket or a compositor. It is given
positions and returns labels. Its tests prove their claims outright instead
of measuring them.

**`muvor-atspi`** answers "where are the buttons" and stops there — it never
draws and never clicks. Every rectangle it produces is window-relative,
because AT-SPI on Wayland reports identical numbers for `SCREEN` and
`WINDOW`: a Wayland client is never told its own position. Screen
coordinates don't exist until the extension supplies the window origin.

**`muvor-uictl`** has no dependencies and needs no display, session bus or
running daemon to test.

The whole workspace is `unsafe_code = "forbid"`.

## The uictl layer

Every pointer movement and every click in muvor goes through
[**uictl**](https://github.com/stupakzm/uictl), a typed-RPC broker for
`/dev/uinput` written for exactly this problem.

`uictld` holds the kernel file descriptor and nothing else does. Clients ask
it to move the pointer or press a key over a unix socket, and it decides
whether they may — rate-limited by client class, checked against a static
destructive-key deny-list and a per-user allowlist, written to an audit log,
and for flagged clients, answered by a human.

This means muvor **never opens `/dev/uinput` and never reads
`/dev/input/event*`.** It doesn't need `input` group membership. It cannot
read your keystrokes, because it was never given the capability to — not as
a policy, as an architectural fact. Every click it makes is a request that
was authorised, recorded, and attributable.

The wire protocol is specified in `WIRE.md` in the uictl checkout, which is
normative for this crate; section numbers in `crates/muvor-uictl` refer to
it. `crates/muvor-uictl/tests/vectors.rs` runs against uictl's own
conformance vectors, so the two projects cannot silently drift apart.

## Targeting

Two modes:

- **Grid** — a static `asdfghjkl;` grid over the screen, refined by a
  subgrid. Simple to build, more keystrokes to arrive.
- **Detection** — read the accessibility tree, label only the things that
  are actually clickable, assign the shortest labels to the nearest targets.
  Harder, and far fewer keystrokes.

Detection is the one worth having, and the one the architecture is built
around.

## Capture

When muvor runs its detector, it needs the screen's pixels, and on GNOME
Wayland getting them is most of a hint's wait. There are three ways to get
them, and a setting picks one:

| `capture` | how | screen-sharing icon |
|---|---|---|
| `strips` (default) | the shell's screenshot, split into `capture-strips` horizontal strips that are encoded at the same time; muvor receives raw pixels | none |
| `cast` | mutter's ScreenCast, one short session per capture, raw | shown for the length of each capture |
| `png` | the shell's screenshot as a single PNG | none |

If the chosen way can't be used (for example, an extension older than v18
has no `strips`), muvor falls back to the next one in the table.
`muvor hint --measure` prints which way it took, and why it skipped any
before it.

**Why strips are faster.** The shell can hand over pixels only by encoding
a PNG, with no options. Each strip is encoded on its own worker thread, so
the wait is the slowest strip's, not the whole screen's. The pixels muvor
gets are identical to the single PNG's, so detection results don't change.

**Why `cast` is not the default.** mutter sends a ScreenCast frame only when
something on screen changes. On a still screen no frame arrives within
muvor's 500 ms deadline, and the hint falls back to `png`. In real use that
happened in 62 of 75 hints; `cast` was fast only on a moving screen, such as
a playing video.

**Measured on one machine only:** Intel i5-11400H (12 threads), RTX 3060
Laptop, GNOME Shell 48.7, one 1920×1080 monitor, `muvor hint --measure`:

| capture | time, including the D-Bus transfer |
|---|---|
| `strips`, 16 | 40–46 ms |
| `strips`, 24 or 32 | 40–43 ms |
| `cast`, when a frame arrives | 29–81 ms (median 42) |
| `cast`, still screen (falls back to `png`) | ~590 ms |
| `png` | ~185 ms |

**Your numbers may differ.** The gain comes from parallel encoding, so it
scales with CPU cores: with fewer cores, more strips stop helping sooner.
Screen content matters too: a busy screen encodes slower than a flat one.
Try a few values with `muvor hint --measure` and keep the fastest.

Change it with `gsettings` (the schema ships with the extension, so give
its directory):

```bash
S=~/.local/share/gnome-shell/extensions/muvor@muvor.local/schemas
gsettings --schemadir $S set org.gnome.shell.extensions.muvor capture strips   # or cast, png
gsettings --schemadir $S set org.gnome.shell.extensions.muvor capture-strips 8 # 1-64
```

The daemon reads the setting on every hint (~2 ms), so no restart is
needed. The click check before each click still uses a small PNG of just
the target's rectangle (a few ms), whatever the setting.

## Requirements

- Linux with **GNOME Shell 45–49 on Wayland**. 46, 48 and 49 have been run;
  anything outside 45–49 needs a port.
- [uictl](https://github.com/stupakzm/uictl), running as `uictld`
- Rust 1.85 or newer
- An AT-SPI-exposing toolkit (GTK, Qt, Firefox, Chromium) for detection to
  see anything
- Optional, for the image detector: ONNX Runtime 1.22 and a trained model in
  `~/.local/share/muvor/owndet` (`tools/owndet-install.sh`). It runs on an
  NVIDIA GPU through CUDA 12 when that loads (~26 ms a 1080p screen) and on
  every CPU core otherwise (~370 ms on 12 threads). The model is not
  distributed yet; without it muvor uses the accessibility tree alone.

### Packages

To build (`pipewire` is bound through bindgen, hence clang) and to run:

| distro | build | run |
|---|---|---|
| Debian 13 / Ubuntu 24.04+ | `build-essential pkg-config clang libpipewire-0.3-dev libspa-0.2-dev` | `gnome-shell at-spi2-core libglib2.0-bin pipewire` |
| Fedora 40+ | `gcc pkgconf-pkg-config clang-devel pipewire-devel` | `gnome-shell at-spi2-core glib2 pipewire` |
| Arch | `base-devel clang pipewire` | `gnome-shell at-spi2-core glib2 pipewire` |

Verified on Debian 13, Ubuntu 24.04 and Fedora 43; the Arch names are untested.

## Build and install

```bash
tools/setup.sh --dry-run   # what it would do
tools/setup.sh             # do it; asks for sudo
```

Then **log out and back in** (GNOME Shell on Wayland reads extensions only
at login), press `Alt+;` and type a label.

`setup.sh` first checks the packages above and stops, having changed
nothing, if something is missing. Then it:

1. builds and installs [uictl](https://github.com/stupakzm/uictl) at the
   revision in `packaging/uictl-rev`, unless it is already installed, adds
   muvor to `/etc/uictl/clients`, loads the `uinput` kernel module and
   enables your `uictld@UID.socket`;
2. builds muvor and installs it as a root-owned `/usr/local/bin/muvor`;
3. installs and enables the extension;
4. installs the `muvor-daemon` user unit and an app-grid launcher.

### Tested on fresh machines

On 2026-12-15, in new virtual machines (Wayland, no GPU, one 1280×800
screen), each with a new user account and only the packages above plus `git`,
a desktop and Rust from rustup. "Clicks" means: log out and in, press `Alt+;`
over GNOME Calculator and type labels of its buttons. `setup.sh` installs uictl
7bf2322, and two of its faults show here:

| distro | GNOME | GTK | `tools/setup.sh` | clicks | after a reboot |
|---|---|---|---|---|---|
| Debian 13.8 | 48.7 | 4.18.6 | works | work | work |
| Ubuntu 24.04 | 46.0 | 4.14.5 | works | work | **uictld does not start** |
| Fedora 43 | 49.10 | 4.20.4 | works | **refused** | **refused** |

- **Ubuntu:** uictl's AppArmor profile, first loaded by the reboot, stops
  uictld from starting. With `flags=(attach_disconnected)` added to the
  profile in that VM, the clicks worked after a reboot too.
- **Fedora:** uictl 7bf2322 refuses every client when the system is on btrfs,
  Fedora's default. uictl 6a859f1 fixes it: on a fresh disk with that
  revision, the clicks worked, also after a reboot.
- After the first install no reboot was needed, only the new login.
- Labels took 59–76 ms on Debian and Fedora and about 150 ms on Ubuntu, each
  after a slower first hint (102–284 ms).
- This ran on the accessibility tree alone, without the image detector's model.

**GTK4 positions.** From 4.15 on, GTK tells accessibility tools positions
that are off by the padding around a widget. muvor corrects for it.
`tools/gtk4truth.py` compares with where the widgets really are:

| | targets | off by 6 px or more: GTK | muvor | muvor's clicks on target |
|---|---|---|---|---|
| Debian 13, GTK 4.18 | 132 | 124 | 20 | 132 |
| Fedora 43, GTK 4.20 | 82 | 78 | 15 | 82 |
| Ubuntu 24.04, GTK 4.14 | 81 | 8 | 8 (no correction) | 81 |

Running `setup.sh` again is safe, and is how to update. If something does not work
afterwards, `muvor check` names what is wrong.

The binary is root-owned because uictl accepts the client name `muvor` only
from it (`exe=/usr/local/bin/muvor`); a copy the user can write could be
replaced by any of their processes, which would then claim the name.

Each step is also a script of its own: `tools/install-bin.sh`,
`extension/install.sh`, `tools/autostart-install.sh`. `extension/pack.sh`
bundles the extension as a zip for `gnome-extensions install`.

## Configure

`~/.config/muvor/config.toml`, read each time a hint or movement mode
starts, so an edit needs no restart. Without the file you get the defaults:

```toml
preset = "default"      # or "precise", "fast", or one of your own below

[motion]                # movement mode; anything set here beats the preset
slow_step = 1           # pixels per step for hjkl alone, 90 steps a second
fast_start = 240        # with s held: pixels a second at first...
fast_max = 1200         # ...and at full speed
scroll_slow = 7.5       # wheel notches a second with a held
scroll_fast = 30        # and with s as well; 90 at most

[detector]
min_confidence = 0.25   # higher: fewer wrong labels, more targets missed
```

| preset | `slow_step` | `fast_start` | `fast_max` | `scroll_slow` | `scroll_fast` |
|---|---|---|---|---|---|
| `default` | 1 | 240 | 1200 | 7.5 | 30 |
| `precise` | 1 | 120 | 600 | 5 | 15 |
| `fast` | 2 | 400 | 2400 | 15 | 45 |

A preset of your own takes the same keys as `[motion]`; what it leaves out
is the default:

```toml
preset = "desk"

[presets.desk]
fast_max = 1800
```

A mistake in the file is never silent: muvor runs on the defaults, logs
what is wrong once, and `muvor check` names it.

Two settings belong to the GNOME half and are changed with `gsettings`:
how the screen is captured (see Capture) and the hotkey:

```bash
S=~/.local/share/gnome-shell/extensions/muvor@muvor.local/schemas
gsettings --schemadir $S set org.gnome.shell.extensions.muvor hint "['<Alt>semicolon']"
```

## Repository layout

| Path | What's in it |
|---|---|
| `src/` | daemon binary — IPC, framing, geometry, shell boundary |
| `crates/muvor-core/` | pure logic: labelling, free mode, detection policy |
| `crates/muvor-atspi/` | accessibility-tree reading |
| `crates/muvor-uictl/` | uictl client — wire format and validation |
| `extension/` | GNOME Shell extension (overlay, grab, capture) |
| `tools/` | webtest harness (`webtest.py` + `webtest.html`), security check, benchmarks, error scanner |
| `measurements/` | latency and detection numbers |
| `packaging/` | systemd units, app launcher, the uictl revision muvor is tested with |

Source comments cite `plan.md` and `ERRORS.md` by section — the design
document and the failure log. Both are kept outside the public repository.
The citations stay because that numbering is how the code is organised, not
because the files are missing by accident.

## Related

- [**uictl**](https://github.com/stupakzm/uictl) — the input broker muvor
  depends on. Built first, and the reason muvor can be safe.

## License

MIT. See [LICENSE](LICENSE).
