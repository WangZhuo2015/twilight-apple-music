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
#[cfg(target_os = "linux")]
fn usage() -> [i64; 4] {
    let mut stats = std::mem::MaybeUninit::<libc::rusage>::uninit();
    // getrusage completely initializes its output on success.
    let r = unsafe {
        if libc::getrusage(libc::RUSAGE_THREAD, stats.as_mut_ptr()) != 0 {
            return [0; 4];
        }
        stats.assume_init()
    };
    let us = |v: libc::timeval| v.tv_sec as i64 * 1_000_000 + v.tv_usec as i64;
    [
        us(r.ru_utime) + us(r.ru_stime),
        r.ru_majflt as i64,
        r.ru_minflt as i64,
        r.ru_nivcsw as i64,
    ]
}

pub(super) const WIDTH: usize = 800;
pub(super) const HEIGHT: usize = 1280;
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
// Move opaque layers. At every output pixel there is exactly one owner,
// even half-way through an interrupted transition. The plane is rotated:
// vertical movement in the UI is horizontal in each scanline.
#[derive(Copy, Clone)]
enum Motion {
    Sheet(bool),
    Cover(bool),
}
// Change only the ambient light. Old text is never sampled. Rotate
// the small gradient once per song instead of scaling it on every tick.
fn ambient(wash: &SharedPixelBuffer<Rgb8Pixel>) -> Vec<u8> {
    if (wash.width(), wash.height()) != (192, 120) {
        return vec![];
    }
    let mut out = vec![0; WIDTH * HEIGHT * 3];
    let stride = WIDTH * 3;
    let mut y = 0;
    let bytes = wash.as_bytes();
    while y < HEIGHT {
        let col = (HEIGHT - 1 - y) * 192 / HEIGHT;
        let end = HEIGHT - (col * HEIGHT).div_ceil(192);
        let line = &mut out[y * stride..(y + 1) * stride];
        for (i, dst) in line.chunks_exact_mut(3).enumerate() {
            let at = (i * 120 / WIDTH * 192 + col) * 3;
            dst.copy_from_slice(&bytes[at..at + 3]);
        }
        for row in y + 1..end {
            out.copy_within(y * stride..(y + 1) * stride, row * stride);
        }
        y = end;
    }
    out
}
fn light(out: &mut [u8], new: &[u8], washes: &[Vec<u8>; 2], t: f32) {
    assert_eq!(out.len(), new.len());
    let [a, b] = washes;
    if a.len() != out.len() || b.len() != out.len() {
        out.copy_from_slice(new);
        return;
    }
    let weight = ((1. - t) * 255.).round() as u8;
    let mut i = 0;
    #[cfg(target_arch = "aarch64")]
    // The check above and the equal-sized render buffers bound all loads.
    unsafe {
        use std::arch::aarch64::*;
        let w = vdup_n_u8(weight);
        while i + 16 <= out.len() {
            let x = vld1q_u8(a.as_ptr().add(i));
            let y = vld1q_u8(b.as_ptr().add(i));
            let n = vld1q_u8(new.as_ptr().add(i));
            let d = vabdq_u8(x, y);
            let z = vcombine_u8(
                vrshrn_n_u16::<8>(vmull_u8(vget_low_u8(d), w)),
                vrshrn_n_u16::<8>(vmull_u8(vget_high_u8(d), w)),
            );
            let adjusted = vbslq_u8(vcgtq_u8(x, y), vqaddq_u8(n, z), vqsubq_u8(n, z));
            vst1q_u8(
                out.as_mut_ptr().add(i),
                vbslq_u8(vceqq_u8(n, y), adjusted, n),
            );
            i += 16;
        }
    }
    while i < out.len() {
        out[i] = if new[i] == b[i] {
            ((a[i] as u32 * weight as u32 + b[i] as u32 * (256 - weight as u32) + 128) >> 8) as u8
        } else {
            new[i]
        };
        i += 1;
    }
}
fn compose(out: &mut [u8], old: &[u8], new: &[u8], motion: Motion, t: f32, washes: &[Vec<u8>; 2]) {
    let stride = WIDTH * 3;
    match motion {
        Motion::Sheet(open) => {
            let (base, sheet) = if open { (old, new) } else { (new, old) };
            let top = ((if open { 1. - t } else { t }) * WIDTH as f32).round() as usize * 3;
            for ((dst, bg), fg) in out
                .chunks_exact_mut(stride)
                .zip(base.chunks_exact(stride))
                .zip(sheet.chunks_exact(stride))
            {
                dst[..top].copy_from_slice(&bg[..top]);
                dst[top..].copy_from_slice(&fg[..stride - top]);
            }
        }
        Motion::Cover(back) => {
            // Only the artwork moves. Never blend two song names or queues.
            light(out, new, washes, t);
            let size = 416;
            let y = 55;
            let x = 96;
            let shift = (t * size as f32).round() as usize;
            for i in 0..size {
                let pos = if back { size + i - shift } else { i + shift };
                let img = if (pos < size) == back { new } else { old };
                let from = (HEIGHT - 1 - x - (pos % size)) * stride + y * 3;
                let to = (HEIGHT - 1 - x - i) * stride + y * 3;
                out[to..to + size * 3].copy_from_slice(&img[from..from + size * 3]);
            }
        }
    }
}
// Let the outgoing card respond on the next refresh even if text layout,
// artwork or the browser make preparing its replacement take several ticks.
// The rendering thread never shares a writable plane with this worker.
fn depart(out: &mut [u8], old: &[u8], effect: Motion, step: usize) {
    let stride = WIDTH * 3;
    match effect {
        Motion::Sheet(open) => {
            let n = step.min(24) * 3;
            for (dst, src) in out.chunks_exact_mut(stride).zip(old.chunks_exact(stride)) {
                if open {
                    dst[..stride - n].copy_from_slice(&src[n..]);
                    dst[stride - n..].copy_from_slice(&src[stride - n..]);
                } else {
                    dst[n..].copy_from_slice(&src[..stride - n]);
                    dst[..n].copy_from_slice(&src[..n]);
                }
            }
        }
        Motion::Cover(back) => {
            let n = step.min(48);
            out.copy_from_slice(old);
            for i in 0usize..416 {
                let source = if back {
                    i.checked_sub(n)
                } else {
                    (i + n < 416).then_some(i + n)
                };
                let a = (HEIGHT - 1 - 96 - source.unwrap_or(if back { 0 } else { 415 })) * stride
                    + 55 * 3;
                let b = (HEIGHT - 1 - 96 - i) * stride + 55 * 3;
                let from = if source.is_some() {
                    a
                } else {
                    (HEIGHT - 1 - 92) * stride + 55 * 3
                };
                out[b..b + 416 * 3].copy_from_slice(&old[from..from + 416 * 3]);
            }
        }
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
        (2690, 303., 655., 0., 60),
        (3120, 303., 655., 0., 60),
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
        bytes: Vec::with_capacity(if record { 192008 * 410 } else { 0 }),
        log: String::new(),
        capture: record,
    };
    // Optional timings only. Never send pixels, text, identifiers or input coordinates.
    let mut timings = std::env::var_os("TWILIGHT_TIMINGS")
        .map(|_| std::io::BufWriter::new(channel("TWILIGHT_TIMINGS")));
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
    let mut last_wash = ui.get_wash();
    let mut washes = [vec![], vec![]];
    let mut previous = presentation_key(&client);
    let mut motion: Option<(Instant, Motion)> = None;
    let mut lead = 0.;
    let mut last_card = jacket::Card::read(&ui);
    let mut cards = [last_card; 2];
    'frames: loop {
        let now = Instant::now();
        if now < due {
            std::thread::sleep(due - now);
        }
        let begin = Instant::now();
        #[cfg(target_os = "linux")]
        let profile = timings.is_some().then(usage);
        if ui.get_closing() {
            break;
        }
        if let Some(client) = client.as_mut() {
            // A backdrop or lyrics response arriving mid-slide must not
            // re-layout the moving surface. Delivery is bounded by one slide.
            if motion.is_none() {
                client.drain(&ui, &state);
            }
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
                motion = None;
                ui.set_transferring(false);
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
        let sheet = view.0 != previous.0;
        let transition = !first && (sheet || (view.0 && view.1 != previous.1 && motion.is_none()));
        if transition {
            prior.copy_from_slice(if motion.is_some() {
                &mixed
            } else {
                screen.buf.as_bytes()
            });
            let effect = if sheet {
                Motion::Sheet(view.0)
            } else {
                Motion::Cover(ui.get_backwards())
            };
            motion = Some((begin, effect));
        }
        let incoming_wash = ui.get_wash();
        if sheet {
            ui.set_transferring(true);
        }
        let current_card = jacket::Card::read(&ui);
        if sheet {
            cards = if view.0 {
                [last_card, current_card]
            } else {
                [current_card, last_card]
            };
        }
        last_card = current_card;
        let tint = transition && !sheet && incoming_wash != last_wash;
        let sheet_light = (sheet && transition)
            .then(|| incoming_wash.to_rgb8())
            .flatten();
        let colors = tint.then(|| (last_wash.to_rgb8(), incoming_wash.to_rgb8()));
        last_wash = incoming_wash;
        previous = view;
        let mut changed = false;
        let mut paint = 0;
        let mut area = 0;
        let mut frame_begin = begin;
        if transition {
            let effect = motion.unwrap().1;
            let flags = (
                view.0 as u8,
                ui.get_show_queue() as u8,
                ui.get_playing() as u8,
                ui.get_current().id,
                ui.get_offset(),
            );
            let (tx, rx) = mpsc::channel();
            let (stamp, count) = std::thread::scope(|scope| {
                let (old, stage, dest, log, rec) =
                    (&prior, &mut mixed, &mut plane, &mut timings, &mut film);
                let worker = scope.spawn(move || {
                    let mut next = Instant::now();
                    let mut n = 0;
                    loop {
                        let tick = Instant::now();
                        n += 1;
                        depart(stage, old, effect, n * 2);
                        blit(dest, stage);
                        let t = start.elapsed().as_micros() as u64;
                        let cost = tick.elapsed().as_micros();
                        if let Some(out) = log.as_mut() {
                            let _ = writeln!(
                                out,
                                "{t} 0 {cost} {} {} {} {} {} 1",
                                WIDTH * HEIGHT,
                                flags.0,
                                flags.1,
                                flags.2,
                                (n == 1) as u8
                            );
                        }
                        if trace {
                            rec.add(t, stage);
                            rec.log += &format!(
                                "frame {t} 0 {cost} {} {} {} {} {:.1} {}\n",
                                WIDTH * HEIGHT,
                                flags.0,
                                flags.1,
                                flags.3,
                                flags.4,
                                tick.elapsed().as_micros()
                            );
                        }
                        next += STEP;
                        if n >= 12
                            || rx.recv_timeout(next.saturating_duration_since(Instant::now()))
                                != Err(mpsc::RecvTimeoutError::Timeout)
                        {
                            return (next, n);
                        }
                    }
                });
                screen.w.draw_if_needed(|r| {
                    r.set_rendering_rotation(RenderingRotation::Rotate270);
                    r.render_into_buffer(&mut texture::Canvas(screen.buf.make_mut_slice()));
                });
                washes = if let Some((Some(a), Some(b))) = colors {
                    [ambient(&a), ambient(&b)]
                } else if let Some(w) = sheet_light {
                    [ambient(&w), vec![]]
                } else {
                    [vec![], vec![]]
                };
                paint = begin.elapsed().as_micros();
                let _ = tx.send(());
                worker.join().unwrap()
            });
            // Continue from the exact last published position.
            std::thread::sleep(stamp.saturating_duration_since(Instant::now()));
            frame_begin = Instant::now();
            due = frame_begin;
            lead = match effect {
                Motion::Sheet(true) => {
                    std::mem::swap(&mut prior, &mut mixed);
                    cards[0].y -= (count * 2) as i32;
                    0.
                }
                Motion::Sheet(false) => (count * 2) as f32 / 800.,
                Motion::Cover(_) => (count * 2) as f32 / 416.,
            };
            if trace {
                film.log += &format!("layout {at} {paint} {count}\n");
            }
        } else if motion.is_none() {
            screen.w.draw_if_needed(|r| {
                r.set_rendering_rotation(RenderingRotation::Rotate270);
                let dirty = r.render_into_buffer(&mut texture::Canvas(screen.buf.make_mut_slice()));
                paint = begin.elapsed().as_micros();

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
        }
        if let Some((from, effect)) = motion {
            let stamp = if transition { frame_begin } else { from };
            motion = Some((stamp, effect));
            let frames = if matches!(effect, Motion::Sheet(_)) {
                25.
            } else {
                18.
            };
            let t = ((1. + stamp.elapsed().as_secs_f32() * 60.) / frames).min(1.);
            if t >= 1. {
                motion = None;
                ui.set_transferring(false);
                blit(&mut plane, screen.buf.as_bytes());
            } else {
                let eased = match effect {
                    Motion::Sheet(_) => 1. - (1. - t).powi(4) * (1. + 4. * t),
                    Motion::Cover(_) => t * t * (3. - 2. * t),
                };
                let progress = lead + (1. - lead) * eased;
                compose(
                    &mut mixed,
                    &prior,
                    screen.buf.as_bytes(),
                    effect,
                    progress,
                    &washes,
                );
                if let Motion::Sheet(open) = effect {
                    let (base, full) = if open {
                        (&prior[..], screen.buf.as_bytes())
                    } else {
                        (screen.buf.as_bytes(), &prior[..])
                    };
                    jacket::transfer(
                        &mut mixed,
                        full,
                        base,
                        &washes[0],
                        cards,
                        if open { progress } else { 1. - progress },
                    );
                }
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
        if changed && let Some(out) = timings.as_mut() {
            let _ = writeln!(
                out,
                "{} {paint} {} {area} {} {} {} {} {}",
                start.elapsed().as_micros(),
                frame_begin.elapsed().as_micros(),
                ui.get_expanded() as u8,
                ui.get_show_queue() as u8,
                ui.get_playing() as u8,
                transition as u8,
                motion.is_some() as u8
            );
        }
        #[cfg(target_os = "linux")]
        if let (Some(before), Some(out)) = (profile, timings.as_mut()) {
            if begin.elapsed() >= Duration::from_millis(14) {
                let after = usage();
                let _ = writeln!(
                    out,
                    "work {} {} {} {} {} {}",
                    start.elapsed().as_micros(),
                    begin.elapsed().as_micros(),
                    after[0] - before[0],
                    after[1] - before[1],
                    after[2] - before[2],
                    after[3] - before[3]
                );
            }
        }
        if changed && trace {
            let t = start.elapsed().as_micros() as u64;
            let cost = frame_begin.elapsed().as_micros();
            film.add(
                t,
                if motion.is_some() {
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
                frame_begin.elapsed().as_micros()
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
        if !trace && motion.is_none() && !ui.window().has_active_animations() {
            match rx.recv_timeout(if changed {
                due.saturating_duration_since(Instant::now())
            } else {
                Duration::from_millis(32)
            }) {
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

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sheet_is_opaque_and_reversible() {
        let old = vec![32; WIDTH * 3];
        let new = vec![193; WIDTH * 3];
        let mut out = vec![0; old.len()];
        let washes = [vec![], vec![]];
        for i in 0..=20 {
            let t = i as f32 / 20.;
            compose(&mut out, &old, &new, Motion::Sheet(true), t, &washes);
            assert!(out.iter().all(|&x| x == 32 || x == 193));
            let expected = out.clone();
            compose(&mut out, &new, &old, Motion::Sheet(false), 1. - t, &washes);
            assert_eq!(out, expected);
        }
    }

    #[test]
    fn cover_directions_have_no_blended_pixels() {
        let old = vec![11; HEIGHT * WIDTH * 3];
        let new = vec![201; old.len()];
        let mut out = vec![0; old.len()];
        let washes = [vec![], vec![]];
        for back in [false, true] {
            compose(&mut out, &old, &new, Motion::Cover(back), 0.5, &washes);
            let pixel = |x| out[((HEIGHT - 1 - x) * WIDTH + 200) * 3];
            assert_eq!(pixel(125), if back { 201 } else { 11 });
            assert_eq!(pixel(482), if back { 11 } else { 201 });
            assert_eq!(pixel(840), 201);
            compose(&mut out, &old, &new, Motion::Cover(back), 1., &washes);
            assert_eq!(out, new);
        }
    }
}
