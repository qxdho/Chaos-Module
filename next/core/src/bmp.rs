//! Streaming 24-bit uncompressed BMP encoder, independently built from its
//! public file layout. RGB input becomes BGR bottom-up rows, padded to 4 bytes.
use crate::image::Layout;

pub trait Sink {
    type Error;
    /// Platform adapter must handle native short writes; success means all bytes.
    fn write_all(&mut self, bytes: &[u8]) -> Result<(), Self::Error>;
}

#[derive(Debug, PartialEq, Eq)]
pub enum Error<E> { Layout, Buffer, Io(E) }

pub fn write_rgb24<S: Sink>(source: &[u8], layout: Layout, row_buffer: &mut [u8], sink: &mut S) -> Result<usize, Error<S::Error>> {
    let Layout { width, height, stride } = layout;
    if width == 0 || height == 0 || width > i32::MAX as usize || height > i32::MAX as usize { return Err(Error::Layout); }
    let row = width.checked_mul(3).ok_or(Error::Layout)?;
    let padded = row.checked_add(3).ok_or(Error::Layout)? & !3;
    let pixels = padded.checked_mul(height).ok_or(Error::Layout)?;
    let size = pixels.checked_add(54).ok_or(Error::Layout)?;
    let end = (height - 1).checked_mul(stride).and_then(|n| n.checked_add(row)).ok_or(Error::Layout)?;
    if stride < row || size > u32::MAX as usize { return Err(Error::Layout); }
    if source.len() < end || row_buffer.len() < padded { return Err(Error::Buffer); }
    let mut header = [0u8; 54];
    header[..2].copy_from_slice(b"BM");
    header[2..6].copy_from_slice(&(size as u32).to_le_bytes());
    header[10..14].copy_from_slice(&54u32.to_le_bytes());
    header[14..18].copy_from_slice(&40u32.to_le_bytes());
    header[18..22].copy_from_slice(&(width as i32).to_le_bytes());
    header[22..26].copy_from_slice(&(height as i32).to_le_bytes());
    header[26..28].copy_from_slice(&1u16.to_le_bytes());
    header[28..30].copy_from_slice(&24u16.to_le_bytes());
    header[34..38].copy_from_slice(&(pixels as u32).to_le_bytes());
    sink.write_all(&header).map_err(Error::Io)?;
    for y in (0..height).rev() {
        for x in 0..width {
            let at = y * stride + x * 3;
            row_buffer[x * 3] = source[at + 2];
            row_buffer[x * 3 + 1] = source[at + 1];
            row_buffer[x * 3 + 2] = source[at];
        }
        row_buffer[row..padded].fill(0);
        sink.write_all(&row_buffer[..padded]).map_err(Error::Io)?;
    }
    Ok(size)
}

#[cfg(test)]
mod tests {
    use super::*;
    struct Memory { bytes: [u8; 128], used: usize, fail_at: Option<usize> }
    impl Sink for Memory {
        type Error = u8;
        fn write_all(&mut self, bytes: &[u8]) -> Result<(), u8> {
            if self.fail_at.is_some_and(|at| self.used + bytes.len() > at) { return Err(9); }
            self.bytes[self.used..self.used + bytes.len()].copy_from_slice(bytes);
            self.used += bytes.len(); Ok(())
        }
    }
    fn sink() -> Memory { Memory { bytes: [0; 128], used: 0, fail_at: None } }
    #[test]
    fn exports_strided_input_bottom_up_with_bgr_channels_and_zero_padding() {
        let source = [255, 0, 0, 77, 88, 99, 0, 0, 255];
        let mut out = sink();
        assert_eq!(write_rgb24(&source, Layout { width: 1, height: 2, stride: 6 }, &mut [0xFF; 4], &mut out), Ok(62));
        assert_eq!(&out.bytes[..2], b"BM");
        assert_eq!(u32::from_le_bytes(out.bytes[2..6].try_into().unwrap()), 62);
        assert_eq!(&out.bytes[54..62], &[255, 0, 0, 0, 0, 0, 255, 0]);
        assert_eq!(out.used, 62);
    }
    #[test]
    fn invalid_input_is_rejected_before_any_file_bytes_are_written() {
        let mut out = sink();
        assert_eq!(write_rgb24(&[0; 3], Layout { width: 1, height: 1, stride: 3 }, &mut [0; 3], &mut out), Err(Error::Buffer));
        assert_eq!(out.used, 0);
        assert_eq!(write_rgb24(&[], Layout { width: 0, height: 1, stride: 0 }, &mut [], &mut out), Err(Error::Layout));
        assert_eq!(out.used, 0);
    }
    #[test]
    fn disk_failure_is_returned_without_reporting_a_complete_image() {
        let mut out = sink(); out.fail_at = Some(54);
        assert_eq!(write_rgb24(&[1, 2, 3], Layout { width: 1, height: 1, stride: 3 }, &mut [0; 4], &mut out), Err(Error::Io(9)));
        assert_eq!(out.used, 54);
    }
}
