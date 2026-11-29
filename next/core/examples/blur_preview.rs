//! Synthetic host preview; this is not a screenshot of working device firmware.
use chaos_next_core::{bmp::{self,Sink},blur,image::Layout,resample};
use std::{fs::OpenOptions,io::{self,Write},path::PathBuf};
struct Output(std::fs::File);
impl Sink for Output {
    type Error=io::Error;
    fn write_all(&mut self,bytes:&[u8])->io::Result<()> { self.0.write_all(bytes) }
}
fn main()->Result<(),Box<dyn std::error::Error>> {
    let path=PathBuf::from(std::env::args_os().nth(1).ok_or("provide a new output BMP filename")?);
    let (width,height)=(336usize,480usize);
    let mut rgb=vec![0; width*height*3];
    for y in 0..height {for x in 0..width {
        let i=(y*width+x)*3;
        rgb[i]=(x*255/(width-1)) as u8;
        rgb[i+1]=(y*255/(height-1)) as u8;
        rgb[i+2]=if ((x/32)+(y/32))%2==0 {220} else {35};
    }}
    let mut reduced=vec![0;84*120*3];
    let (w,h)=resample::reduce_rgb(&rgb,Layout {width,height,stride:width*3},4,&mut reduced).map_err(|e|format!("reduce: {e:?}"))?;
    let mut filtered=vec![0;reduced.len()]; let mut scratch=vec![0u16;reduced.len()];
    blur::filter(&reduced,Layout {width:w,height:h,stride:w*3},6,&mut filtered,&mut scratch).map_err(|e|format!("blur: {e:?}"))?;
    resample::resize_rgb(&filtered,Layout {width:w,height:h,stride:w*3},width,height,&mut rgb).map_err(|e|format!("resize: {e:?}"))?;
    let mut output=Output(OpenOptions::new().write(true).create_new(true).open(&path)?);
    bmp::write_rgb24(&rgb,Layout {width,height,stride:width*3},&mut vec![0;width*3],&mut output).map_err(|e|format!("BMP: {e:?}"))?;
    output.0.sync_all()?;
    println!("Synthetic RGB reduction/blur/resize/BMP pipeline: {}",path.display());
    Ok(())
}
