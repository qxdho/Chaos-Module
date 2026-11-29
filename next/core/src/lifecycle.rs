//! Explicit state transitions. Native resources must be drained by the adapter;
//! a state change never implies that firmware callbacks or GPU work are gone.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum State { Unloaded, Starting, Active, Draining, ResidentStopped, Faulted }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error { InvalidState, StaleGeneration, ResourcesBusy }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ticket(u64);

pub struct Lifecycle {
    state: State,
    generation: u64,
}

impl Default for Lifecycle { fn default() -> Self { Self::new() } }
impl Lifecycle {
    pub const fn new() -> Self { Self { state: State::Unloaded, generation: 0 } }
    pub fn state(&self) -> State { self.state }
    pub fn start(&mut self) -> Result<Ticket, Error> {
        if !matches!(self.state, State::Unloaded | State::ResidentStopped) { return Err(Error::InvalidState); }
        self.generation = self.generation.checked_add(1).ok_or(Error::InvalidState)?;
        self.state = State::Starting;
        Ok(Ticket(self.generation))
    }
    fn validate(&self, ticket: Ticket) -> Result<(), Error> {
        if ticket.0 != self.generation { Err(Error::StaleGeneration) } else { Ok(()) }
    }
    pub fn ready(&mut self, ticket: Ticket) -> Result<(), Error> {
        self.validate(ticket)?;
        if self.state != State::Starting { return Err(Error::InvalidState); }
        self.state = State::Active;
        Ok(())
    }
    pub fn stop(&mut self) -> Result<(), Error> {
        if !matches!(self.state, State::Active | State::Starting) { return Err(Error::InvalidState); }
        self.state = State::Draining;
        Ok(())
    }
    pub fn accepts_work(&self, ticket: Ticket) -> bool {
        self.state == State::Active && ticket.0 == self.generation
    }
    pub fn drained(&mut self, pending_resources: usize) -> Result<(), Error> {
        if self.state != State::Draining { return Err(Error::InvalidState); }
        if pending_resources != 0 { return Err(Error::ResourcesBusy); }
        // Code stays resident: no physical unload guarantee is made here.
        self.state = State::ResidentStopped;
        Ok(())
    }
    pub fn fault(&mut self) { self.state = State::Faulted; }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stop_rejects_work_and_late_start_completion() {
        let mut life = Lifecycle::new();
        let ticket = life.start().unwrap();
        life.stop().unwrap();
        assert_eq!(life.ready(ticket), Err(Error::InvalidState));
        assert!(!life.accepts_work(ticket));
        assert_eq!(life.drained(1), Err(Error::ResourcesBusy));
        assert_eq!(life.state(), State::Draining);
        life.drained(0).unwrap();
        assert_eq!(life.state(), State::ResidentStopped);
    }
    #[test]
    fn an_old_completion_cannot_activate_a_new_generation() {
        let mut life = Lifecycle::new();
        let old = life.start().unwrap();
        life.ready(old).unwrap();
        assert!(life.accepts_work(old));
        life.stop().unwrap(); life.drained(0).unwrap();
        let new = life.start().unwrap();
        assert_eq!(life.ready(old), Err(Error::StaleGeneration));
        life.ready(new).unwrap();
        assert!(!life.accepts_work(old)); assert!(life.accepts_work(new));
    }
    #[test]
    fn faults_require_recovery_instead_of_automatic_restart() {
        let mut life = Lifecycle::new();
        let ticket = life.start().unwrap(); life.ready(ticket).unwrap();
        life.fault();
        assert!(!life.accepts_work(ticket));
        assert_eq!(life.start(), Err(Error::InvalidState));
    }
}
