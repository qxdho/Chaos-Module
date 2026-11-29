//! Narrow independently implemented firmware interface boundary.
//! Only native functions executed by next/tools/verify_firmware.py are exposed.
#![no_std]
use core::ffi::c_void;
const TARGET_VERSION: &[u8] = b"3.101.043";
const TARGET_BUILD: &[u8] = b"CONBINE_LTALM078_T3.101.043_08041658";

#[derive(Debug, PartialEq, Eq)]
pub enum Error { NullObject, InvalidDimensions, FirmwareMismatch }
#[derive(Debug, PartialEq, Eq)]
pub struct Dimensions { pub width: u16, pub height: u16 }
#[derive(Debug, PartialEq, Eq)]
pub struct Event { pub code: u32, pub user_data: usize }

pub struct UiAccessors {
    width: unsafe extern "C" fn(*mut c_void) -> i32,
    height: unsafe extern "C" fn(*mut c_void) -> i32,
    event_code: unsafe extern "C" fn(*mut c_void) -> u32,
    event_data: unsafe extern "C" fn(*mut c_void) -> *mut c_void,
}

pub fn matches_target(version: &[u8], build: &[u8]) -> bool {
    version == TARGET_VERSION && build == TARGET_BUILD
}

impl UiAccessors {
    /// # Safety
    /// The caller must already know this is the p67 memory map and that native
    /// startup copy/initialisation has completed. Fingerprint reads cannot make
    /// arbitrary foreign hardware safe to access. The host installer must also
    /// enforce the exact AP hash recorded in the firmware evidence document.
    #[cfg(target_arch = "arm")]
    pub unsafe fn p67_043() -> Result<Self, Error> {
        let mut version = [0u8; TARGET_VERSION.len()];
        let mut build = [0u8; TARGET_BUILD.len()];
        for (i, byte) in version.iter_mut().enumerate() {
            *byte = core::ptr::read_volatile((0x0C0C0810usize + i) as *const u8);
        }
        for (i, byte) in build.iter_mut().enumerate() {
            *byte = core::ptr::read_volatile((0x0C0C0850usize + i) as *const u8);
        }
        if !matches_target(&version, &build) { return Err(Error::FirmwareMismatch); }
        Ok(Self {
            width: core::mem::transmute(0x0C13CD55usize),
            height: core::mem::transmute(0x0C13CD75usize),
            event_code: core::mem::transmute(0x0C588211usize),
            event_data: core::mem::transmute(0x0C588311usize),
        })
    }
    /// # Safety
    /// `display` must be a live native display, held on its UI-owner context.
    /// A non-null value alone is not sufficient proof of liveness or ownership.
    pub unsafe fn dimensions(&self, display: *mut c_void) -> Result<Dimensions, Error> {
        if display.is_null() { return Err(Error::NullObject); }
        let width = (self.width)(display); let height = (self.height)(display);
        if width <= 0 || height <= 0 || width > 4096 || height > 4096 { return Err(Error::InvalidDimensions); }
        Ok(Dimensions { width: width as u16, height: height as u16 })
    }
    /// # Safety
    /// `event` must be live for the current native callback. Values returned
    /// here do not extend the lifetime of user_data or authorise a stale handle.
    pub unsafe fn event(&self, event: *mut c_void) -> Result<Event, Error> {
        if event.is_null() { return Err(Error::NullObject); }
        Ok(Event { code: (self.event_code)(event), user_data: (self.event_data)(event) as usize })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[repr(C)]
    struct DisplayFixture { width: i32, height: i32 }
    #[repr(C)]
    struct EventFixture { target: u32, current: u32, code: u16, flags: u16, user_data: u32 }
    unsafe extern "C" fn width(p: *mut c_void) -> i32 { (*(p as *mut DisplayFixture)).width }
    unsafe extern "C" fn height(p: *mut c_void) -> i32 { (*(p as *mut DisplayFixture)).height }
    unsafe extern "C" fn code(p: *mut c_void) -> u32 { (*(p as *mut EventFixture)).code as u32 }
    unsafe extern "C" fn data(p: *mut c_void) -> *mut c_void { (*(p as *mut EventFixture)).user_data as usize as *mut c_void }
    fn api() -> UiAccessors { UiAccessors { width, height, event_code: code, event_data: data } }
    #[test]
    fn accepts_both_native_orientations_and_rejects_null_or_invalid_dimensions() {
        let api = api();
        for (w,h) in [(336,480),(480,336)] {
            let mut display = DisplayFixture { width:w, height:h };
            assert_eq!(unsafe { api.dimensions((&mut display as *mut DisplayFixture).cast()) }, Ok(Dimensions {width:w as u16,height:h as u16}));
        }
        assert_eq!(unsafe { api.dimensions(core::ptr::null_mut()) }, Err(Error::NullObject));
        let mut display = DisplayFixture { width:-1, height:480 };
        assert_eq!(unsafe { api.dimensions((&mut display as *mut DisplayFixture).cast()) }, Err(Error::InvalidDimensions));
    }
    #[test]
    fn preserves_event_and_user_data_values_without_owning_them() {
        let mut e = EventFixture { target:0,current:0,code:52,flags:0,user_data:0x20061000 };
        assert_eq!(unsafe { api().event((&mut e as *mut EventFixture).cast()) }, Ok(Event {code:52,user_data:0x20061000}));
        assert_eq!(unsafe { api().event(core::ptr::null_mut()) }, Err(Error::NullObject));
    }
    #[test]
    fn nearby_versions_and_builds_are_not_accepted_as_compatible() {
        assert!(matches_target(b"3.101.043",b"CONBINE_LTALM078_T3.101.043_08041658"));
        assert!(!matches_target(b"3.101.036",b"CONBINE_LTALM078_T3.101.043_08041658"));
        assert!(!matches_target(b"3.101.043",b"unknown"));
    }
}
