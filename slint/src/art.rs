use slint::{Image, Rgb8Pixel, SharedPixelBuffer};
// No trigonometry or decoding on the input thread. The build script generates
// the fixed fallback art once, including the thumbnails and ambient washes.
static ART: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/jackets.rgb"));
fn pixels(index: usize, offset: usize, w: u32, h: u32) -> SharedPixelBuffer<Rgb8Pixel> {
    const LENGTH: usize = 96 * 96 + 416 * 416 + 192 * 120;
    let start = ((index % 8) * LENGTH + offset) * 3;
    SharedPixelBuffer::clone_from_slice(&ART[start..start + (w * h * 3) as usize], w, h)
}
pub fn jacket(i: usize, size: u32) -> SharedPixelBuffer<Rgb8Pixel> {
    match size {
        96 => pixels(i, 0, 96, 96),
        416 => pixels(i, 96 * 96, 416, 416),
        _ => unreachable!(),
    }
}
pub fn wash(i: usize) -> Image {
    Image::from_rgb8(pixels(i, 96 * 96 + 416 * 416, 192, 120))
}

#[cfg(unix)]
pub fn tones(colors: &[u32]) -> Image {
    let mut wash = SharedPixelBuffer::<Rgb8Pixel>::new(192, 120);
    for (i, p) in wash.make_mut_bytes().chunks_exact_mut(3).enumerate() {
        let x = i % 192;
        let y = i / 192;
        for (c, shift) in [16, 8, 0].into_iter().enumerate() {
            let channel = |v: u32| ((v >> shift) & 255) as usize;
            let top = (channel(colors[0]) * (192 - x) + channel(colors[1]) * x) / 192;
            p[c] = (((120 - y) * top + y * channel(colors[2])) * 3 / 640) as u8;
        }
    }
    Image::from_rgb8(wash)
}
