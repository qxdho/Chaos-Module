//! Bounded RGB888 box convolution, derived from the arithmetic definition.
//! Caller supplies all storage; no framebuffer, firmware, heap or GPU access.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    EmptyImage,
    SizeOverflow,
    RadiusTooLarge,
    InvalidStride,
    ShortBuffer,
}

pub use crate::image::Layout;

/// Edge-replicated square kernel, rounded once after both sums.
/// Source can be strided; output is tightly packed. RGB/BGR channel order is
/// preserved. A radius limit bounds a horizontal sum to 16,065 (fits u16).
/// Scratch is 6 bytes/pixel; use a reduced image, not a full-screen allocation.
pub fn filter(
    source: &[u8],
    layout: Layout,
    radius: usize,
    output: &mut [u8],
    horizontal: &mut [u16],
) -> Result<(), Error> {
    let Layout { width, height, stride } = layout;
    if width == 0 || height == 0 { return Err(Error::EmptyImage); }
    if radius > 31 { return Err(Error::RadiusTooLarge); }
    let row = width.checked_mul(3).ok_or(Error::SizeOverflow)?;
    let count = row.checked_mul(height).ok_or(Error::SizeOverflow)?;
    if stride < row { return Err(Error::InvalidStride); }
    let end = (height - 1).checked_mul(stride).and_then(|n| n.checked_add(row))
        .ok_or(Error::SizeOverflow)?;
    if source.len() < end || output.len() < count || horizontal.len() < count {
        return Err(Error::ShortBuffer);
    }
    if radius == 0 {
        for y in 0..height {
            output[y * row..(y + 1) * row].copy_from_slice(&source[y * stride..y * stride + row]);
        }
        return Ok(());
    }
    let diameter = radius * 2 + 1;
    let divisor = (diameter * diameter) as u32;
    for y in 0..height {
        for channel in 0..3 {
            let mut sum = 0u32;
            for k in 0..diameter {
                let x = k.saturating_sub(radius).min(width - 1);
                sum += source[y * stride + x * 3 + channel] as u32;
            }
            for x in 0..width {
                horizontal[y * row + x * 3 + channel] = sum as u16;
                if x + 1 < width {
                    let remove = x.saturating_sub(radius);
                    let add = x.saturating_add(radius + 1).min(width - 1);
                    sum -= source[y * stride + remove * 3 + channel] as u32;
                    sum += source[y * stride + add * 3 + channel] as u32;
                }
            }
        }
    }
    for x in 0..row {
        let mut sum = 0u32;
        for k in 0..diameter {
            let y = k.saturating_sub(radius).min(height - 1);
            sum += horizontal[y * row + x] as u32;
        }
        for y in 0..height {
            output[y * row + x] = ((sum + divisor / 2) / divisor) as u8;
            if y + 1 < height {
                let remove = y.saturating_sub(radius);
                let add = y.saturating_add(radius + 1).min(height - 1);
                sum -= horizontal[remove * row + x] as u32;
                sum += horizontal[add * row + x] as u32;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn matches_direct_two_dimensional_convolution_with_padding_and_large_radius() {
        for (w, h) in [(1, 1), (2, 5), (7, 3)] {
            let stride = w * 3 + 5;
            let mut source = [0xFF; 128];
            for y in 0..h { for x in 0..w * 3 {
                source[y * stride + x] = ((y * 89 + x * 37 + 17) % 256) as u8;
            } }
            for radius in [0, 1, 3, 31] {
                let mut output = [0xA5; 128];
                let mut scratch = [0u16; 128];
                filter(&source, Layout { width: w, height: h, stride }, radius, &mut output, &mut scratch).unwrap();
                let diameter = radius * 2 + 1;
                for y in 0..h { for x in 0..w { for c in 0..3 {
                    let mut sum = 0usize;
                    for dy in -(radius as isize)..=radius as isize {
                        for dx in -(radius as isize)..=radius as isize {
                            let sy = (y as isize + dy).clamp(0, h as isize - 1) as usize;
                            let sx = (x as isize + dx).clamp(0, w as isize - 1) as usize;
                            sum += source[sy * stride + sx * 3 + c] as usize;
                        }
                    }
                    let area = diameter * diameter;
                    assert_eq!(output[(y * w + x) * 3 + c], ((sum + area / 2) / area) as u8);
                } } }
                assert!(output[w * h * 3..].iter().all(|v| *v == 0xA5));
            }
        }
    }
    #[test]
    fn rejects_invalid_layouts_without_writing_output() {
        let mut output = [0xAB; 12];
        let mut scratch = [0u16; 12];
        for (layout, radius, expected) in [
            (Layout { width: 0, height: 2, stride: 6 }, 1, Error::EmptyImage),
            (Layout { width: 2, height: 2, stride: 5 }, 1, Error::InvalidStride),
            (Layout { width: 2, height: 2, stride: 6 }, 32, Error::RadiusTooLarge),
            (Layout { width: 3, height: 2, stride: 9 }, 1, Error::ShortBuffer),
            (Layout { width: usize::MAX, height: 2, stride: 6 }, 1, Error::SizeOverflow),
        ] {
            assert_eq!(filter(&[0; 12], layout, radius, &mut output, &mut scratch), Err(expected));
            assert_eq!(output, [0xAB; 12]);
        }
    }
    #[test]
    fn preserves_uniform_colour_at_maximum_kernel_size() {
        let source = [255, 17, 0, 255, 17, 0];
        let mut output = [0; 6];
        filter(&source, Layout { width: 2, height: 1, stride: 6 }, 31, &mut output, &mut [0; 6]).unwrap();
        assert_eq!(source, output);
    }
}
