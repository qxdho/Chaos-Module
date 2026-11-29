//! Product requirements, not imported legacy implementation or page numbers.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Group { Foundation, Desktop, Visual, Watchfaces, Applications, Files, Capture, Device, Developer }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Policy { BuiltIn, OnDemand, UserControlled }

pub struct Feature {
    pub id: &'static str,
    pub group: Group,
    pub policy: Policy,
}

/// Desired functionality only: presence here does not advertise an implemented
/// firmware operation. Completion is recorded separately in the migration ledger.
pub static FEATURES: &[Feature] = &[
    Feature { id: "core.overview", group: Group::Foundation, policy: Policy::BuiltIn },
    Feature { id: "core.connect", group: Group::Foundation, policy: Policy::BuiltIn },
    Feature { id: "core.permissions", group: Group::Foundation, policy: Policy::BuiltIn },
    Feature { id: "core.features", group: Group::Foundation, policy: Policy::BuiltIn },
    Feature { id: "core.recovery", group: Group::Foundation, policy: Policy::BuiltIn },
    Feature { id: "desktop.layout", group: Group::Desktop, policy: Policy::UserControlled },
    Feature { id: "desktop.controls", group: Group::Desktop, policy: Policy::UserControlled },
    Feature { id: "desktop.transitions", group: Group::Desktop, policy: Policy::UserControlled },
    Feature { id: "visual.fonts", group: Group::Visual, policy: Policy::UserControlled },
    Feature { id: "visual.icons", group: Group::Visual, policy: Policy::UserControlled },
    Feature { id: "visual.blur", group: Group::Visual, policy: Policy::UserControlled },
    Feature { id: "visual.background", group: Group::Visual, policy: Policy::UserControlled },
    Feature { id: "watchfaces.library", group: Group::Watchfaces, policy: Policy::OnDemand },
    Feature { id: "watchfaces.rotation", group: Group::Watchfaces, policy: Policy::UserControlled },
    Feature { id: "apps.library", group: Group::Applications, policy: Policy::OnDemand },
    Feature { id: "apps.visibility", group: Group::Applications, policy: Policy::UserControlled },
    Feature { id: "files.browser", group: Group::Files, policy: Policy::OnDemand },
    Feature { id: "files.preview", group: Group::Files, policy: Policy::OnDemand },
    Feature { id: "capture.screenshot", group: Group::Capture, policy: Policy::OnDemand },
    Feature { id: "capture.recording", group: Group::Capture, policy: Policy::OnDemand },
    Feature { id: "device.display", group: Group::Device, policy: Policy::UserControlled },
    Feature { id: "device.haptics", group: Group::Device, policy: Policy::UserControlled },
    Feature { id: "device.clock", group: Group::Device, policy: Policy::OnDemand },
    Feature { id: "device.identity", group: Group::Device, policy: Policy::UserControlled },
    Feature { id: "device.storage", group: Group::Device, policy: Policy::OnDemand },
    Feature { id: "device.log_policy", group: Group::Device, policy: Policy::UserControlled },
    Feature { id: "developer.terminal", group: Group::Developer, policy: Policy::OnDemand },
    Feature { id: "developer.network", group: Group::Developer, policy: Policy::UserControlled },
    Feature { id: "developer.web", group: Group::Developer, policy: Policy::UserControlled },
    Feature { id: "developer.diagnostics", group: Group::Developer, policy: Policy::OnDemand },
];

pub fn find(id: &str) -> Option<&'static Feature> { FEATURES.iter().find(|feature| feature.id == id) }

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ids_are_unique_and_every_group_can_be_found() {
        for (index, feature) in FEATURES.iter().enumerate() {
            assert!(!FEATURES[..index].iter().any(|other| other.id == feature.id));
            assert!(core::ptr::eq(find(feature.id).unwrap(), feature));
        }
        for group in [Group::Foundation, Group::Desktop, Group::Visual, Group::Watchfaces,
            Group::Applications, Group::Files, Group::Capture, Group::Device, Group::Developer] {
            assert!(FEATURES.iter().any(|feature| feature.group == group));
        }
        assert!(find("unknown.feature").is_none());
    }
    #[test]
    fn connection_and_recovery_are_built_in_not_optional_packages() {
        for id in ["core.connect", "core.permissions", "core.features", "core.recovery"] {
            assert_eq!(find(id).unwrap().policy, Policy::BuiltIn);
        }
    }
}
