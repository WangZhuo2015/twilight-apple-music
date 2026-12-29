// The launcher supplies an exclusive, portrait RGBA8888 plane as an inherited descriptor.
// Touch events arrive in logical coordinates. No device discovery here.
use super::*;
use std::{
    fs::File,
    io::{BufRead, Write},
    os::fd::FromRawFd,
};
fn channel(name: &str) -> File {
    let fd: i32 = std::env::var(name).unwrap().parse().unwrap();
    assert!(fd >= 3);
    // Launcher sends one uniquely owned inherited descriptor per channel.
    unsafe { File::from_raw_fd(fd) }
}
const WIDTH: usize = 800;
const HEIGHT: usize = 1280;
const FRAME: usize = WIDTH * HEIGHT * 4;
const STEP: Duration = Duration::from_nanos(16_666_667);
fn blit(dst: &mut [u8], src: &[u8]) {
    assert_eq!(dst.len() / 4, src.len() / 3);
    let mut i = 0;
    #[cfg(target_arch = "aarch64")]
    // Each iteration consumes exactly 16 packed RGB pixels and writes
    // 16 opaque RGBA pixels. Both slices are bounded by the damage row.
    unsafe {
        use std::arch::aarch64::*;
        while i + 16 <= dst.len() / 4 {
            let rgb = vld3q_u8(src.as_ptr().add(i * 3));
            vst4q_u8(
                dst.as_mut_ptr().add(i * 4),
                uint8x16x4_t(rgb.0, rgb.1, rgb.2, vdupq_n_u8(255)),
            );
            i += 16;
        }
    }
    for (d, s) in dst[i * 4..]
        .chunks_exact_mut(4)
        .zip(src[i * 3..].chunks_exact(3))
    {
        d.copy_from_slice(&[s[0], s[1], s[2], 255]);
    }
}
// Crossfade the previous committed surface. Slint keeps its opaque, reusable
// buffer untouched. Do one full final copy even when the last tick is idle.
fn dissolve(out: &mut [u8], old: &[u8], new: &[u8], a: u8) {
    assert_eq!(out.len(), old.len());
    assert_eq!(out.len(), new.len());
    let mut i = 0;
    #[cfg(target_arch = "aarch64")]
    // Load and store complete 16-byte chunks only. Each lane is a convex
    // combination of two bytes in 16 bits with rounding on narrow.
    unsafe {
        use std::arch::aarch64::*;
        let l = vdup_n_u8(255 - a);
        let r = vdup_n_u8(a);
        while i + 16 <= out.len() {
            let x = vld1q_u8(old.as_ptr().add(i));
            let y = vld1q_u8(new.as_ptr().add(i));
            let lo = vmlal_u8(vmull_u8(vget_low_u8(x), l), vget_low_u8(y), r);
            let hi = vmlal_u8(vmull_u8(vget_high_u8(x), l), vget_high_u8(y), r);
            vst1q_u8(
                out.as_mut_ptr().add(i),
                vcombine_u8(vrshrn_n_u16::<8>(lo), vrshrn_n_u16::<8>(hi)),
            );
            i += 16;
        }
    }
    for j in i..out.len() {
        out[j] = ((old[j] as u16 * (255 - a) as u16 + new[j] as u16 * a as u16 + 128) >> 8) as u8;
    }
}
struct Film {
    bytes: Vec<u8>,
    log: String,
    capture: bool,
}
impl Film {
    fn add(&mut self, t: u64, src: &[u8]) {
        if !self.capture || self.bytes.len() + 192008 > self.bytes.capacity() {
            return;
        }
        self.bytes.extend_from_slice(&t.to_le_bytes());
        for row in src.chunks_exact(WIDTH * 3).step_by(4) {
            for p in row.chunks_exact(12) {
                self.bytes.extend_from_slice(&p[..3]);
            }
        }
    }
}
fn gesture() -> Vec<(u64, u8, f32, f32)> {
    let mut result = Vec::new();
    for (ms, x, y, dy, len) in [
        (350, 862., 618., -444., 1200),
        (2060, 454., 735., 0., 65),
        (2860, 837., 533., 0., 60),
        (3610, 1130., 70., 0., 60),
        (4140, 420., 655., 0., 65),
        (4930, 187., 655., 0., 65),
        (5620, 1070., 70., 0., 65),
        (6280, 256., 175., 185., 240),
        (7180, 355., 732., -182., 225),
        (8150, 1190., 70., 0., 65),
    ] {
        result.push((ms, 0, x, y));
        if dy != 0. {
            for d in (16..len).step_by(16) {
                result.push((ms + d, 1, x, y + dy * d as f32 / len as f32));
            }
        }
        result.push((ms + len, 2, x, y + dy));
    }
    result
}
pub fn run(review: bool, record: bool, trace: bool) {
    assert!(
        review || !(record || trace),
        "Capture is restricted to anonymous review mode"
    );
    // The framebuffer is passed by the launcher. It keeps the display lease for the
    // entire child lifetime, validates stride and restores the prior image.
    let fd = channel("TWILIGHT_PLANE");
    let mut plane = unsafe { memmap2::MmapOptions::new().len(FRAME).map_mut(&fd).unwrap() };
    #[cfg(target_os = "linux")]
    fonts();
    let win = MinimalSoftwareWindow::new(RepaintBufferType::ReusedBuffer);
    platform::set_platform(Box::new(Display(win.clone()))).unwrap();
    let ui = Player::new().unwrap();
    ui.set_direct_paint(true);
    win.set_size(PhysicalSize::new(1280, 800));
    let (state, _timer) = setup(&ui, None);
    if review {
        apply(&ui, &mut state.borrow_mut(), &fixture());
    }
    let mut client = (!review).then(|| crate::remote::Client::connect(&ui));
    ui.show().unwrap();
    let mut screen = Surface {
        w: win,
        buf: SharedPixelBuffer::new(800, 1280),
        rot: true,
    };
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines().map_while(Result::ok) {
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    let mut events = gesture().into_iter().peekable();
    let mut film = Film {
        bytes: Vec::with_capacity(if record { 192008 * 360 } else { 0 }),
        log: String::new(),
        capture: record,
    };
    let mut start = Instant::now();
    let mut due = start;
    let mut first = true;
    let mut next_check = 0;
    let mut incoming = None;
    let mut prior = vec![0u8; WIDTH * HEIGHT * 3];
    let mut mixed = prior.clone();
    let presentation_key = |client: &Option<crate::remote::Client>| {
        (
            ui.get_expanded(),
            client.as_ref().map_or_else(
                || ui.get_current().id as u64,
                |client| client.artwork_revision,
            ),
        )
    };
    let mut previous = presentation_key(&client);
    let mut fade: Option<(Instant, f32)> = None;
    'frames: loop {
        let now = Instant::now();
        if now < due {
            std::thread::sleep(due - now);
        }
        let begin = Instant::now();
        if ui.get_closing() {
            break;
        }
        if let Some(client) = client.as_mut() {
            client.drain(&ui, &state);
            if client.hold {
                incoming = None;
                while let Ok(msg) = rx.try_recv() {
                    if msg == "quit" {
                        break 'frames;
                    }
                }
                due = Instant::now() + STEP;
                continue;
            }
            if client.repaint {
                // A previous account must never flash back after handoff.
                // The service clears all personal models before suspension.
                ui.window().request_redraw();
                client.repaint = false;
                first = true;
                fade = None;
            }
        }
        let at = start.elapsed().as_millis() as u64;
        if trace && at > 8900 {
            break;
        }
        if trace {
            while let Some(&(ms, k, x, y)) = events.peek() {
                if ms > at {
                    break;
                }
                events.next();
                screen.touch(k, x, y);
                if k != 1 {
                    film.log += &format!("event {at} {k} {x} {y}\n");
                }
            }
        }
        for msg in incoming.take().into_iter().chain(rx.try_iter()) {
            if msg == "quit" {
                break 'frames;
            }
            if !trace {
                let mut fields = msg.split_whitespace();
                if let (Some(kind), Some(x), Some(y)) =
                    (fields.next(), fields.next(), fields.next())
                {
                    if let (Ok(k @ 0..=2), Ok(x), Ok(y)) = (kind.parse(), x.parse(), y.parse()) {
                        screen.touch(k, x, y);
                    }
                }
            }
        }
        platform::update_timers_and_animations();
        let view = presentation_key(&client);
        let transition = !first && view != previous;
        if transition {
            prior.copy_from_slice(if fade.is_some() {
                &mixed
            } else {
                screen.buf.as_bytes()
            });
            fade = Some((begin, if view.0 == previous.0 { 0.225 } else { 0.195 }));
        }
        previous = view;
        let mut changed = false;
        let mut paint = 0;
        let mut area = 0;
        screen.w.draw_if_needed(|r| {
            r.set_rendering_rotation(RenderingRotation::Rotate270);
            let dirty = r.render(screen.buf.make_mut_slice(), WIDTH);
            paint = begin.elapsed().as_micros();
            if fade.is_some() {
                return;
            }
            let src = screen.buf.as_bytes();
            for (o, s) in dirty.iter() {
                let x = o.x as usize;
                let y = o.y as usize;
                let w = s.width as usize;
                let h = s.height as usize;
                assert!(x + w <= WIDTH && y + h <= HEIGHT);
                area += w * h;
                for j in y..y + h {
                    let a = j * WIDTH + x;
                    let b = a + w;
                    blit(&mut plane[a * 4..b * 4], &src[a * 3..b * 3]);
                }
            }
            if first && area != WIDTH * HEIGHT {
                blit(&mut plane, src);
                area = WIDTH * HEIGHT;
            }
            changed = area != 0;
        });
        if let Some((from, seconds)) = fade {
            // The first layout may take several refresh periods. Starting
            // the blend before layout would skip the beginning of the fade.
            let stamp = if transition { Instant::now() } else { from };
            fade = Some((stamp, seconds));
            let t = (0.10 + stamp.elapsed().as_secs_f32() / seconds).min(1.);
            let weight = t * t * (3. - 2. * t);
            if t >= 1. {
                fade = None;
                blit(&mut plane, screen.buf.as_bytes());
            } else {
                dissolve(
                    &mut mixed,
                    &prior,
                    screen.buf.as_bytes(),
                    (weight * 255.).round() as u8,
                );
                blit(&mut plane, &mixed);
            }
            changed = true;
            area = WIDTH * HEIGHT;
        }
        if first && changed {
            start = Instant::now();
            due = start;
            first = false;
            println!("ready");
        }
        if changed && trace {
            let t = start.elapsed().as_micros() as u64;
            let cost = begin.elapsed().as_micros();
            film.add(
                t,
                if fade.is_some() {
                    &mixed
                } else {
                    screen.buf.as_bytes()
                },
            );
            film.log += &format!(
                "frame {t} {paint} {cost} {area} {} {} {} {:.1} {}\n",
                ui.get_expanded() as u8,
                ui.get_show_queue() as u8,
                ui.get_current().id,
                ui.get_offset(),
                begin.elapsed().as_micros()
            );
        }
        if trace && next_check < 3 && at > [1850, 2650, 8780][next_check] {
            let src = screen.buf.as_bytes();
            let mut mismatch = 0;
            for i in (0..WIDTH * HEIGHT).step_by(157) {
                if plane[4 * i..4 * i + 3] != src[3 * i..3 * i + 3] {
                    mismatch += 1;
                }
            }
            film.log += &format!("readback {at} {mismatch}\n");
            next_check += 1;
        }
        due += STEP;
        if due < Instant::now() {
            due = Instant::now();
        }
        if !trace && fade.is_none() && !ui.window().has_active_animations() {
            match rx.recv_timeout(Duration::from_millis(32)) {
                Ok(s) => incoming = Some(s),
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
                _ => (),
            }
        }
    }
    if trace {
        let mut out = channel("TWILIGHT_TRACE");
        out.write_all(film.log.as_bytes()).unwrap();
        out.write_all(b"DATA\n").unwrap();
        out.write_all(&film.bytes).unwrap();
    }
}
