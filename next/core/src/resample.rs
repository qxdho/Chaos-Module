//! Independent area reduction and bilinear enlargement for RGB888 images.
use crate::image::Layout;

#[derive(Debug, PartialEq, Eq)]
pub enum Error { Layout, Buffer, Factor }
fn validate(source: &[u8], layout: Layout) -> Result<(), Error> {
    if layout.width == 0 || layout.height == 0 || layout.width > 4096 || layout.height > 4096 { return Err(Error::Layout); }
    let row = layout.width * 3;
    let end = (layout.height - 1).checked_mul(layout.stride).and_then(|n| n.checked_add(row)).ok_or(Error::Layout)?;
    if layout.stride < row { return Err(Error::Layout); }
    if source.len() < end { return Err(Error::Buffer); }
    Ok(())
}
pub fn reduce_rgb(source: &[u8], layout: Layout, factor: usize, output: &mut [u8]) -> Result<(usize, usize), Error> {
    validate(source, layout)?;
    if factor == 0 || factor > 32 { return Err(Error::Factor); }
    let width = layout.width.div_ceil(factor); let height = layout.height.div_ceil(factor);
    if output.len() < width * height * 3 { return Err(Error::Buffer); }
    for oy in 0..height { for ox in 0..width {
        let x0 = ox * factor; let x1 = (x0 + factor).min(layout.width);
        let y0 = oy * factor; let y1 = (y0 + factor).min(layout.height);
        let count = ((x1 - x0) * (y1 - y0)) as u32;
        let mut sums = [0u32; 3];
        for y in y0..y1 { for x in x0..x1 {
            for c in 0..3 { sums[c] += source[y * layout.stride + x * 3 + c] as u32; }
        } }
        for c in 0..3 { output[(oy * width + ox) * 3 + c] = ((sums[c] + count / 2) / count) as u8; }
    } }
    Ok((width, height))
}

pub fn resize_rgb(source: &[u8], layout: Layout, width: usize, height: usize, output: &mut [u8]) -> Result<(), Error> {
    validate(source, layout)?;
    if width == 0 || height == 0 || width > 4096 || height > 4096 { return Err(Error::Layout); }
    if output.len() < width * height * 3 { return Err(Error::Buffer); }
    let dx = (width - 1).max(1) as u64; let dy = (height - 1).max(1) as u64;
    let area = dx * dy;
    for y in 0..height {
        let py = y as u64 * (layout.height - 1) as u64;
        let y0 = (py / dy) as usize; let fy = py % dy;
        let y1 = (y0 + 1).min(layout.height - 1);
        for x in 0..width {
            let px = x as u64 * (layout.width - 1) as u64;
            let x0 = (px / dx) as usize; let fx = px % dx;
            let x1 = (x0 + 1).min(layout.width - 1);
            for c in 0..3 {
                let a = source[y0 * layout.stride + x0 * 3 + c] as u64;
                let b = source[y0 * layout.stride + x1 * 3 + c] as u64;
                let d = source[y1 * layout.stride + x0 * 3 + c] as u64;
                let e = source[y1 * layout.stride + x1 * 3 + c] as u64;
                let sum = a * (dx - fx) * (dy - fy) + b * fx * (dy - fy)
                    + d * (dx - fx) * fy + e * fx * fy;
                output[(y * width + x) * 3 + c] = ((sum + area / 2) / area) as u8;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn area_reduction_ignores_padding_and_counts_partial_edge_blocks() {
        let src = [0,0,0, 10,20,30, 100,110,120, 255,255,255,
                   20,40,60, 30,60,90, 200,210,220];
        let mut out = [0xAB; 9];
        assert_eq!(reduce_rgb(&src, Layout { width:3, height:2, stride:12 }, 2, &mut out), Ok((2,1)));
        assert_eq!(&out[..6], &[15,30,45,150,160,170]); assert_eq!(&out[6..], &[0xAB;3]);
    }
    #[test]
    fn interpolation_preserves_corners_and_produces_the_centre_average() {
        let src = [0,0,0, 100,0,0, 0,100,0, 100,100,200];
        let mut out = [0u8;27];
        resize_rgb(&src,Layout {width:2,height:2,stride:6},3,3,&mut out).unwrap();
        assert_eq!(&out[12..15], &[50,50,50]);
        assert_eq!(&out[..3], &[0,0,0]); assert_eq!(&out[24..], &[100,100,200]);
    }
    #[test]
    fn single_pixel_axes_and_identity_resize_work() {
        let src = [17,29,83]; let mut out = [0;27];
        resize_rgb(&src,Layout {width:1,height:1,stride:3},3,3,&mut out).unwrap();
        assert!(out.chunks_exact(3).all(|p| p == src));
        let mut copy=[0;3]; resize_rgb(&src,Layout {width:1,height:1,stride:3},1,1,&mut copy).unwrap();
        assert_eq!(src,copy);
    }
    #[test]
    fn malformed_buffers_fail_before_writing_output() {
        let mut out=[0xCC;12];
        assert_eq!(reduce_rgb(&[0;3],Layout {width:2,height:1,stride:6},2,&mut out),Err(Error::Buffer));
        assert_eq!(resize_rgb(&[0;3],Layout {width:1,height:1,stride:3},4097,1,&mut out),Err(Error::Layout));
        assert_eq!(out,[0xCC;12]);
    }
}
