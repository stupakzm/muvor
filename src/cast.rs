//! One frame of the screen through mutter's ScreenCast, raw (§5.4b's other road).
//!
//! The shell's `Capture` has to encode a PNG on the compositor's side,
//! and that encode is most of a hint: 120-350 ms at 1080p by content
//! (measured 12-14; a playing video is the slow end). A ScreenCast stream
//! hands over the pixels uncompressed: a session per hint, set up and torn
//! down around one frame, took 40-90 ms in all (12-14, a draft probe).
//! GNOME shows its screen-sharing icon for exactly that long.
//!
//! Pixels are copied out of the stream's buffer into a frame that lives as
//! long as the hint, like the PNG they replace, and are never kept.

use crate::frame::Rgb;
use pipewire as pw;
use pw::spa;
use std::collections::HashMap;
use std::time::Duration;

const MUTTER: &str = "org.gnome.Mutter.ScreenCast";
/// The whole of what a hint waits for a frame before using the PNG road.
const DEADLINE: Duration = Duration::from_millis(500);

/// One frame and where its `0,0` is on screen, in logical pixels.
pub struct Shot {
    pub rgb: Rgb,
    pub origin: (i32, i32),
    /// The monitor's size in logical pixels: a frame of another size was
    /// scaled, and a caller that maps pixels to clicks must not use it.
    pub logical: (i32, i32),
}

/// The primary monitor, now. Errors say what failed; the caller has the
/// PNG road for every one of them.
pub fn grab() -> Result<Shot, String> {
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|e| format!("cast: runtime: {e}"))?;
    rt.block_on(grab_async())
}

async fn grab_async() -> Result<Shot, String> {
    let e = |what: &'static str| move |err: zbus::Error| format!("cast: {what}: {err}");
    let conn = zbus::Connection::session()
        .await
        .map_err(e("session bus"))?;
    let root = zbus::Proxy::new(&conn, MUTTER, "/org/gnome/Mutter/ScreenCast", MUTTER)
        .await
        .map_err(e("ScreenCast"))?;
    let session_path: zbus::zvariant::OwnedObjectPath = root
        .call(
            "CreateSession",
            &(HashMap::<&str, zbus::zvariant::Value>::new(),),
        )
        .await
        .map_err(e("CreateSession"))?;
    let session = zbus::Proxy::new(&conn, MUTTER, session_path, format!("{MUTTER}.Session"))
        .await
        .map_err(e("session"))?;
    let result = record(&conn, &session).await;
    // Stopped whatever happened: a session left running keeps the sharing
    // icon up, which is the one visible trace this must never leave.
    let stopped = session.call_method("Stop", &()).await;
    let shot = result?;
    stopped.map_err(e("Stop"))?;
    Ok(shot)
}

async fn record(conn: &zbus::Connection, session: &zbus::Proxy<'_>) -> Result<Shot, String> {
    use futures_lite::StreamExt;
    let e = |what: &'static str| move |err: zbus::Error| format!("cast: {what}: {err}");
    // Cursor hidden (0): the detector wants the screen, not the pointer.
    let mut opts = HashMap::new();
    opts.insert("cursor-mode", zbus::zvariant::Value::U32(0));
    let stream_path: zbus::zvariant::OwnedObjectPath = session
        .call("RecordMonitor", &("", opts))
        .await
        .map_err(e("RecordMonitor"))?;
    let stream = zbus::Proxy::new(conn, MUTTER, stream_path, format!("{MUTTER}.Stream"))
        .await
        .map_err(e("stream"))?;
    // Subscribed before Start: a signal sent before the stream is open is
    // not queued for it, and the node id arrives exactly once.
    let mut added = stream
        .receive_signal("PipeWireStreamAdded")
        .await
        .map_err(e("subscribe"))?;
    session
        .call_method("Start", &())
        .await
        .map_err(e("Start"))?;
    let msg = tokio::time::timeout(DEADLINE, added.next())
        .await
        .map_err(|_| "cast: no PipeWire stream within the deadline".to_owned())?
        .ok_or("cast: the signal stream ended")?;
    let (node,): (u32,) = msg
        .body()
        .deserialize()
        .map_err(|err| format!("cast: PipeWireStreamAdded: {err}"))?;
    let params: HashMap<String, zbus::zvariant::OwnedValue> = stream
        .get_property("Parameters")
        .await
        .map_err(|err| format!("cast: Parameters: {err}"))?;
    let pair = |k: &str| -> Result<(i32, i32), String> {
        let v = params.get(k).ok_or(format!("cast: no {k} in Parameters"))?;
        <(i32, i32)>::try_from(v.try_clone().map_err(|err| format!("cast: {k}: {err}"))?)
            .map_err(|err| format!("cast: {k}: {err}"))
    };
    let (origin, logical) = (pair("position")?, pair("size")?);
    let rgb = tokio::task::spawn_blocking(move || one_frame(node))
        .await
        .map_err(|err| format!("cast: frame thread: {err}"))??;
    Ok(Shot {
        rgb,
        origin,
        logical,
    })
}

/// The pixel orders mutter offers that this reads: [r, g, b] positions in
/// a 4-byte pixel.
fn order(f: spa::param::video::VideoFormat) -> Option<[usize; 3]> {
    use spa::param::video::VideoFormat as F;
    match f {
        F::BGRx | F::BGRA => Some([2, 1, 0]),
        F::RGBx | F::RGBA => Some([0, 1, 2]),
        _ => None,
    }
}

/// A 4-byte-per-pixel frame with `stride` bytes per row from `offset`, as
/// packed RGB.
fn to_rgb(
    data: &[u8],
    w: usize,
    h: usize,
    stride: usize,
    offset: usize,
    rgb: [usize; 3],
) -> Option<Rgb> {
    let mut pixels = Vec::with_capacity(w * h * 3);
    for y in 0..h {
        let row = data.get(offset + y * stride..offset + y * stride + w * 4)?;
        for px in row.chunks_exact(4) {
            pixels.extend([px[rgb[0]], px[rgb[1]], px[rgb[2]]]);
        }
    }
    Some(Rgb { pixels, w, h })
}

fn one_frame(node: u32) -> Result<Rgb, String> {
    let e = |what: &'static str| move |err: pw::Error| format!("cast: {what}: {err}");
    pw::init();
    let mainloop = pw::main_loop::MainLoopRc::new(None).map_err(e("main loop"))?;
    let context = pw::context::ContextRc::new(&mainloop, None).map_err(e("context"))?;
    let core = context.connect_rc(None).map_err(e("connect"))?;
    let stream = pw::stream::StreamBox::new(
        &core,
        "muvor-cast",
        pw::properties::properties! {
            *pw::keys::MEDIA_TYPE => "Video",
            *pw::keys::MEDIA_CATEGORY => "Capture",
            *pw::keys::MEDIA_ROLE => "Screen",
        },
    )
    .map_err(e("stream"))?;

    struct State {
        format: spa::param::video::VideoInfoRaw,
        frame: Option<Result<Rgb, String>>,
    }
    let state = std::rc::Rc::new(std::cell::RefCell::new(State {
        format: Default::default(),
        frame: None,
    }));
    let (s1, s2) = (state.clone(), state.clone());
    let quit = mainloop.clone();
    let _listener = stream
        .add_local_listener::<()>()
        .param_changed(move |_, _, id, param| {
            if id != spa::param::ParamType::Format.as_raw() {
                return;
            }
            if let Some(p) = param {
                // A format that does not parse leaves the size at zero,
                // and the frame below says so rather than guessing.
                let _ = s1.borrow_mut().format.parse(p);
            }
        })
        .process(move |stream, _| {
            let Some(mut buffer) = stream.dequeue_buffer() else {
                return;
            };
            let mut st = s2.borrow_mut();
            if st.frame.is_some() {
                return;
            }
            let (f, size) = (st.format.format(), st.format.size());
            let Some(data) = buffer.datas_mut().first_mut() else {
                return;
            };
            let (stride, offset) = (data.chunk().stride(), data.chunk().offset());
            let got = match (order(f), data.data()) {
                (None, _) => Err(format!("cast: unreadable pixel format {f:?}")),
                (_, None) => Err("cast: the buffer is not mapped".to_owned()),
                (Some(o), Some(bytes)) => to_rgb(
                    bytes,
                    size.width as usize,
                    size.height as usize,
                    stride.max(0) as usize,
                    offset as usize,
                    o,
                )
                .ok_or_else(|| {
                    format!(
                        "cast: a {}x{} frame does not fit its buffer",
                        size.width, size.height
                    )
                }),
            };
            st.frame = Some(got);
            quit.quit();
        })
        .register()
        .map_err(e("listener"))?;

    use spa::param::video::VideoFormat as F;
    let obj = spa::pod::object!(
        spa::utils::SpaTypes::ObjectParamFormat,
        spa::param::ParamType::EnumFormat,
        spa::pod::property!(
            spa::param::format::FormatProperties::MediaType,
            Id,
            spa::param::format::MediaType::Video
        ),
        spa::pod::property!(
            spa::param::format::FormatProperties::MediaSubtype,
            Id,
            spa::param::format::MediaSubtype::Raw
        ),
        spa::pod::property!(
            spa::param::format::FormatProperties::VideoFormat,
            Choice,
            Enum,
            Id,
            F::BGRx,
            F::BGRx,
            F::BGRA,
            F::RGBx,
            F::RGBA
        ),
    );
    let bytes = spa::pod::serialize::PodSerializer::serialize(
        std::io::Cursor::new(Vec::new()),
        &spa::pod::Value::Object(obj),
    )
    .map_err(|err| format!("cast: format pod: {err:?}"))?
    .0
    .into_inner();
    let mut params = [spa::pod::Pod::from_bytes(&bytes).ok_or("cast: format pod does not parse")?];
    stream
        .connect(
            spa::utils::Direction::Input,
            Some(node),
            pw::stream::StreamFlags::AUTOCONNECT | pw::stream::StreamFlags::MAP_BUFFERS,
            &mut params,
        )
        .map_err(e("stream connect"))?;

    let timeout = mainloop.clone();
    let timer = mainloop.loop_().add_timer(move |_| timeout.quit());
    timer.update_timer(Some(DEADLINE), None);
    mainloop.run();
    let frame = state.borrow_mut().frame.take();
    frame.unwrap_or_else(|| Err("cast: no frame within the deadline".to_owned()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bgrx_rows_with_padding_become_packed_rgb() {
        // 2x2 BGRx, 12 bytes a row (4 of padding), 3 bytes before the frame.
        let mut data = vec![9u8; 3];
        data.extend([1, 2, 3, 0, 4, 5, 6, 0, 7, 7, 7, 7]);
        data.extend([10, 20, 30, 0, 40, 50, 60, 0, 7, 7, 7, 7]);
        let rgb = to_rgb(&data, 2, 2, 12, 3, [2, 1, 0]).expect("fits");
        assert_eq!(rgb.pixels, vec![3, 2, 1, 6, 5, 4, 30, 20, 10, 60, 50, 40]);
        assert_eq!((rgb.w, rgb.h), (2, 2));
    }

    #[test]
    fn a_frame_larger_than_its_buffer_is_refused() {
        assert!(to_rgb(&[0u8; 15], 2, 2, 8, 0, [0, 1, 2]).is_none());
    }
}
