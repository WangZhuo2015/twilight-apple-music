// Slint delegates only unclipped opaque texture spans here. Leave rounded
// edges, transforms, tinting and every other format to the stock renderer.
use super::*;
use slint::platform::software_renderer::{
    DrawTextureArgs, PhysicalRegion, TargetPixelBuffer, TexturePixelFormat,
};

pub(super) struct Canvas<'a>(pub &'a mut [Rgb8Pixel]);

impl TargetPixelBuffer for Canvas<'_> {
    type TargetPixel = Rgb8Pixel;
    fn num_lines(&self) -> usize {
        self.0.len() / 800
    }
    fn line_slice(&mut self, line: usize) -> &mut [Rgb8Pixel] {
        &mut self.0[line * 800..(line + 1) * 800]
    }
    fn draw_texture(&mut self, a: &DrawTextureArgs, clips: &PhysicalRegion) -> bool {
        if a.alpha != 255
            || a.colorize.is_some()
            || a.tiling.is_some()
            || !matches!(a.rotation, RenderingRotation::Rotate270)
            || (a.dst_x, a.dst_y, a.dst_width, a.dst_height) != (0, 0, 800, 1280)
        {
            return false;
        }
        let s = a.source();
        if !matches!(s.pixel_format, TexturePixelFormat::Rgb) || (s.width, s.height) != (192, 120) {
            return false;
        }
        // Portrait memory, landscape source. Adjacent columns reuse the same
        // scanline. Rebuild just the damaged spans, never a stale full layer.
        for (o, size) in clips.iter() {
            let x = o.x as usize;
            let right = x + size.width as usize;
            let mut last = None;
            for y in o.y as usize..o.y as usize + size.height as usize {
                let col = (1279 - y) * 192 / 1280;
                let offset = y * 800 + x;
                if last == Some(col) {
                    self.0
                        .copy_within(offset - 800..offset - 800 + right - x, offset);
                } else {
                    let mut i = x;
                    while i < right {
                        let row = i * 120 / 800;
                        let end = ((row + 1) * 800).div_ceil(120).min(right);
                        let at = row * s.byte_stride + col * 3;
                        let p = &s.data[at..at + 3];
                        self.0[y * 800 + i..y * 800 + end].fill(Rgb8Pixel::new(p[0], p[1], p[2]));
                        i = end;
                    }
                    last = Some(col);
                }
            }
        }
        true
    }
}
