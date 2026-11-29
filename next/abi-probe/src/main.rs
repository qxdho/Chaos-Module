//! Developer-only ARM executable for Unicorn. Not a watch module/installer.
#![no_std]
#![no_main]
use core::ffi::c_void;
use chaos_next_core::{blur, image::Layout, resample};
use chaos_next_platform::UiAccessors;

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! { loop { core::hint::spin_loop(); } }

/// Safety: the emulator supplies writable output (four u32s), native objects,
/// exact AP mappings and completed startup-copy aliases.
#[no_mangle]
pub unsafe extern "C" fn probe_platform(display: *mut c_void, event: *mut c_void, output: *mut u32) -> u32 {
    if output.is_null() { return 1; }
    let Ok(api) = UiAccessors::p67_043() else { return 2; };
    let Ok(size) = api.dimensions(display) else { return 3; };
    let Ok(e) = api.event(event) else { return 4; };
    for (i,value) in [size.width as u32,size.height as u32,e.code,e.user_data as u32].iter().enumerate() {
        output.add(i).write_volatile(*value);
    }
    0
}

/// Run actual new ARM code, including downsampling/convolution/enlargement.
/// Safety: output must designate a writable 192-byte buffer in emulator RAM.
#[no_mangle]
pub unsafe extern "C" fn probe_blur(output: *mut u8) -> u32 {
    if output.is_null() { return 1; }
    let mut source = [0u8; 192];
    for (i,v) in source.iter_mut().enumerate() { *v = ((i * 37 + 19) % 256) as u8; }
    let mut small = [0u8;48]; let mut filtered = [0u8;48]; let mut scratch = [0u16;48];
    if resample::reduce_rgb(&source,Layout{width:8,height:8,stride:24},2,&mut small).is_err() { return 2; }
    if blur::filter(&small,Layout{width:4,height:4,stride:12},1,&mut filtered,&mut scratch).is_err() { return 3; }
    let destination = core::slice::from_raw_parts_mut(output,192);
    if resample::resize_rgb(&filtered,Layout{width:4,height:4,stride:12},8,8,destination).is_err() { return 4; }
    0
}

// Retain both entrypoints without making the probe an installable entry module.
#[used]
static KEEP_BLUR: unsafe extern "C" fn(*mut u8) -> u32 = probe_blur;
