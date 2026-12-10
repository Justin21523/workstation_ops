// realclip: paste text through the Wayland selection WITHOUT leaving a trace in Klipper history, and restore the owner's selection.
//
// usage: realclip paste        (UTF-8 text on stdin up to EOF; control pipe on fd 3)
//   1. snapshots EVERY mime type + content of the current selection in memory (total cap 64 MB; over -> exit 3, fail closed, nothing touched)
//   2. owns the selection with text/plain;charset=utf-8, UTF8_STRING, text/plain, STRING and x-kde-passwordManagerHint=secret
//      (Klipper does not record items carrying that hint), prints "READY" on stdout
//   3. the caller sends ctrl+v, then writes "DONE\n" on fd 3 (or 8 s pass) -> the saved selection is put back with all its mime types;
//      prints "RESTORED <n_types> <bytes>" and keeps serving the restored selection until another client takes it, then exits 0.
// C2 final: before touching the selection the snapshot is written to ~/.local/state/real-desktop/clip_pending/<id>/ (dir 700, files 600,
//   total <= 64 MB) plus a PENDING marker; it is removed after a normal restore. SIGTERM/SIGINT/SIGHUP -> restore (through a detached
//   `realclip --recover --force` holder, because a selection dies with its owner) and exit.
//   `realclip --recover [--force]`: if a PENDING marker of a dead paste exists, put the ORIGINAL (oldest) selection back, delete the markers, keep serving it.
// Protocol: ext-data-control-v1 (KWin offers ext_data_control_manager_v1).
use std::collections::HashMap;
use std::io::{Read, Write};
use std::os::fd::{AsFd, FromRawFd, OwnedFd};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use wayland_client::protocol::{wl_registry, wl_seat};
use wayland_client::{event_created_child, Connection, Dispatch, Proxy, QueueHandle};
use wayland_protocols::ext::data_control::v1::client::{
    ext_data_control_device_v1::{self, ExtDataControlDeviceV1},
    ext_data_control_manager_v1::ExtDataControlManagerV1,
    ext_data_control_offer_v1::{self, ExtDataControlOfferV1},
    ext_data_control_source_v1::{self, ExtDataControlSourceV1},
};

macro_rules! say {
    ($($a:tt)*) => {{
        // never panic on a closed stdout (the caller may have been killed): the restore must still happen
        let _ = writeln!(std::io::stdout(), $($a)*);
    }};
}
fn dbg(msg: &str) {
    if let Ok(f) = std::env::var("REALCLIP_LOG") {
        if let Ok(mut fh) = std::fs::OpenOptions::new().create(true).append(true).open(f) {
            let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
            let _ = writeln!(fh, "{:.3} pid={} {}", t, std::process::id(), msg);
        }
    }
}
const CAP: usize = 64 * 1024 * 1024;
static SIG: AtomicBool = AtomicBool::new(false);
extern "C" fn on_sig(_: libc::c_int) {
    SIG.store(true, Ordering::SeqCst);
}
fn install_signals() {
    unsafe {
        let mut sa: libc::sigaction = std::mem::zeroed();
        sa.sa_sigaction = on_sig as usize;
        sa.sa_flags = 0; // no SA_RESTART: poll() must return EINTR
        libc::sigemptyset(&mut sa.sa_mask);
        for sig in [libc::SIGTERM, libc::SIGINT, libc::SIGHUP] {
            libc::sigaction(sig, &sa, std::ptr::null_mut());
        }
    }
}
fn state_root() -> PathBuf {
    if let Ok(p) = std::env::var("REALCLIP_STATE") {
        return PathBuf::from(p);
    }
    PathBuf::from(std::env::var("HOME").unwrap_or_default()).join(".local/state/real-desktop/clip_pending")
}
fn mkdir700(p: &std::path::Path) {
    use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
    let _ = std::fs::DirBuilder::new().recursive(true).mode(0o700).create(p);
    let _ = std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o700));
}
fn write600(p: &std::path::Path, data: &[u8]) {
    use std::os::unix::fs::OpenOptionsExt;
    let mut f = std::fs::OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(p).unwrap_or_else(|e| fail(6, &format!("snapshot write {}: {e}", p.display())));
    f.write_all(data).unwrap_or_else(|e| fail(6, &format!("snapshot write: {e}")));
    let _ = f.sync_all();
}
/// snapshot on disk BEFORE the selection is touched; the PENDING marker is written last
fn write_snapshot(saved: &HashMap<String, Vec<u8>>) -> PathBuf {
    let root = state_root();
    mkdir700(&root);
    let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let dir = root.join(format!("{:020}_{}", nanos, std::process::id()));
    mkdir700(&dir);
    let mut idx = String::new();
    for (i, (m, d)) in saved.iter().enumerate() {
        write600(&dir.join(format!("{i}.bin")), d);
        idx.push_str(&format!("{i}\t{m}\n"));
    }
    write600(&dir.join("index"), idx.as_bytes());
    write600(&dir.join("PENDING"), format!("{}\n", std::process::id()).as_bytes());
    dir
}
fn load_snapshot(dir: &std::path::Path) -> HashMap<String, Vec<u8>> {
    let mut out = HashMap::new();
    for line in std::fs::read_to_string(dir.join("index")).unwrap_or_default().lines() {
        if let Some((i, m)) = line.split_once('\t') {
            if let Ok(d) = std::fs::read(dir.join(format!("{i}.bin"))) {
                out.insert(m.to_string(), d);
            }
        }
    }
    out
}
fn pid_alive(pid: i32) -> bool {
    pid > 0 && unsafe { libc::kill(pid, 0) } == 0
}

#[derive(Default)]
struct App {
    manager: Option<ExtDataControlManagerV1>,
    seat: Option<wl_seat::WlSeat>,
    offers: HashMap<u32, Vec<String>>,
    selection: Option<Option<ExtDataControlOfferV1>>,
    final_cancelled: bool,
}

struct SrcData {
    data: Arc<HashMap<String, Vec<u8>>>,
    is_final: bool,
}

impl Dispatch<wl_registry::WlRegistry, ()> for App {
    fn event(s: &mut Self, reg: &wl_registry::WlRegistry, ev: wl_registry::Event, _: &(), _: &Connection, qh: &QueueHandle<Self>) {
        if let wl_registry::Event::Global { name, interface, version } = ev {
            if interface == "ext_data_control_manager_v1" {
                s.manager = Some(reg.bind(name, version.min(1), qh, ()));
            } else if interface == "wl_seat" && s.seat.is_none() {
                s.seat = Some(reg.bind(name, version.min(7), qh, ()));
            }
        }
    }
}
impl Dispatch<wl_seat::WlSeat, ()> for App {
    fn event(_: &mut Self, _: &wl_seat::WlSeat, _: wl_seat::Event, _: &(), _: &Connection, _: &QueueHandle<Self>) {}
}
impl Dispatch<ExtDataControlManagerV1, ()> for App {
    fn event(_: &mut Self, _: &ExtDataControlManagerV1, _: <ExtDataControlManagerV1 as Proxy>::Event, _: &(), _: &Connection, _: &QueueHandle<Self>) {}
}
impl Dispatch<ExtDataControlDeviceV1, ()> for App {
    fn event(s: &mut Self, _: &ExtDataControlDeviceV1, ev: ext_data_control_device_v1::Event, _: &(), _: &Connection, _: &QueueHandle<Self>) {
        match ev {
            ext_data_control_device_v1::Event::DataOffer { id } => {
                s.offers.insert(id.id().protocol_id(), Vec::new());
            }
            ext_data_control_device_v1::Event::Selection { id } => {
                s.selection = Some(id);
            }
            _ => {}
        }
    }
    event_created_child!(App, ExtDataControlDeviceV1, [
        ext_data_control_device_v1::EVT_DATA_OFFER_OPCODE => (ExtDataControlOfferV1, ())
    ]);
}
impl Dispatch<ExtDataControlOfferV1, ()> for App {
    fn event(s: &mut Self, o: &ExtDataControlOfferV1, ev: ext_data_control_offer_v1::Event, _: &(), _: &Connection, _: &QueueHandle<Self>) {
        if let ext_data_control_offer_v1::Event::Offer { mime_type } = ev {
            s.offers.entry(o.id().protocol_id()).or_default().push(mime_type);
        }
    }
}
impl Dispatch<ExtDataControlSourceV1, SrcData> for App {
    fn event(s: &mut Self, _: &ExtDataControlSourceV1, ev: ext_data_control_source_v1::Event, d: &SrcData, _: &Connection, _: &QueueHandle<Self>) {
        match ev {
            ext_data_control_source_v1::Event::Send { mime_type, fd } => {
                let data = d.data.get(&mime_type).cloned().unwrap_or_default();
                std::thread::spawn(move || {
                    let mut f = std::fs::File::from(fd);
                    let _ = f.write_all(&data);
                });
            }
            ext_data_control_source_v1::Event::Cancelled => {
                if d.is_final {
                    s.final_cancelled = true;
                }
            }
            _ => {}
        }
    }
}

/// dispatch pending events, then wait up to wait_ms for the wayland socket (or `extra`); true if `extra` became readable
fn pump(q: &mut wayland_client::EventQueue<App>, app: &mut App, wait_ms: i32, extra: Option<&OwnedFd>) -> bool {
    q.dispatch_pending(app).ok();
    let _ = q.flush();
    let mut extra_ready = false;
    if let Some(guard) = q.prepare_read() {
        let wfd = guard.connection_fd();
        let mut fds = vec![rustix::event::PollFd::new(&wfd, rustix::event::PollFlags::IN)];
        if let Some(e) = extra {
            fds.push(rustix::event::PollFd::new(e, rustix::event::PollFlags::IN | rustix::event::PollFlags::HUP));
        }
        let _ = rustix::event::poll(&mut fds, wait_ms);
        extra_ready = fds.len() > 1 && !fds[1].revents().is_empty();
        let wl_ready = !fds[0].revents().is_empty();
        drop(fds);
        if wl_ready {
            let _ = guard.read();
        } else {
            drop(guard);
        }
    } else if let Some(e) = extra {
        // events were already queued: still look at the control pipe (never miss DONE)
        let mut fds = vec![rustix::event::PollFd::new(e, rustix::event::PollFlags::IN | rustix::event::PollFlags::HUP)];
        let _ = rustix::event::poll(&mut fds, 0);
        extra_ready = !fds[0].revents().is_empty();
    }
    q.dispatch_pending(app).ok();
    extra_ready
}

/// Klipper reads our source (hint first, then the text) right after set_selection; taking the source away while it reads makes it record an EMPTY
/// item (found in the C2 final sandbox run). So the source is never given up earlier than SETTLE after it was set.
const SETTLE: Duration = Duration::from_millis(300);
fn settle(t_set: Instant, q: &mut wayland_client::EventQueue<App>, app: &mut App) {
    while t_set.elapsed() < SETTLE {
        pump(q, app, 20, None);
    }
}

/// keep serving requests for SETTLE after a source was taken away (a reader that started just before must not hit a vanishing process: it would record an empty item)
fn drain(q: &mut wayland_client::EventQueue<App>, app: &mut App) {
    let t = Instant::now();
    while t.elapsed() < SETTLE {
        pump(q, app, 20, None);
    }
}

/// realclip --recover [--force]: put the ORIGINAL selection back from the oldest PENDING snapshot, then keep serving it
fn recover() {
    let force = std::env::args().any(|a| a == "--force");
    let root = state_root();
    let mut dirs: Vec<PathBuf> = std::fs::read_dir(&root).map(|rd| rd.filter_map(|e| e.ok()).map(|e| e.path()).filter(|p| p.join("PENDING").exists()).collect()).unwrap_or_default();
    dirs.sort();
    let mut todo = Vec::new();
    for d in dirs {
        let pid: i32 = std::fs::read_to_string(d.join("PENDING")).ok().and_then(|t| t.trim().parse().ok()).unwrap_or(0);
        if !force && pid_alive(pid) && pid != std::process::id() as i32 {
            say!("SKIP paste still running pid {pid}");
            continue;
        }
        todo.push(d);
    }
    if todo.is_empty() {
        say!("NOTHING");
        return;
    }
    let saved = load_snapshot(&todo[0]);
    dbg(&format!("recover: setting selection types={:?}", saved.keys().collect::<Vec<_>>()));   // oldest = the owner's selection before any realclip touched it
    let conn = Connection::connect_to_env().unwrap_or_else(|e| fail(4, &format!("no wayland: {e}")));
    let mut q = conn.new_event_queue::<App>();
    let qh = q.handle();
    let mut app = App::default();
    conn.display().get_registry(&qh, ());
    q.roundtrip(&mut app).ok();
    q.roundtrip(&mut app).ok();
    if app.manager.is_none() || app.seat.is_none() {
        fail(4, "compositor lacks ext_data_control_manager_v1");
    }
    let dev = app.manager.as_ref().unwrap().get_data_device(app.seat.as_ref().unwrap(), &qh, ());
    let nbytes: usize = saved.values().map(|v| v.len()).sum();
    let ntypes = saved.len();
    let mut fsrc = None;
    if saved.is_empty() {
        dev.set_selection(None);
    } else {
        let src = make_source(&app, &qh, Arc::new(saved), true);
        dev.set_selection(Some(&src));
        fsrc = Some(src);
    }
    let _ = q.flush();
    pump(&mut q, &mut app, 150, None);
    for d in &todo {
        let _ = std::fs::remove_dir_all(d);
    }
    say!("RECOVERED {} {}", ntypes, nbytes);
    std::io::stdout().flush().ok();
    if fsrc.is_none() {
        return;
    }
    while !app.final_cancelled {
        pump(&mut q, &mut app, 500, None);
    }
    drain(&mut q, &mut app);
}

/// signal during a paste: the restored selection must outlive us, so a detached holder is started and we leave after it printed RECOVERED
fn recover_detached_and_exit(q: &mut wayland_client::EventQueue<App>, app: &mut App) -> ! {
    dbg("paste: SIGNAL -> detached recover");
    use std::io::BufRead;
    use std::os::unix::process::CommandExt;
    let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("realclip"));
    let mut cmd = std::process::Command::new(exe);
    cmd.args(["--recover", "--force"]).stdin(std::process::Stdio::null()).stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::null());
    unsafe {
        cmd.pre_exec(|| {
            libc::setsid();
            Ok(())
        });
    }
    if let Ok(mut ch) = cmd.spawn() {
        if let Some(o) = ch.stdout.take() {
            let mut line = String::new();
            let _ = std::io::BufReader::new(o).read_line(&mut line);
            say!("SIGNAL {}", line.trim());
        }
    }
    // Klipper may still be reading the source we just lost: keep answering its requests before the process (and its data) disappears
    drain(q, app);
    std::process::exit(143);
}

fn fail(code: i32, msg: &str) -> ! {
    eprintln!("realclip: {}", msg);
    say!("FAIL {}", msg);
    std::process::exit(code);
}

fn make_source(app: &App, qh: &QueueHandle<App>, data: Arc<HashMap<String, Vec<u8>>>, is_final: bool) -> ExtDataControlSourceV1 {
    let src = app.manager.as_ref().unwrap().create_data_source(qh, SrcData { data: data.clone(), is_final });
    for m in data.keys() {
        src.offer(m.clone());
    }
    src
}

/// test helper: realclip hold mime=file [mime=file ...]  -> own the selection with these types (+ x-kde-passwordManagerHint=secret so Klipper does not record it) until cancelled
fn hold() {
    let mut data: HashMap<String, Vec<u8>> = HashMap::new();
    for a in std::env::args().skip(2) {
        let (m, f) = a.rsplit_once('=').unwrap_or_else(|| fail(2, "usage: realclip hold mime=file ..."));
        data.insert(m.to_string(), std::fs::read(f).unwrap_or_else(|e| fail(2, &format!("{f}: {e}"))));
    }
    if std::env::var("REALCLIP_HOLD_NOHINT").is_err() {
        data.insert("x-kde-passwordManagerHint".to_string(), b"secret".to_vec());
    }
    let conn = Connection::connect_to_env().unwrap_or_else(|e| fail(4, &format!("no wayland: {e}")));
    let mut q = conn.new_event_queue::<App>();
    let qh = q.handle();
    let mut app = App::default();
    conn.display().get_registry(&qh, ());
    q.roundtrip(&mut app).ok();
    q.roundtrip(&mut app).ok();
    if app.manager.is_none() || app.seat.is_none() {
        fail(4, "compositor lacks ext_data_control_manager_v1");
    }
    let dev = app.manager.as_ref().unwrap().get_data_device(app.seat.as_ref().unwrap(), &qh, ());
    let src = make_source(&app, &qh, Arc::new(data), true);
    dev.set_selection(Some(&src));
    let _ = q.flush();
    pump(&mut q, &mut app, 100, None);
    say!("HOLDING");
    std::io::stdout().flush().ok();
    while !app.final_cancelled {
        pump(&mut q, &mut app, 500, None);
    }
    drain(&mut q, &mut app);
}

/// realclip watch: log every selection change (mime list only, no data is read) to REALCLIP_LOG until killed
fn watch() {
    let conn = Connection::connect_to_env().unwrap_or_else(|e| fail(4, &format!("no wayland: {e}")));
    let mut q = conn.new_event_queue::<App>();
    let qh = q.handle();
    let mut app = App::default();
    conn.display().get_registry(&qh, ());
    q.roundtrip(&mut app).ok();
    q.roundtrip(&mut app).ok();
    if app.manager.is_none() || app.seat.is_none() {
        fail(4, "compositor lacks ext_data_control_manager_v1");
    }
    let _dev = app.manager.as_ref().unwrap().get_data_device(app.seat.as_ref().unwrap(), &qh, ());
    let mut last: Option<Option<u32>> = None;
    say!("WATCHING");
    std::io::stdout().flush().ok();
    loop {
        pump(&mut q, &mut app, 20, None);
        let cur = match &app.selection { Some(Some(o)) => Some(Some(o.id().protocol_id())), Some(None) => Some(None), None => None };
        if cur != last {
            let desc = match &app.selection {
                Some(Some(o)) => format!("selection types={:?}", app.offers.get(&o.id().protocol_id()).cloned().unwrap_or_default()),
                Some(None) => "selection NONE".to_string(),
                None => "selection unknown".to_string(),
            };
            dbg(&desc);
            last = cur;
        }
    }
}

fn main() {
    if std::env::args().nth(1).as_deref() == Some("watch") {
        return watch();
    }
    if std::env::args().nth(1).as_deref() == Some("hold") {
        return hold();
    }
    if std::env::args().nth(1).as_deref() == Some("--recover") {
        return recover();
    }
    if std::env::args().nth(1).as_deref() != Some("paste") {
        eprintln!("usage: realclip paste   (text on stdin; fd 3 receives DONE)");
        std::process::exit(2);
    }
    install_signals();
    let mut text = Vec::new();
    std::io::stdin().read_to_end(&mut text).unwrap();
    if std::str::from_utf8(&text).is_err() {
        fail(2, "stdin is not valid UTF-8");
    }
    let conn = Connection::connect_to_env().unwrap_or_else(|e| fail(4, &format!("no wayland: {e}")));
    let mut q = conn.new_event_queue::<App>();
    let qh = q.handle();
    let mut app = App::default();
    conn.display().get_registry(&qh, ());
    q.roundtrip(&mut app).ok();
    q.roundtrip(&mut app).ok();
    if app.manager.is_none() || app.seat.is_none() {
        fail(4, "compositor lacks ext_data_control_manager_v1");
    }
    let dev = app.manager.as_ref().unwrap().get_data_device(app.seat.as_ref().unwrap(), &qh, ());
    let t0 = Instant::now();
    while app.selection.is_none() && t0.elapsed() < Duration::from_secs(3) {
        pump(&mut q, &mut app, 100, None);
    }
    // ---- 1. snapshot every mime type of the current selection
    // C2F root cause of the empty Klipper entry: an owner that dies (or a selection that changes) while we read gives EOF/0 bytes, and publishing that
    // empty text without the hint makes Klipper record an empty item. So: re-snapshot if the selection changed during the read, drop empty data.
    let mut attempt = 0;
    let saved: HashMap<String, Vec<u8>> = loop {
    attempt += 1;
    let mut saved: HashMap<String, Vec<u8>> = HashMap::new();
    let mut total = 0usize;
    let mut sel_id: Option<u32> = None;
    if let Some(Some(offer)) = app.selection.clone() {
        sel_id = Some(offer.id().protocol_id());
        let mimes = app.offers.get(&offer.id().protocol_id()).cloned().unwrap_or_default();
        for m in mimes {
            let (rd, wr) = rustix::pipe::pipe_with(rustix::pipe::PipeFlags::CLOEXEC).unwrap();
            offer.receive(m.clone(), wr.as_fd());
            drop(wr);
            let _ = q.flush();
            let fl = rustix::fs::fcntl_getfl(&rd).unwrap();
            rustix::fs::fcntl_setfl(&rd, fl | rustix::fs::OFlags::NONBLOCK).unwrap();
            let mut f = std::fs::File::from(rd);
            let mut buf = Vec::new();
            let start = Instant::now();
            loop {
                pump(&mut q, &mut app, 20, None);
                let mut chunk = vec![0u8; 65536];
                match f.read(&mut chunk) {
                    Ok(0) => break,
                    Ok(n) => {
                        buf.extend_from_slice(&chunk[..n]);
                        total += n;
                        if total > CAP {
                            fail(3, "clipboard larger than 64 MB: refusing to paste (fail closed)");
                        }
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {}
                    Err(_) => break,
                }
                if SIG.load(Ordering::SeqCst) {
                    std::process::exit(143); // nothing touched yet, nothing to restore
                }
                if start.elapsed() > Duration::from_secs(4) {
                    fail(5, &format!("selection owner did not deliver {m} in time: refusing (fail closed)"));
                }
            }
            saved.insert(m, buf);
        }
    }
    pump(&mut q, &mut app, 40, None);
    let now_id = match &app.selection { Some(Some(o)) => Some(o.id().protocol_id()), _ => None };
    if now_id == sel_id {
        saved.retain(|_, v| !v.is_empty());
        break saved;
    }
    if attempt >= 4 {
        fail(5, "selection kept changing during the snapshot: refusing (fail closed)");
    }
    };
    dbg(&format!("paste: snapshot types={:?} bytes={}", saved.keys().collect::<Vec<_>>(), saved.values().map(|v| v.len()).sum::<usize>()));
    let sdir = write_snapshot(&saved); // durable BEFORE we touch the selection; marker included
    // ---- 2. own the selection with the text (+ password manager hint so Klipper does not record it)
    let mut tdata: HashMap<String, Vec<u8>> = HashMap::new();
    for m in ["text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "STRING"] {
        tdata.insert(m.to_string(), text.clone());
    }
    tdata.insert("x-kde-passwordManagerHint".to_string(), b"secret".to_vec());
    let src = make_source(&app, &qh, Arc::new(tdata), false);
    dev.set_selection(Some(&src));
    let t_set = Instant::now();
    dbg("paste: set text source");
    let _ = q.flush();
    pump(&mut q, &mut app, 50, None);
    say!("READY");
    std::io::stdout().flush().ok();
    // ---- 3. wait for DONE on fd 3 (or 8 s)
    let ctl = unsafe { OwnedFd::from_raw_fd(3) };
    let t1 = Instant::now();
    let mut done = false;
    let mut cbuf = [0u8; 16];
    while !done && t1.elapsed() < Duration::from_secs(8) {
        if SIG.load(Ordering::SeqCst) {
            settle(t_set, &mut q, &mut app);
            recover_detached_and_exit(&mut q, &mut app);
        }
        if pump(&mut q, &mut app, 50, Some(&ctl)) {
            let n = rustix::io::read(&ctl, &mut cbuf).unwrap_or(0);
            if n == 0 || cbuf[..n].contains(&b'D') {
                done = true;
            }
        }
    }
    settle(t_set, &mut q, &mut app);
    dbg("paste: restoring original");
    // ---- restore the original selection with all its mime types
    let nbytes: usize = saved.values().map(|v| v.len()).sum();
    let ntypes = saved.len();
    if saved.is_empty() {
        dev.set_selection(None);
        let _ = q.flush();
        pump(&mut q, &mut app, 100, None);
        let _ = std::fs::remove_dir_all(&sdir);
        say!("RESTORED 0 0");
        std::io::stdout().flush().ok();
        return;
    }
    let saved = Arc::new(saved);
    let fsrc = make_source(&app, &qh, saved.clone(), true);
    dev.set_selection(Some(&fsrc));
    let _ = q.flush();
    pump(&mut q, &mut app, 100, None);
    let _ = std::fs::remove_dir_all(&sdir);
    say!("RESTORED {} {}", ntypes, nbytes);
    std::io::stdout().flush().ok();
    while !app.final_cancelled {
        pump(&mut q, &mut app, 500, None);
        if SIG.load(Ordering::SeqCst) {
            // the restored selection must outlive us: durable snapshot again + detached holder
            write_snapshot(&saved);
            recover_detached_and_exit(&mut q, &mut app);
        }
    }
    drain(&mut q, &mut app);
}
