//! Fixed-capacity, monotonic-deadline scheduler. No timer is created per feature.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Token { slot: usize, generation: u64 }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error { Full, InvalidPeriod, DeadlineOverflow, StaleToken, NotInFlight }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Visibility { Always, Awake, Foreground }

#[derive(Clone, Copy)]
pub struct Context { pub awake: bool, pub foreground: bool }
impl Context {
    fn allows(self, visibility: Visibility) -> bool {
        match visibility {
            Visibility::Always => true,
            Visibility::Awake => self.awake,
            Visibility::Foreground => self.awake && self.foreground,
        }
    }
}

#[derive(Clone, Copy)]
pub struct Request {
    pub owner: u32,
    pub operation: u32,
    pub deadline: u64,
    pub period: Option<u32>,
    pub visibility: Visibility,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Dispatch { pub token: Token, pub owner: u32, pub operation: u32, pub late_by: u64 }

#[derive(Clone, Copy)]
struct Job { request: Request, generation: u64, in_flight: bool }

pub struct Scheduler<const N: usize> { jobs: [Option<Job>; N], sequence: u64, cursor: usize }

impl<const N: usize> Default for Scheduler<N> { fn default() -> Self { Self::new() } }
impl<const N: usize> Scheduler<N> {
    pub const fn new() -> Self { Self { jobs: [None; N], sequence: 0, cursor: 0 } }
    pub fn schedule(&mut self, request: Request) -> Result<Token, Error> {
        if request.period == Some(0) { return Err(Error::InvalidPeriod); }
        let slot = self.jobs.iter().position(Option::is_none).ok_or(Error::Full)?;
        self.sequence = self.sequence.checked_add(1).ok_or(Error::Full)?;
        let generation = self.sequence;
        self.jobs[slot] = Some(Job { request, generation, in_flight: false });
        Ok(Token { slot, generation })
    }
    fn job(&self, token: Token) -> Result<Job, Error> {
        self.jobs.get(token.slot).copied().flatten()
            .filter(|job| job.generation == token.generation).ok_or(Error::StaleToken)
    }
    pub fn cancel(&mut self, token: Token) -> Result<(), Error> {
        self.job(token)?;
        self.jobs[token.slot] = None;
        Ok(())
    }
    pub fn cancel_owner(&mut self, owner: u32) -> usize {
        let mut removed = 0;
        for slot in &mut self.jobs {
            if slot.is_some_and(|job| job.request.owner == owner) { *slot = None; removed += 1; }
        }
        removed
    }
    /// At most one dispatch per call. Caller applies a total callback budget;
    /// this cannot preempt a native callback that never returns.
    pub fn take_due(&mut self, now: u64, context: Context) -> Option<Dispatch> {
        let mut candidate: Option<(usize, Job)> = None;
        for offset in 0..N {
            let index = (self.cursor + offset) % N;
            let Some(job) = self.jobs[index] else { continue; };
            if job.in_flight || job.request.deadline > now || !context.allows(job.request.visibility) { continue; }
            if candidate.is_none_or(|(_, best)| job.request.deadline < best.request.deadline) {
                candidate = Some((index, job));
            }
        }
        let (index, mut job) = candidate?;
        job.in_flight = true;
        self.jobs[index] = Some(job);
        self.cursor = (index + 1) % N;
        Some(Dispatch {
            token: Token { slot: index, generation: job.generation },
            owner: job.request.owner, operation: job.request.operation,
            late_by: now - job.request.deadline,
        })
    }
    pub fn complete(&mut self, token: Token, now: u64) -> Result<(), Error> {
        let mut job = self.job(token)?;
        if !job.in_flight { return Err(Error::NotInFlight); }
        if let Some(period) = job.request.period {
            let Some(next) = now.checked_add(period as u64) else {
                self.jobs[token.slot] = None;
                return Err(Error::DeadlineOverflow);
            };
            job.request.deadline = next;
            job.in_flight = false;
            self.jobs[token.slot] = Some(job);
        } else { self.jobs[token.slot] = None; }
        Ok(())
    }
    pub fn next_deadline(&self, context: Context) -> Option<u64> {
        self.jobs.iter().flatten().filter(|job| !job.in_flight && context.allows(job.request.visibility))
            .map(|job| job.request.deadline).min()
    }
    pub fn len(&self) -> usize { self.jobs.iter().filter(|slot| slot.is_some()).count() }
    pub fn is_empty(&self) -> bool { self.len() == 0 }
}

#[cfg(test)]
mod tests {
    use super::*;
    const ON: Context = Context { awake: true, foreground: true };
    const OFF: Context = Context { awake: false, foreground: false };
    fn request(owner: u32, deadline: u64, visibility: Visibility) -> Request {
        Request { owner, deadline, visibility, operation: owner + 100, period: None }
    }
    #[test]
    fn context_gates_sleeping_and_background_jobs_without_waking_them() {
        let mut s = Scheduler::<4>::new();
        s.schedule(request(1, 10, Visibility::Foreground)).unwrap();
        s.schedule(request(2, 20, Visibility::Awake)).unwrap();
        s.schedule(request(3, 30, Visibility::Always)).unwrap();
        assert_eq!(s.next_deadline(OFF), Some(30));
        let job = s.take_due(40, OFF).unwrap(); assert_eq!(job.owner, 3);
        s.complete(job.token, 40).unwrap(); assert!(s.take_due(40, OFF).is_none());
        assert_eq!(s.take_due(40, ON).unwrap().owner, 1);
        assert_eq!(s.take_due(40, ON).unwrap().owner, 2);
    }
    #[test]
    fn periodic_missed_deadlines_do_not_create_a_catch_up_burst() {
        let mut s = Scheduler::<1>::new();
        let token = s.schedule(Request { period: Some(1000), ..request(1, 0, Visibility::Awake) }).unwrap();
        s.take_due(60000, ON).unwrap(); assert!(s.take_due(60000, ON).is_none());
        s.complete(token, 60010).unwrap();
        assert_eq!(s.next_deadline(ON), Some(61010));
        assert!(s.take_due(61009, ON).is_none());
        assert!(s.take_due(61010, ON).is_some());
    }
    #[test]
    fn cancelled_in_flight_tokens_cannot_modify_a_reused_slot() {
        let mut s = Scheduler::<1>::new();
        let old = s.schedule(request(1, 0, Visibility::Always)).unwrap();
        s.take_due(1, ON).unwrap(); s.cancel(old).unwrap();
        let new = s.schedule(request(2, 100, Visibility::Always)).unwrap();
        assert_ne!(old, new);
        assert_eq!(s.complete(old, 10), Err(Error::StaleToken));
        assert_eq!(s.cancel(old), Err(Error::StaleToken));
        assert_eq!(s.next_deadline(ON), Some(100));
    }
    #[test]
    fn owner_cancellation_capacity_and_empty_schedulers_are_bounded() {
        let mut empty = Scheduler::<0>::new();
        assert!(empty.take_due(0, ON).is_none());
        assert_eq!(empty.schedule(request(1, 0, Visibility::Always)), Err(Error::Full));
        let mut s = Scheduler::<3>::new();
        s.schedule(request(1, 0, Visibility::Always)).unwrap();
        s.schedule(request(1, 1, Visibility::Always)).unwrap();
        s.schedule(request(2, 2, Visibility::Always)).unwrap();
        assert_eq!(s.schedule(request(3, 3, Visibility::Always)), Err(Error::Full));
        assert_eq!(s.cancel_owner(1), 2); assert_eq!(s.len(), 1);
        assert_eq!(s.take_due(10, ON).unwrap().owner, 2);
    }
    #[test]
    fn invalid_period_and_overflow_are_errors_not_busy_loops() {
        let mut s = Scheduler::<1>::new();
        assert_eq!(s.schedule(Request { period: Some(0), ..request(1, 0, Visibility::Always) }), Err(Error::InvalidPeriod));
        let token = s.schedule(Request { period: Some(100), ..request(1, 0, Visibility::Always) }).unwrap();
        assert_eq!(s.complete(token, 0), Err(Error::NotInFlight));
        s.take_due(u64::MAX, ON).unwrap();
        assert_eq!(s.complete(token, u64::MAX), Err(Error::DeadlineOverflow));
        assert!(s.is_empty());
    }
}
