//! Byte layout facts shared by the new image-processing and export paths.
#[derive(Debug, Clone, Copy)]
pub struct Layout {
    pub width: usize,
    pub height: usize,
    pub stride: usize,
}
