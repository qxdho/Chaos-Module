//! Ownership ledger for backend resources; allocation and destruction remain
//! explicit backend operations. Failed destruction never silently loses a handle.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Handle { slot: usize, generation: u64 }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error { Full, Stale, WrongOwner }
#[derive(Clone, Copy)]
struct Entry<T: Copy> { owner: u32, generation: u64, value: T }

pub struct Resources<T: Copy, const N: usize> { entries: [Option<Entry<T>>; N], generation: u64 }
impl<T: Copy, const N: usize> Default for Resources<T, N> { fn default() -> Self { Self::new() } }
impl<T: Copy, const N: usize> Resources<T, N> {
    pub const fn new() -> Self { Self { entries: [None; N], generation: 0 } }
    pub fn register(&mut self, owner: u32, value: T) -> Result<Handle, Error> {
        let slot = self.entries.iter().position(Option::is_none).ok_or(Error::Full)?;
        self.generation = self.generation.checked_add(1).ok_or(Error::Full)?;
        self.entries[slot] = Some(Entry { owner, generation: self.generation, value });
        Ok(Handle { slot, generation: self.generation })
    }
    fn entry(&self, owner: u32, handle: Handle) -> Result<Entry<T>, Error> {
        let entry = self.entries.get(handle.slot).copied().flatten()
            .filter(|entry| entry.generation == handle.generation).ok_or(Error::Stale)?;
        if entry.owner != owner { return Err(Error::WrongOwner); }
        Ok(entry)
    }
    pub fn get(&self, owner: u32, handle: Handle) -> Result<T, Error> { Ok(self.entry(owner, handle)?.value) }
    /// Removes the ledger entry only after the backend confirms destruction.
    pub fn release<E>(&mut self, owner: u32, handle: Handle, destroy: impl FnOnce(T) -> Result<(), E>)
        -> Result<(), ReleaseError<E>> {
        let entry = self.entry(owner, handle).map_err(ReleaseError::Ledger)?;
        destroy(entry.value).map_err(ReleaseError::Backend)?;
        self.entries[handle.slot] = None;
        Ok(())
    }
    pub fn count(&self, owner: u32) -> usize {
        self.entries.iter().flatten().filter(|entry| entry.owner == owner).count()
    }
}
#[derive(Debug, PartialEq, Eq)]
pub enum ReleaseError<E> { Ledger(Error), Backend(E) }

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn failed_gpu_or_file_cleanup_stays_owned_and_blocks_drain() {
        let mut ledger = Resources::<u32, 2>::new();
        let handle = ledger.register(7, 100).unwrap();
        assert_eq!(ledger.release(7, handle, |_| Err(9)), Err(ReleaseError::Backend(9)));
        assert_eq!(ledger.count(7), 1); assert_eq!(ledger.get(7, handle), Ok(100));
        ledger.release::<()>(7, handle, |_| Ok(())).unwrap();
        assert_eq!(ledger.count(7), 0); assert_eq!(ledger.get(7, handle), Err(Error::Stale));
    }
    #[test]
    fn another_owner_and_reused_slots_do_not_alias_a_released_handle() {
        let mut ledger = Resources::<i32, 1>::new();
        let old = ledger.register(1, 4).unwrap();
        assert_eq!(ledger.get(2, old), Err(Error::WrongOwner));
        assert_eq!(ledger.release::<()>(2, old, |_| panic!("wrong owner reached backend")), Err(ReleaseError::Ledger(Error::WrongOwner)));
        ledger.release::<()>(1, old, |_| Ok(())).unwrap();
        let new = ledger.register(1, 5).unwrap();
        assert_ne!(old, new); assert_eq!(ledger.get(1, old), Err(Error::Stale));
        assert_eq!(ledger.get(1, new), Ok(5));
    }
}
