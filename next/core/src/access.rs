//! Session-scoped operations for the new built-in connection service.
//! Transport authentication, random session IDs and actual VFS/terminal execution
//! are platform responsibilities; this ledger never treats an opcode as consent.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Channel { AstroBox, Android }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Operation { Read, Write, Remove, Terminal, InstallCode }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Decision { Deny, Ask, Allow }
#[derive(Clone, Copy)]
pub struct Policy { pub connection: Decision, pub operations: [Decision; 5] }
impl Default for Policy {
    fn default() -> Self {
        Self { connection: Decision::Ask, operations: [Decision::Allow, Decision::Deny, Decision::Deny, Decision::Deny, Decision::Deny] }
    }
}
impl Operation { fn index(self) -> usize { match self { Self::Read=>0, Self::Write=>1, Self::Remove=>2, Self::Terminal=>3, Self::InstallCode=>4 } } }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Session { serial: u64, channel: Channel }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error { Disabled, Denied, PendingApproval, StaleSession, ClockOverflow }

pub struct Access {
    enabled: bool,
    policies: [Policy; 2],
    active: Option<Session>,
    sequence: u64,
    connection_approved: bool,
    approvals: [bool; 5],
    expires_at: u64,
}
impl Default for Access { fn default() -> Self { Self::new() } }
impl Access {
    pub fn new() -> Self {
        Self { enabled:false, policies:[Policy::default();2], active:None, sequence:0,
            connection_approved:false, approvals:[false;5], expires_at:0 }
    }
    fn index(channel: Channel) -> usize { match channel { Channel::AstroBox=>0, Channel::Android=>1 } }
    pub fn set_enabled(&mut self, enabled: bool) { self.enabled=enabled; if !enabled { self.disconnect(); } }
    pub fn disconnect(&mut self) { self.active=None;self.connection_approved=false;self.approvals=[false;5];self.expires_at=0; }
    /// Channel comes from the authenticated transport adapter, not HELLO bytes.
    pub fn open(&mut self, channel:Channel, now:u64, ttl:u32) -> Result<Session,Error> {
        if !self.enabled { return Err(Error::Disabled); }
        self.disconnect();
        let policy=self.policies[Self::index(channel)];
        if policy.connection==Decision::Deny { return Err(Error::Denied); }
        self.sequence=self.sequence.checked_add(1).ok_or(Error::ClockOverflow)?;
        self.expires_at=now.checked_add(ttl as u64).ok_or(Error::ClockOverflow)?;
        let session=Session {serial:self.sequence,channel};self.active=Some(session);
        self.connection_approved=policy.connection==Decision::Allow;
        Ok(session)
    }
    fn live(&self, session:Session, now:u64)->Result<(),Error> {
        if !self.enabled { return Err(Error::Disabled); }
        if self.active!=Some(session)||now>=self.expires_at { return Err(Error::StaleSession); }
        Ok(())
    }
    /// Must only be called by a trusted local UI decision, never a remote grant.
    pub fn approve_connection(&mut self, session:Session, now:u64)->Result<(),Error> {
        self.live(session,now)?;self.connection_approved=true;Ok(())
    }
    pub fn approve_operation(&mut self, session:Session, operation:Operation, now:u64)->Result<(),Error> {
        self.live(session,now)?;
        if !self.connection_approved { return Err(Error::PendingApproval); }
        match self.policies[Self::index(session.channel)].operations[operation.index()] {
            Decision::Deny=>Err(Error::Denied),
            _=>{self.approvals[operation.index()]=true;Ok(())}
        }
    }
    pub fn check(&self, session:Session, operation:Operation, now:u64)->Result<(),Error> {
        self.live(session,now)?;
        if !self.connection_approved { return Err(Error::PendingApproval); }
        match self.policies[Self::index(session.channel)].operations[operation.index()] {
            Decision::Deny=>Err(Error::Denied),
            Decision::Ask if !self.approvals[operation.index()]=>Err(Error::PendingApproval),
            _=>Ok(())
        }
    }
    pub fn renew(&mut self, session:Session, now:u64, ttl:u32)->Result<(),Error> {
        self.live(session,now)?;
        self.expires_at=now.checked_add(ttl as u64).ok_or(Error::ClockOverflow)?;Ok(())
    }
    /// Policy changes revoke outstanding approvals for this transport.
    pub fn set_policy(&mut self, channel:Channel, policy:Policy) {
        self.policies[Self::index(channel)]=policy;
        if self.active.is_some_and(|session|session.channel==channel) { self.disconnect(); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn connection_confirmation_does_not_enable_writes_terminal_or_installation() {
        let mut a=Access::new();a.set_enabled(true);
        let s=a.open(Channel::Android,0,100).unwrap();
        assert_eq!(a.check(s,Operation::Read,1),Err(Error::PendingApproval));
        a.approve_connection(s,1).unwrap();assert_eq!(a.check(s,Operation::Read,1),Ok(()));
        for op in [Operation::Write,Operation::Remove,Operation::Terminal,Operation::InstallCode] {
            assert_eq!(a.check(s,op,1),Err(Error::Denied));
            assert_eq!(a.approve_operation(s,op,1),Err(Error::Denied));
        }
    }
    #[test]
    fn changing_policy_or_transport_drops_old_approvals() {
        let mut a=Access::new();a.set_enabled(true);
        let s=a.open(Channel::Android,0,100).unwrap();a.approve_connection(s,0).unwrap();
        let next=a.open(Channel::AstroBox,1,100).unwrap();
        assert_eq!(a.check(s,Operation::Read,2),Err(Error::StaleSession));
        assert_eq!(a.check(next,Operation::Read,2),Err(Error::PendingApproval));
        a.set_policy(Channel::AstroBox,Policy::default());
        assert_eq!(a.approve_connection(next,2),Err(Error::StaleSession));
    }
    #[test]
    fn asking_for_code_installation_is_independent_from_file_write_access() {
        let mut a=Access::new();a.set_enabled(true);
        let mut policy=Policy::default();policy.operations[1]=Decision::Allow;policy.operations[4]=Decision::Ask;
        a.set_policy(Channel::AstroBox,policy);
        let s=a.open(Channel::AstroBox,10,100).unwrap();a.approve_connection(s,11).unwrap();
        assert_eq!(a.check(s,Operation::Write,12),Ok(()));
        assert_eq!(a.check(s,Operation::InstallCode,12),Err(Error::PendingApproval));
        a.approve_operation(s,Operation::InstallCode,12).unwrap();
        assert_eq!(a.check(s,Operation::InstallCode,13),Ok(()));
    }
    #[test]
    fn expiration_disable_and_disconnect_fail_closed() {
        let mut a=Access::new();assert_eq!(a.open(Channel::Android,0,10),Err(Error::Disabled));
        a.set_enabled(true);let s=a.open(Channel::Android,0,10).unwrap();a.approve_connection(s,1).unwrap();
        assert_eq!(a.renew(s,10,10),Err(Error::StaleSession));
        assert_eq!(a.check(s,Operation::Read,10),Err(Error::StaleSession));
        a.set_enabled(false);assert_eq!(a.check(s,Operation::Read,2),Err(Error::Disabled));
        a.set_enabled(true);assert_eq!(a.check(s,Operation::Read,2),Err(Error::StaleSession));
    }
}
