//! How much memory a disposable container may take on this machine.
//!
//! Two amounts of memory count, and they differ on a Mac. What vaibify itself holds, such as an
//! archive on its way from one container to another, is bounded by the memory of the host. What a
//! container holds is bounded by the memory of Docker's machine. No bound is ever below its floor.

use serde_json::{json, Value};

const I_MEBIBYTE: u64 = 1024 * 1024;
const I_FLOOR_ARCHIVE_MEMBER: u64 = 64 * I_MEBIBYTE;
const I_CEILING_ARCHIVE_MEMBER: u64 = 1024 * I_MEBIBYTE;
const I_FLOOR_ARCHIVE_TOTAL: u64 = 512 * I_MEBIBYTE;
const I_FLOOR_CONTAINER_MEMORY: u64 = 1024 * I_MEBIBYTE;
const I_FLOOR_CONTAINER_SCRATCH: u64 = 64 * I_MEBIBYTE;

/// Read the memory of this host in bytes, or 0 when the system does not say.
pub(crate) fn fiReadHostMemory() -> u64 {
    let (iPageSize, iPages) = operatingSystem::ftReadPages();
    if iPageSize <= 0 || iPages <= 0 { return 0; }
    (iPageSize as u64).saturating_mul(iPages as u64)
}

/// Resolve the bounds from the memory of the host and of Docker's machine. 0 means unknown, and
/// then the floors stand.
pub(crate) fn fjsonResolveCapacity(iHostMemory: u64, iDaemonMemory: u64) -> Value {
    // The temporary folder of a container counts as its memory, so it gets only a small part.
    let iContainerMemory = I_FLOOR_CONTAINER_MEMORY.max(iDaemonMemory / 4);
    json!({
        "iArchiveMemberBytes": (iHostMemory / 64).clamp(I_FLOOR_ARCHIVE_MEMBER, I_CEILING_ARCHIVE_MEMBER),
        "iArchiveTotalBytes": I_FLOOR_ARCHIVE_TOTAL.max(iHostMemory / 8),
        "iContainerMemoryBytes": iContainerMemory,
        "iContainerScratchBytes": I_FLOOR_CONTAINER_SCRATCH.max(iContainerMemory / 16),
        "iHostMemoryBytes": iHostMemory,
        "iDaemonMemoryBytes": iDaemonMemory,
    })
}

#[allow(unsafe_code)]
mod operatingSystem {
    /// The size of a page of memory in bytes and the number of pages. Negative when unknown.
    pub(super) fn ftReadPages() -> (i64, i64) {
        // SAFETY: sysconf only reads a number about the system and takes no pointer.
        unsafe { (libc::sysconf(libc::_SC_PAGESIZE) as i64, libc::sysconf(libc::_SC_PHYS_PAGES) as i64) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const I_GIBIBYTE: u64 = 1024 * I_MEBIBYTE;

    #[test]
    fn fnKeepTheFloorsWhenNothingIsKnown() {
        for iMemory in [0, I_GIBIBYTE] {
            let jsonCapacity = fjsonResolveCapacity(iMemory, iMemory);
            assert_eq!(jsonCapacity["iArchiveMemberBytes"], 64 * I_MEBIBYTE);
            assert_eq!(jsonCapacity["iArchiveTotalBytes"], 512 * I_MEBIBYTE);
            assert_eq!(jsonCapacity["iContainerMemoryBytes"], I_GIBIBYTE);
            assert_eq!(jsonCapacity["iContainerScratchBytes"], 64 * I_MEBIBYTE);
        }
    }

    #[test]
    fn fnBoundAContainerByTheMemoryOfDocker() {
        // A Mac with 64 GiB whose Docker has 8 GiB.
        let jsonCapacity = fjsonResolveCapacity(64 * I_GIBIBYTE, 8 * I_GIBIBYTE);
        assert_eq!(jsonCapacity["iContainerMemoryBytes"], 2 * I_GIBIBYTE);
        assert_eq!(jsonCapacity["iContainerScratchBytes"], 128 * I_MEBIBYTE);
        assert_eq!(jsonCapacity["iArchiveTotalBytes"], 8 * I_GIBIBYTE);
        assert_eq!(jsonCapacity["iArchiveMemberBytes"], I_GIBIBYTE);
        assert_eq!(fjsonResolveCapacity(1024 * I_GIBIBYTE, 0)["iArchiveMemberBytes"], I_GIBIBYTE);
    }

    #[test]
    fn fnReadMoreThanNoMemory() {
        assert!(fiReadHostMemory() > 64 * I_MEBIBYTE);
    }
}
