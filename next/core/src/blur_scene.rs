//! One bounded refresh queue shared by blur regions. No native callbacks or
//! framebuffers are owned here: the UI adapter captures, filters and publishes.
//! A cached texture may be reused during motion; it must never be recomputed
//! merely because an animation frame was drawn.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Motion { Freeze, Live }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error { Region, Busy, Stale, Exhausted, Clock }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Completion { Publish, Discard }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Job { region: usize, revision: u64, serial: u64 }
impl Job { pub fn region(self) -> usize { self.region } }

#[derive(Clone, Copy)]
struct Region {
    enabled: bool, visible: bool, moving: bool, motion: Motion,
    revision: u64, published: Option<u64>, next_refresh: u64,
}
impl Region {
    const EMPTY: Self = Self { enabled: false, visible: false, moving: false,
        motion: Motion::Freeze, revision: 0, published: None, next_refresh: 0 };
}

pub struct Scenes<const N: usize> {
    regions: [Region; N], active: Option<Job>, serial: u64,
    cursor: usize, interval: u64, last_time: u64,
}
impl<const N: usize> Scenes<N> {
    /// `interval` and every time argument use the same monotonic clock unit.
    /// Even live mode is capped; interval zero would permit a redraw loop.
    pub fn new(interval: u64) -> Option<Self> {
        if interval == 0 { return None; }
        Some(Self { regions: [Region::EMPTY; N], active: None, serial: 0,
            cursor: 0, interval, last_time: 0 })
    }
    fn region(&mut self, index: usize) -> Result<&mut Region, Error> {
        self.regions.get_mut(index).ok_or(Error::Region)
    }
    fn bump(region: &mut Region) -> Result<(), Error> {
        region.revision = region.revision.checked_add(1).ok_or(Error::Exhausted)?;
        Ok(())
    }
    /// Enabling or showing needs a fresh capture. Disabling/hiding invalidates
    /// an in-flight publication. The adapter must release its native texture.
    pub fn configure(&mut self, index: usize, enabled: bool, visible: bool, motion: Motion) -> Result<(), Error> {
        let r = self.region(index)?;
        if r.enabled != enabled || r.visible != visible || r.motion != motion {
            Self::bump(r)?;
            r.enabled = enabled; r.visible = visible; r.motion = motion;
            r.published = None;
        }
        Ok(())
    }
    /// Dirty notifications coalesce into the latest revision; no allocation or
    /// per-event work item is created. Motion alone does not mark content dirty.
    pub fn invalidate(&mut self, index: usize) -> Result<(), Error> {
        Self::bump(self.region(index)?)
    }
    pub fn set_moving(&mut self, index: usize, moving: bool) -> Result<(), Error> {
        let r = self.region(index)?;
        if r.moving != moving {
            // Prevent a capture started before motion from publishing mid-slide.
            Self::bump(r)?; r.moving = moving;
        }
        Ok(())
    }
    fn clock(&mut self, now: u64) -> Result<(), Error> {
        if now < self.last_time { return Err(Error::Clock); }
        self.last_time = now; Ok(())
    }
    pub fn take(&mut self, now: u64, awake: bool) -> Result<Option<Job>, Error> {
        self.clock(now)?;
        if self.active.is_some() { return Err(Error::Busy); }
        if !awake { return Ok(None); }
        for offset in 0..N {
            let index = (self.cursor + offset) % N;
            let r = &self.regions[index];
            if !r.enabled || !r.visible || (r.moving && r.motion == Motion::Freeze)
                || r.published == Some(r.revision) || now < r.next_refresh { continue; }
            self.serial = self.serial.checked_add(1).ok_or(Error::Exhausted)?;
            let job = Job { region: index, revision: r.revision, serial: self.serial };
            self.active = Some(job); self.cursor = (index + 1) % N;
            return Ok(Some(job));
        }
        Ok(None)
    }
    /// The adapter calls this after CPU/GPU work is complete, before exposing
    /// its result. A failed or obsolete result is never considered cached.
    /// `awake` must reflect current display state, not the state at take().
    pub fn finish(&mut self, job: Job, now: u64, awake: bool, success: bool) -> Result<Completion, Error> {
        self.clock(now)?;
        if self.active != Some(job) { return Err(Error::Stale); }
        let r = &mut self.regions[job.region];
        let deadline = now.checked_add(self.interval).ok_or(Error::Clock)?;
        self.active = None; r.next_refresh = deadline;
        if success && awake && r.enabled && r.visible && r.revision == job.revision
            && !(r.moving && r.motion == Motion::Freeze) {
            r.published = Some(job.revision); Ok(Completion::Publish)
        } else { Ok(Completion::Discard) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unchanged_background_is_cached_and_many_changes_coalesce() {
        let mut scenes = Scenes::<4>::new(50).unwrap();
        scenes.configure(0,true,true,Motion::Freeze).unwrap();
        let a = scenes.take(0,true).unwrap().unwrap();
        assert_eq!(scenes.take(0,true),Err(Error::Busy));
        assert_eq!(scenes.finish(a,1,true,true),Ok(Completion::Publish));
        assert_eq!(scenes.take(1000,true),Ok(None));
        for _ in 0..100 { scenes.invalidate(0).unwrap(); }
        let b = scenes.take(1000,true).unwrap().unwrap();
        assert_eq!(scenes.finish(b,1001,true,true),Ok(Completion::Publish));
        assert_eq!(scenes.take(2000,true),Ok(None));
    }
    #[test]
    fn motion_sleep_and_hidden_regions_cannot_publish_stale_work() {
        let mut scenes = Scenes::<1>::new(20).unwrap();
        scenes.configure(0,true,true,Motion::Freeze).unwrap();
        let a = scenes.take(0,true).unwrap().unwrap();
        scenes.set_moving(0,true).unwrap();
        assert_eq!(scenes.finish(a,1,true,true),Ok(Completion::Discard));
        assert_eq!(scenes.take(50,true),Ok(None));
        scenes.set_moving(0,false).unwrap();
        assert_eq!(scenes.take(60,false),Ok(None));
        let b = scenes.take(60,true).unwrap().unwrap();
        assert_eq!(scenes.finish(b,61,false,true),Ok(Completion::Discard));
        let c = scenes.take(100,true).unwrap().unwrap();
        scenes.configure(0,true,false,Motion::Freeze).unwrap();
        assert_eq!(scenes.finish(c,101,true,true),Ok(Completion::Discard));
    }
    #[test]
    fn dirty_in_flight_and_failures_retry_after_cooldown_and_stale_tokens_fail() {
        let mut scenes = Scenes::<1>::new(10).unwrap();
        scenes.configure(0,true,true,Motion::Live).unwrap();
        let a = scenes.take(0,true).unwrap().unwrap();
        scenes.invalidate(0).unwrap();
        assert_eq!(scenes.finish(a,1,true,true),Ok(Completion::Discard));
        assert_eq!(scenes.take(10,true),Ok(None));
        let b = scenes.take(11,true).unwrap().unwrap();
        assert_eq!(scenes.finish(a,12,true,true),Err(Error::Stale));
        assert_eq!(scenes.finish(b,12,true,false),Ok(Completion::Discard));
        let c = scenes.take(22,true).unwrap().unwrap();
        assert_eq!(scenes.finish(c,23,true,true),Ok(Completion::Publish));
    }
    #[test]
    fn regions_are_fair_and_bad_clocks_or_indices_are_rejected() {
        let mut scenes = Scenes::<4>::new(10).unwrap();
        for i in 0..4 { scenes.configure(i,true,true,Motion::Live).unwrap(); }
        for i in 0..4 {
            let j=scenes.take(i as u64,true).unwrap().unwrap();
            assert_eq!(j.region(),i);
            scenes.finish(j,i as u64,true,true).unwrap();
        }
        assert_eq!(scenes.take(2,true),Err(Error::Clock));
        assert_eq!(scenes.invalidate(4),Err(Error::Region));
        assert_eq!(Scenes::<0>::new(10).unwrap().take(0,true),Ok(None));
        assert!(Scenes::<4>::new(0).is_none());
    }
}
