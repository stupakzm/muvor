//! The daemon, and the client that prefers it (§2.5, M5s-a).
//!
//! **M5s-a** established the pipe: a command can run here and print there,
//! because `hint` writes to a sink rather than to stdout.
//!
//! **M5s-b** puts state behind it. The daemon holds one [`Session`] —
//! the compositor's D-Bus proxy, the accessibility connection, the uictl
//! socket and §3.5's calibration — and every request after the first is
//! served from it. The visible consequence is the one worth having: the
//! calibration is measured once, so **the pointer stops moving before every
//! overlay**.
//!
//! The session is opened **at startup**, because the accessibility
//! subscription lives inside it and a subscription that starts on the first
//! hotkey press has already missed every activation worth warming for. If it
//! cannot be opened — uictld not up, extension still loading — the daemon
//! starts anyway and retries on each request, because a daemon that refuses
//! to start is a worse thing to debug than a slow hint.
//!
//! One client at a time, on purpose. A hint holds a modal keyboard grab —
//! two at once is not a thing to serialise, it is a thing that must not
//! happen, and an accept loop that finishes one connection before taking the
//! next says so in the shape of the code.

use std::io::Write;
use std::os::unix::net::{UnixListener, UnixStream};

use crate::ipc::{self, Request, Response};

type Fallible = Result<(), Box<dyn std::error::Error>>;

/// Run the daemon until it is killed.
pub fn serve() -> Fallible {
    let path = ipc::socket_path();

    // A socket file left by a daemon that died is indistinguishable from one
    // held by a daemon that is alive — until you knock on it. So knock: if
    // something answers, this is a second daemon and it should not start; if
    // nothing does, the file is litter.
    if path.exists() {
        if ping().is_some() {
            return Err(
                format!("a muvor daemon is already listening on {}", path.display()).into(),
            );
        }
        std::fs::remove_file(&path)?;
    }

    let listener = bind_private(&path)?;
    println!("muvor daemon listening on {}", path.display());

    // §4.7a layer 0, and it comes before the session on purpose: with the
    // announce flag false, applications emit no AT-SPI events at all, so a
    // session opened first would subscribe to a bus that has gone quiet and
    // warm nothing. Claimed here, restored on the way out (M5s-d).
    let announce = std::sync::Arc::new(match crate::announce::Announce::claim() {
        Ok(a) => {
            if a.owes_restore() {
                println!("a11y announce  was off — turned on, and will be put back on exit");
            } else {
                println!("a11y announce  already on — left alone, nothing owed");
            }
            a
        }
        Err(e) => {
            // Not fatal, for the same reason the session is not: a desktop
            // where another AT already set this works perfectly.
            println!("a11y announce  could not be read or set ({e})");
            println!("  if applications emit no events, this is the first thing to check (§4.7a)");
            return serve_on(listener, None);
        }
    });
    crate::announce::on_signal(std::sync::Arc::clone(&announce));

    serve_on(listener, Some(announce))
}

/// The other half of "system-wide": turn the hotkey into a hint.
///
/// Until extension v5 the hotkey called `Demo()` and drew M4's hardcoded
/// rectangles, so the real loop could only ever be entered by running
/// `muvor hint` in a terminal. The extension now emits a `Hotkey` signal and
/// decides nothing (§5.5); this is what listens.
///
/// **It connects to the daemon's own socket rather than touching the
/// session directly.** That looks indirect and is the point: the accept loop
/// already serialises one request at a time against one session, and a
/// second path into that session would need a lock and would be a second
/// path to test. Going in through the front door means the hotkey runs
/// *exactly* the code a terminal `muvor hint` runs — the same warm session,
/// the same tier logic, the same validation — and the cost is a unix socket
/// round trip measured in microseconds against a hint measured in
/// milliseconds.
///
/// A thread rather than a select loop because `wait_hotkey` blocks on the
/// bus and the accept loop blocks on the socket, and neither has any state
/// the other wants.
///
/// **It retries until the extension answers, and forever after.** The first
/// version gave up on one failed connect, and at login it always lost the
/// race: the unit starts before gnome-shell has loaded extensions, so
/// `connect` timed out, the thread returned, and the hotkey drew nothing for
/// the rest of the session while every check read healthy (2026-09-25,
/// ERRORS.md). The session never had this bug because it retries per
/// request; this thread has no request to retry on, so it retries on a clock.
/// Bind the daemon's socket so only its owner can connect.
///
/// Anything that connects can make muvor click (§4.5), so the socket is the
/// trust boundary. Under `$XDG_RUNTIME_DIR` the directory is 0700 and the
/// umask does not matter; `ipc::socket_path` falls back to `/tmp`, where a
/// umask-default socket would hand every local user the pointer.
fn bind_private(path: &std::path::Path) -> std::io::Result<UnixListener> {
    let listener = UnixListener::bind(path)?;
    std::fs::set_permissions(path, std::os::unix::fs::PermissionsExt::from_mode(0o600))?;
    Ok(listener)
}

fn spawn_hotkey_listener() {
    std::thread::spawn(|| {
        loop {
            let shell = connect_until_reachable();
            listen_for_hotkeys(&shell);
            // The connection died under us. Reconnect rather than stop: a dead
            // listener is invisible from outside, which is how this was found.
            std::thread::sleep(std::time::Duration::from_secs(1));
        }
    });
}

/// How long the shell may take to answer before the hotkey counts as dead.
/// The daemon starts before GNOME loads extensions, so the first attempts
/// at every login fail by design; reporting those as errors put a fault in
/// ERRORS.md at each login. A minute is far past any login measured here.
const LISTENER_DEAD_AFTER: std::time::Duration = std::time::Duration::from_secs(60);

/// Connect, retrying with a capped backoff. Says once that it is waiting,
/// once if the wait outlasts [`LISTENER_DEAD_AFTER`] (the only line that is
/// a fault), and once when it recovers.
fn connect_until_reachable() -> crate::shell::Shell {
    let mut delay = std::time::Duration::from_millis(500);
    let started = std::time::Instant::now();
    let mut failing = false;
    let mut reported = false;
    loop {
        // Its own connection: signals are broadcast, so this subscription
        // and the one `hint` uses for `Typed` coexist without either
        // stealing from the other.
        match crate::shell::Shell::connect() {
            Ok(s) => {
                if failing {
                    println!("hotkey listener connected — the extension answered");
                }
                return s;
            }
            Err(e) => {
                if !failing {
                    println!("muvor daemon: waiting for the shell's hotkey listener");
                    failing = true;
                }
                if !reported && started.elapsed() >= LISTENER_DEAD_AFTER {
                    eprintln!(
                        "muvor daemon: no hotkey listener after {} s ({e}) — the hotkey is dead until the extension answers; still retrying",
                        LISTENER_DEAD_AFTER.as_secs()
                    );
                    reported = true;
                }
                std::thread::sleep(delay);
                delay = (delay * 2).min(std::time::Duration::from_secs(10));
            }
        }
    }
}

fn listen_for_hotkeys(shell: &crate::shell::Shell) {
    loop {
        match shell.wait_hotkey() {
            Ok(()) => {
                // Nobody reads a terminal when the hotkey started this, and
                // the transcript used to go to `io::sink()` — so a refusal
                // (§4.5), a cancel and a timeout all ended as `Ok(())` with
                // no trace, and "it showed the label and did nothing" could
                // not be told apart from any of them. Every hint is now kept
                // in `hints.txt`, `--explain` included, because a refusal
                // without its descent chain says *that* but not *why*.
                let before = shell.pointer().ok();
                let mut transcript = Vec::new();
                let request = Request::Hint {
                    after: 0,
                    dry_run: false,
                    explain: true,
                    measure: false,
                    deep: false,
                };
                let result = crate::service::run_remote(&request, &mut transcript);
                let outcome = match &result {
                    None => "no daemon answered".to_owned(),
                    Some(Ok(())) => "finished".to_owned(),
                    Some(Err(e)) => {
                        eprintln!("muvor daemon: hotkey hint failed: {e}");
                        format!("failed: {e}")
                    }
                };
                // uictl injects through uinput, and the compositor moves the
                // pointer when it reads that device, not when uictl answers.
                // Read at once, a click that landed can still report the old
                // position, which is the exact symptom this log is for. The
                // wait costs the user nothing: the hint is already over.
                std::thread::sleep(POINTER_SETTLE);
                let after = shell.pointer().ok();
                let record = hint_record(
                    &utc_stamp(std::time::SystemTime::now()),
                    before,
                    after,
                    &outcome,
                    &transcript,
                );
                if let Some(path) = hint_log_path() {
                    if let Err(e) = append_rotating(&path, &record, HINT_LOG_MAX) {
                        eprintln!("muvor daemon: could not write {}: {e}", path.display());
                    }
                }
            }
            Err(e) => {
                // The bus went away. Said once; the caller reconnects,
                // with the backoff in `connect_until_reachable`, so a
                // bus that stays gone is a quiet retry and not a spin.
                eprintln!("muvor daemon: hotkey listener lost the bus ({e}) — reconnecting");
                return;
            }
        }
    }
}

/// Long enough for the compositor to have read uinput after a click.
const POINTER_SETTLE: std::time::Duration = std::time::Duration::from_millis(50);

/// About 5,000 hints at ~800 bytes each; one older generation is kept.
const HINT_LOG_MAX: u64 = 4 << 20;

/// `.txt`, not `.log`: errscan reads `*.log` as faults, and a refused click
/// is a feature (§4.5), not a fault.
fn hint_log_path() -> Option<std::path::PathBuf> {
    std::env::var_os("HOME").map(|h| std::path::Path::new(&h).join(".local/state/muvor/hints.txt"))
}

fn hint_record(
    stamp: &str,
    before: Option<(i32, i32)>,
    after: Option<(i32, i32)>,
    outcome: &str,
    transcript: &[u8],
) -> String {
    let at = |p: Option<(i32, i32)>| p.map_or("unknown".to_owned(), |(x, y)| format!("{x},{y}"));
    format!(
        "=== {stamp}  hotkey hint {outcome}\npointer          before {}  after {}\n{}\n",
        at(before),
        at(after),
        String::from_utf8_lossy(transcript).trim_end()
    )
}

/// UTC, to the millisecond, with no date crate for one line of a log.
fn utc_stamp(t: std::time::SystemTime) -> String {
    let d = t.duration_since(std::time::UNIX_EPOCH).unwrap_or_default();
    let secs = d.as_secs();
    let (days, rem) = (secs / 86_400, secs % 86_400);
    // Days to a civil date: Howard Hinnant's `civil_from_days`, for days
    // since 1970 (always non-negative here).
    let z = days + 719_468;
    let era = z / 146_097;
    let doe = z % 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + u64::from(month <= 2);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{:03}Z",
        rem / 3600,
        rem % 3600 / 60,
        rem % 60,
        d.subsec_millis()
    )
}

/// Append, moving the file to `<name>.1` first once it has passed `max`.
/// Owner-only: the transcript names windows and the targets in them.
fn append_rotating(path: &std::path::Path, record: &str, max: u64) -> std::io::Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    if std::fs::metadata(path).is_ok_and(|m| m.len() > max) {
        std::fs::rename(path, path.with_extension("txt.1"))?;
    }
    std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .mode(0o600)
        .open(path)?
        .write_all(record.as_bytes())
}

/// The accept loop, once the announce flag has been dealt with.
fn serve_on(
    listener: UnixListener,
    announce: Option<std::sync::Arc<crate::announce::Announce>>,
) -> Fallible {
    // **Opened now, not on the first request** — and that ordering is the
    // whole of M5s-c, not a preference.
    //
    // The accessibility subscription lives in the session. A session opened
    // lazily is a subscription that starts when somebody presses the hotkey,
    // by which point every `window:activate` that mattered has already
    // happened and the mirror is empty. Measured 2026-08-19: Nautilus was
    // opened, activated, and hinted, and detection still paid the 71.7 ms
    // walk, because the daemon had not been listening when the window came
    // up. The daemon exists to be already there.
    //
    // Failure is still not fatal — that part of the lazy design was right.
    // uictld may not be up yet, or the extension may be loading; the slot
    // stays empty and the next request tries again.
    let mut session: Option<crate::Session> = match crate::Session::open() {
        Ok(s) => {
            println!("session open — listening for window:activate, warming as windows come up");
            Some(s)
        }
        Err(e) => {
            // The login race, not a fault: the shell loads extensions after
            // this unit starts. `connect_until_reachable` waits for the same
            // shell and reports it if it never answers.
            if e.is::<crate::shell::Error>() {
                println!("session waits for the shell extension — opening on the first request");
            } else {
                println!("session not open yet ({e}) — retrying on the first request");
            }
            println!("  until it opens, nothing is being warmed at activation");
            None
        }
    };

    spawn_hotkey_listener();

    for stream in listener.incoming() {
        match stream {
            Ok(s) => {
                if let Err(e) = handle(s, &mut session) {
                    // A client that hangs up mid-hint is ordinary, not an
                    // event: it is what Ctrl-C looks like from this side —
                    // and what `muvor dump | head` looks like too, which is
                    // the common one. This comment said so while the line
                    // below still printed it, and errscan duly recorded
                    // `Broken pipe (os error 32)` as a fault to be fixed
                    // before new work could start (2026-08-25). A watchdog
                    // that reports normal operation trains you to skim it.
                    //
                    // `REQUEST_TIMEOUT` expiring is the opposite: not
                    // ordinary, and not to be read as a raw `os error 11`
                    // either — errscan should record it in words once, not
                    // as a puzzle. "timed out" is in errscan's `ERR_RE`; the
                    // first wording matched nothing there and was invisible.
                    if is_request_timeout(&e) {
                        eprintln!(
                            "muvor daemon: request timed out — a client connected and sent nothing within {} s; dropped",
                            REQUEST_TIMEOUT.as_secs()
                        );
                    } else if !is_hangup(&e) {
                        eprintln!("muvor daemon: {e}");
                    }
                }
            }
            Err(e) => eprintln!("muvor daemon: accept: {e}"),
        }
    }
    // Reached when the listener stops yielding, which is not how the daemon
    // usually ends — `on_signal` gets there first. Restoring in both places
    // is the point: whichever arrives, the flag goes back.
    if let Some(a) = &announce {
        a.restore();
    }
    Ok(())
}

/// Is this the client going away rather than something going wrong?
///
/// Three kinds, and all three are a reader that stopped reading: a pipe
/// closed on us (`head`), a peer that reset (Ctrl-C), and a connection that
/// ended between frames. `ipc::Error::Io` is the only variant that can carry
/// one — a protocol error is still worth printing.
fn is_hangup(e: &ipc::Error) -> bool {
    use std::io::ErrorKind::{BrokenPipe, ConnectionReset, UnexpectedEof};
    matches!(e, ipc::Error::Io(io) if matches!(
        io.kind(), BrokenPipe | ConnectionReset | UnexpectedEof))
}

/// Did `REQUEST_TIMEOUT` expire, rather than the client hanging up?
///
/// A blocking read past its `SO_RCVTIMEO` deadline surfaces as
/// `WouldBlock` on Linux and `TimedOut` on some other Unixes; both mean the
/// same thing here, so both are matched. This must stay disjoint from
/// `is_hangup` — a connect-and-say-nothing client that outlasts the clock is
/// not the same fault as one that closes politely, and collapsing them would
/// make the one case this fix exists for invisible again.
fn is_request_timeout(e: &ipc::Error) -> bool {
    use std::io::ErrorKind::{TimedOut, WouldBlock};
    matches!(e, ipc::Error::Io(io) if matches!(io.kind(), WouldBlock | TimedOut))
}

/// How long a client gets to *start* a request before `handle` gives up on
/// it. `ipc::read_request` had no timeout before this, and the accept loop
/// serves one client at a time (by design, see the module comment) — so a
/// client that connects and never finishes a frame does not just fail its
/// own request, it freezes every request after it, including the hotkey
/// listener's, which reaches this same loop through `run_remote`. Two
/// seconds is far longer than a frame this small ever takes to arrive over a
/// local socket and far shorter than the wait it must not be confused with:
/// a hint can hold this same connection open for up to 60 s once the request
/// has actually been read (movement mode's deadman), which is why this
/// timeout is cleared the moment `read_request` returns and never reapplied.
const REQUEST_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(2);

fn handle(stream: UnixStream, session: &mut Option<crate::Session>) -> Result<(), ipc::Error> {
    let mut reader = stream.try_clone().map_err(ipc::Error::Io)?;
    // `SO_RCVTIMEO` belongs to the socket, not the file descriptor: `reader`
    // and `stream` are two descriptors over the one description that
    // `try_clone` made, and a timeout set on either is visible on both
    // (checked directly — set on a clone, read back on the original, and
    // the reverse — before trusting it here). Set on `reader` because that
    // is the handle doing the read.
    reader
        .set_read_timeout(Some(REQUEST_TIMEOUT))
        .map_err(ipc::Error::Io)?;
    let request = match ipc::read_request(&mut reader) {
        Ok(r) => r,
        // Connected and said nothing: that is `is_running`'s probe.
        Err(ipc::Error::Closed) => return Ok(()),
        Err(e) => return Err(e),
    };
    // The request is in hand; nothing in the rest of `handle` reads from the
    // client again, but a hint's response can take up to 60 s to finish
    // sending, and that wait must not be timed by a deadline meant for the
    // request frame alone.
    reader.set_read_timeout(None).map_err(ipc::Error::Io)?;

    let mut out = stream;
    match request {
        Request::Ping => {
            ipc::send_response(
                &mut out,
                &Response::Pong {
                    version: crate::VERSION.to_owned(),
                },
            )?;
            ipc::send_response(&mut out, &Response::Done(None))
        }
        Request::Status => {
            let mut lines = ipc::Lines::new(out);
            let outcome = match open_session(session) {
                Ok(s) => crate::status(s, &mut lines),
                Err(e) => Err(e),
            };
            lines.finish().map_err(ipc::Error::Io)?;
            let mut out = lines.into_inner();
            ipc::send_response(
                &mut out,
                &Response::Done(outcome.err().map(|e| e.to_string())),
            )
        }
        Request::Hint {
            after,
            dry_run,
            explain,
            measure,
            deep,
        } => {
            // Rebuilt rather than passed through, so the daemon runs the
            // command the client asked for and not a string it was handed.
            let mut args: Vec<String> = Vec::new();
            if after > 0 {
                args.push("--after".to_owned());
                args.push(after.to_string());
            }
            if dry_run {
                args.push("--dry-run".to_owned());
            }
            if explain {
                args.push("--explain".to_owned());
            }
            if measure {
                args.push("--measure".to_owned());
            }
            if deep {
                args.push("--deep".to_owned());
            }
            let refs: Vec<&str> = args.iter().map(String::as_str).collect();

            let mut lines = ipc::Lines::new(out);
            let outcome = match open_session(session) {
                Ok(s) => crate::hint(&refs, s, &mut lines),
                // A session that will not open is reported as the command's
                // own failure, so the client sees what the one-shot would
                // have printed — and is *not* cached, so the next request
                // tries again once uictld or the shell is back.
                Err(e) => Err(e),
            };
            // A dependency that died takes the session with it (M5s-d). The
            // held connections are to uictld, gnome-shell and the a11y bus,
            // and any of the three can go away under a daemon that outlives
            // them: uictld is restarted, the extension is reloaded, the a11y
            // bus stops. Keeping a session whose connection is dead means
            // every later hint fails the same way with no route back; a
            // daemon that drops it reconnects on the next keypress and the
            // user never learns there was a problem.
            if let Err(e) = &outcome {
                if let Some(dep) = failed_dependency(&e.to_string()) {
                    let _ = writeln!(
                        lines,
                        "{dep} — dropping the held session; the next hint reconnects"
                    );
                    *session = None;
                }
            }
            lines.finish().map_err(ipc::Error::Io)?;
            let mut out = lines.into_inner();
            let done = Response::Done(outcome.err().map(|e| e.to_string()));
            ipc::send_response(&mut out, &done)
        }
    }
}

/// The session, opened on first need.
///
/// Held across requests — that is the entire point of M5s-b — but never
/// held *broken*: a failure to open leaves the slot empty so the next
/// request retries rather than inheriting a dead connection.
fn open_session(
    slot: &mut Option<crate::Session>,
) -> Result<&mut crate::Session, Box<dyn std::error::Error>> {
    if slot.is_none() {
        *slot = Some(crate::Session::open()?);
    }
    Ok(slot.as_mut().expect("just opened"))
}

/// Which dependency an error blames, when it blames one.
///
/// String matching, and that is worth defending rather than hiding: the
/// three failures arrive as three unrelated error types from three crates —
/// a `zbus` error, a `muvor_atspi::Error`, a `std::io::Error` from a Unix
/// socket — and the alternative is threading a taxonomy through every layer
/// to answer one question asked in one place. If a message changes, the
/// daemon reconnects one hint later than it might have; nothing breaks.
///
/// M5s-d's criterion is that a dead dependency is *named*, not that it is
/// classified.
fn failed_dependency(message: &str) -> Option<&'static str> {
    let m = message.to_ascii_lowercase();
    if m.contains("uictl") || m.contains("uinput") {
        Some("uictld is not answering")
    } else if m.contains("org.muvor.shell")
        || m.contains("serviceunknown")
        || m.contains("name is not activatable")
    {
        Some(
            "the muvor extension is not there — was gnome-shell restarted, or the extension disabled?",
        )
    } else if m.contains("at-spi") || m.contains("a11y") {
        Some("the accessibility bus is not answering")
    } else {
        None
    }
}

/// Ask the daemon what it is, or `None` if there is nobody there.
pub fn ping() -> Option<String> {
    let mut s = UnixStream::connect(ipc::socket_path()).ok()?;
    ipc::send_request(&mut s, &Request::Ping).ok()?;
    match ipc::read_response(&mut s.try_clone().ok()?) {
        Ok(Response::Pong { version }) => Some(version),
        _ => None,
    }
}

/// Run a request on the daemon, printing what it prints.
///
/// `None` means there is no daemon — **not** that the command failed. The
/// caller runs it in-process instead, which is what keeps `muvor hint`
/// working on a machine where nothing has been set up, and what keeps every
/// §5.2 measurement comparable across this change.
pub fn run_remote(request: &Request, out: &mut dyn Write) -> Option<Fallible> {
    let mut stream = UnixStream::connect(ipc::socket_path()).ok()?;
    if ipc::send_request(&mut stream, request).is_err() {
        return None;
    }

    let mut reader = match stream.try_clone() {
        Ok(r) => r,
        Err(_) => return None,
    };
    loop {
        match ipc::read_response(&mut reader) {
            Ok(Response::Line(l)) => {
                if writeln!(out, "{l}").is_err() {
                    return Some(Ok(()));
                }
            }
            Ok(Response::Done(None)) => return Some(Ok(())),
            Ok(Response::Done(Some(e))) => return Some(Err(e.into())),
            Ok(Response::Pong { .. }) => {}
            // The daemon died mid-command. Say so rather than reporting the
            // half-finished command as a success: an overlay may still be up,
            // and the extension's deadman is what ends it (§5.1).
            Err(ipc::Error::Closed) => {
                return Some(Err(
                    "the muvor daemon closed the connection mid-command".into()
                ));
            }
            Err(e) => return Some(Err(Box::new(e))),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The three dependencies a daemon outlives, in the words they actually
    /// fail with. Taken from real messages, not invented for the test.
    #[test]
    fn each_dependency_is_named_from_its_own_error() {
        assert_eq!(
            failed_dependency("uictl socket: connection refused"),
            Some("uictld is not answering")
        );
        assert!(failed_dependency("org.muvor.Shell: ServiceUnknown").is_some());
        assert_eq!(
            failed_dependency("at-spi: 'targets' did not answer in 5s"),
            Some("the accessibility bus is not answering")
        );
    }

    /// An error that blames nothing in particular must not cost the session.
    /// Dropping connections on every failure would turn "no targets in this
    /// window" into a reconnect, and M5s-b exists to stop reconnecting.
    #[test]
    fn an_ordinary_failure_keeps_the_session() {
        assert_eq!(failed_dependency("no targets in this window"), None);
        assert_eq!(failed_dependency("the overlay reported 'zz'"), None);
    }

    /// The fault this task exists to fix: a client that connects and sends
    /// nothing must not freeze `handle` forever — it must give up inside
    /// `REQUEST_TIMEOUT` and return an error, not hang the thread the accept
    /// loop runs on.
    #[test]
    fn a_silent_client_is_dropped_within_the_timeout() {
        let (accepted, _peer_kept_open) = UnixStream::pair().expect("socketpair");
        let start = std::time::Instant::now();
        let result = handle(accepted, &mut None);
        let elapsed = start.elapsed();
        assert!(
            result.is_err(),
            "a silent client must not be read as success"
        );
        assert!(
            elapsed < std::time::Duration::from_secs(3),
            "took {elapsed:?}, longer than the 2 s timeout allows"
        );
    }

    /// The timeout must not cost the ordinary case anything: a client that
    /// sends a real request still gets a real answer, with no session
    /// needed for `Ping`.
    #[test]
    fn a_prompt_ping_is_still_answered() {
        let (accepted, mut peer) = UnixStream::pair().expect("socketpair");
        ipc::send_request(&mut peer, &Request::Ping).expect("send Ping");

        handle(accepted, &mut None).expect("Ping must succeed with no session");

        match ipc::read_response(&mut peer).expect("read Pong") {
            Response::Pong { .. } => {}
            other => panic!("expected Pong, got {other:?}"),
        }
    }

    /// A refusal ends as `Ok(())`, so the outcome alone cannot say what
    /// happened: the record must carry the transcript and both pointers.
    #[test]
    fn a_hint_record_keeps_the_transcript_and_both_pointers() {
        let r = hint_record(
            "T",
            Some((10, 20)),
            None,
            "finished",
            b"typed            ab\nREFUSED \xe2\x80\x94 nothing was clicked.\n",
        );
        assert_eq!(
            r,
            "=== T  hotkey hint finished\n\
             pointer          before 10,20  after unknown\n\
             typed            ab\n\
             REFUSED — nothing was clicked.\n"
        );
    }

    #[test]
    fn utc_stamp_is_the_civil_date() {
        let at = |s: u64, ms: u64| {
            utc_stamp(
                std::time::UNIX_EPOCH
                    + std::time::Duration::from_secs(s)
                    + std::time::Duration::from_millis(ms),
            )
        };
        assert_eq!(at(0, 0), "1970-01-01T00:00:00.000Z");
        // A leap day, and the last second of a year.
        assert_eq!(at(951_782_400, 7), "2000-02-29T00:00:00.007Z");
        assert_eq!(at(1_798_761_599, 999), "2026-12-31T23:59:59.999Z");
    }

    #[test]
    fn the_hint_log_appends_rotates_and_is_owner_only() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("muvor-hintlog-{}", std::process::id()));
        let path = dir.join("hints.txt");
        append_rotating(&path, "one\n", 6).expect("first");
        append_rotating(&path, "two\n", 6).expect("second");
        // 8 bytes now, past the 6 allowed: the next record starts a new file.
        append_rotating(&path, "three\n", 6).expect("third");
        let now = std::fs::read_to_string(&path).expect("read");
        let old = std::fs::read_to_string(dir.join("hints.txt.1")).expect("read .1");
        let mode = std::fs::metadata(&path).expect("stat").permissions().mode() & 0o777;
        std::fs::remove_dir_all(&dir).expect("cleanup");
        assert_eq!(old, "one\ntwo\n");
        assert_eq!(now, "three\n");
        assert_eq!(mode, 0o600, "hint log mode {mode:o}");
    }

    /// The socket makes muvor click, so it must not be connectable by other
    /// users even where its directory is shared (`/tmp`, the fallback).
    #[test]
    fn the_socket_is_owner_only() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("muvor-sock-mode-{}", std::process::id()));
        std::fs::create_dir_all(&dir).expect("temp dir");
        let path = dir.join("muvor.sock");
        let _listener = bind_private(&path).expect("bind");
        let mode = std::fs::metadata(&path).expect("stat").permissions().mode() & 0o777;
        std::fs::remove_dir_all(&dir).expect("cleanup");
        assert_eq!(mode, 0o600, "socket mode {mode:o}");
    }
}
