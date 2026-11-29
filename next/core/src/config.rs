//! Small transactional settings store and independently specified CXS1 records.
//! CRC detects storage damage, not malicious edits or commercial entitlement.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Setting { pub key: u32, pub value: i64 }
#[derive(Clone, Copy)]
pub struct Rule { pub key: u32, pub minimum: i64, pub maximum: i64, pub default: i64 }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error { UnknownKey, OutOfRange, DuplicateKey, Capacity, RevisionOverflow, Buffer, Format, Integrity }

#[derive(Clone)]
pub struct Config<const N: usize> { entries: [Option<Setting>; N], revision: u32 }
impl<const N: usize> Default for Config<N> { fn default() -> Self { Self::new() } }
impl<const N: usize> Config<N> {
    pub const fn new() -> Self { Self { entries: [None; N], revision: 0 } }
    pub fn revision(&self) -> u32 { self.revision }
    pub fn explicit(&self, key: u32) -> Option<i64> {
        self.entries.iter().flatten().find(|item| item.key == key).map(|item| item.value)
    }
    pub fn value(&self, rule: &Rule) -> i64 { self.explicit(rule.key).unwrap_or(rule.default) }
    pub fn len(&self) -> usize { self.entries.iter().flatten().count() }
    pub fn is_empty(&self) -> bool { self.len() == 0 }
    fn insert(&mut self, setting: Setting, rules: &[Rule]) -> Result<bool, Error> {
        let rule = rules.iter().find(|rule| rule.key == setting.key).ok_or(Error::UnknownKey)?;
        if !(rule.minimum..=rule.maximum).contains(&setting.value) { return Err(Error::OutOfRange); }
        if let Some(slot) = self.entries.iter_mut().find(|slot| slot.is_some_and(|value| value.key == setting.key)) {
            if *slot == Some(setting) { return Ok(false); }
            *slot = Some(setting); return Ok(true);
        }
        let slot = self.entries.iter_mut().find(|slot| slot.is_none()).ok_or(Error::Capacity)?;
        *slot = Some(setting); Ok(true)
    }
    /// Applies the entire batch or none; callers persist a new snapshot before
    /// committing device effects. This does not make a filesystem transactional.
    pub fn update(&mut self, rules: &[Rule], changes: &[Setting]) -> Result<bool, Error> {
        let mut next = self.clone(); let mut changed = false;
        for (index, setting) in changes.iter().enumerate() {
            if changes[..index].iter().any(|other| other.key == setting.key) { return Err(Error::DuplicateKey); }
            changed |= next.insert(*setting, rules)?;
        }
        if changed {
            next.revision = self.revision.checked_add(1).ok_or(Error::RevisionOverflow)?;
            *self = next;
        }
        Ok(changed)
    }
    pub fn encoded_len(&self) -> Result<usize, Error> {
        self.len().checked_mul(12).and_then(|size| size.checked_add(16)).ok_or(Error::Buffer)
    }
    pub fn encode(&self, output: &mut [u8]) -> Result<usize, Error> {
        let size = self.encoded_len()?;
        if output.len() < size || self.len() > u16::MAX as usize { return Err(Error::Buffer); }
        output[..4].copy_from_slice(b"CXS1");
        output[4..6].copy_from_slice(&1u16.to_le_bytes());
        output[6..8].copy_from_slice(&(self.len() as u16).to_le_bytes());
        output[8..12].copy_from_slice(&self.revision.to_le_bytes());
        let mut at = 16;
        for entry in self.entries.iter().flatten() {
            output[at..at + 4].copy_from_slice(&entry.key.to_le_bytes());
            output[at + 4..at + 12].copy_from_slice(&entry.value.to_le_bytes()); at += 12;
        }
        let check = checksum(&output[..12], &output[16..size]);
        output[12..16].copy_from_slice(&check.to_le_bytes());
        Ok(size)
    }
    pub fn decode(input: &[u8], rules: &[Rule]) -> Result<Self, Error> {
        if input.len() < 16 || &input[..4] != b"CXS1" || input[4..6] != [1, 0] { return Err(Error::Format); }
        let count = u16::from_le_bytes([input[6], input[7]]) as usize;
        if count > N { return Err(Error::Capacity); }
        let expected = 16usize.checked_add(count.checked_mul(12).ok_or(Error::Format)?).ok_or(Error::Format)?;
        if input.len() != expected { return Err(Error::Format); }
        let saved = u32::from_le_bytes(input[12..16].try_into().map_err(|_| Error::Format)?);
        if saved != checksum(&input[..12], &input[16..]) { return Err(Error::Integrity); }
        let mut config = Self::new();
        config.revision = u32::from_le_bytes(input[8..12].try_into().map_err(|_| Error::Format)?);
        for record in input[16..].chunks_exact(12) {
            let key = u32::from_le_bytes(record[..4].try_into().map_err(|_| Error::Format)?);
            if config.explicit(key).is_some() { return Err(Error::DuplicateKey); }
            let value = i64::from_le_bytes(record[4..].try_into().map_err(|_| Error::Format)?);
            config.insert(Setting { key, value }, rules)?;
        }
        Ok(config)
    }
}

fn checksum(header: &[u8], payload: &[u8]) -> u32 {
    let mut value = !0u32;
    for byte in header.iter().chain(payload) {
        value ^= *byte as u32;
        for _ in 0..8 { value = (value >> 1) ^ (0xEDB88320u32.wrapping_mul(value & 1)); }
    }
    !value
}

#[cfg(test)]
mod tests {
    use super::*;
    const RULES: &[Rule] = &[
        Rule { key: 1, minimum: 0, maximum: 1, default: 0 },
        Rule { key: 2, minimum: 5, maximum: 120, default: 15 },
        Rule { key: 3, minimum: -200, maximum: 200, default: 0 },
    ];
    #[test]
    fn range_capacity_and_duplicate_failures_do_not_partially_apply_a_batch() {
        let mut config = Config::<2>::new();
        for changes in [
            &[Setting { key: 1, value: 1 }, Setting { key: 2, value: 0 }][..],
            &[Setting { key: 1, value: 1 }, Setting { key: 99, value: 0 }][..],
            &[Setting { key: 1, value: 0 }, Setting { key: 1, value: 1 }][..],
            &[Setting { key: 1, value: 1 }, Setting { key: 2, value: 30 }, Setting { key: 3, value: 10 }][..],
        ] {
            assert!(config.update(RULES, changes).is_err());
            assert_eq!(config.revision(), 0); assert!(config.is_empty());
        }
    }
    #[test]
    fn round_trip_preserves_negative_values_revision_and_default_values() {
        let mut config = Config::<4>::new();
        assert_eq!(config.value(&RULES[1]), 15);
        config.update(RULES, &[Setting { key: 3, value: -25 }, Setting { key: 1, value: 1 }]).unwrap();
        let mut bytes = [0xAB; 64]; let n = config.encode(&mut bytes).unwrap();
        let decoded = Config::<4>::decode(&bytes[..n], RULES).unwrap();
        assert_eq!(decoded.explicit(3), Some(-25)); assert_eq!(decoded.revision(), 1);
        assert_eq!(decoded.value(&RULES[1]), 15); assert!(bytes[n..].iter().all(|b| *b == 0xAB));
        assert!(!config.update(RULES, &[Setting { key: 1, value: 1 }]).unwrap());
        assert_eq!(config.revision(), 1);
    }
    #[test]
    fn all_single_byte_corruption_and_truncated_snapshots_are_rejected() {
        let mut config = Config::<2>::new();
        config.update(RULES, &[Setting { key: 2, value: 30 }]).unwrap();
        let mut bytes = [0; 28]; config.encode(&mut bytes).unwrap();
        for at in 0..bytes.len() {
            let mut broken = bytes; broken[at] ^= 0x80;
            assert!(Config::<2>::decode(&broken, RULES).is_err());
            assert!(Config::<2>::decode(&bytes[..at], RULES).is_err());
        }
    }
    #[test]
    fn checksum_matches_published_ieee_check_vector() {
        assert_eq!(checksum(b"1234", b"56789"), 0xCBF43926);
    }
    #[test]
    fn small_output_does_not_get_partially_written() {
        let config = Config::<2>::new(); let mut bytes = [0xA5; 15];
        assert_eq!(config.encode(&mut bytes), Err(Error::Buffer)); assert_eq!(bytes, [0xA5; 15]);
    }
}
