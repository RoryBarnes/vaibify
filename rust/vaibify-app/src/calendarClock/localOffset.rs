//! The local UTC offset for one instant in the monitor and CLI.
//! No process time-zone changes or access to the returned zone pointer.
#![deny(unsafe_code)]

#[allow(unsafe_code)]
pub(super) fn foptionaliReadLocalOffsetSeconds(iUnixSeconds: i64) -> Option<i64> {
    let iSeconds = libc::time_t::try_from(iUnixSeconds).ok()?;
    let mut recordLocal = std::mem::MaybeUninit::<libc::tm>::zeroed();
    // SAFETY: Both buffers are live, aligned and disjoint. Only a successful
    // localtime_r initializes the calendar result. No pointers escape this call.
    let recordLocal = unsafe {
        if libc::localtime_r(&iSeconds, recordLocal.as_mut_ptr()).is_null() { return None; }
        recordLocal.assume_init()
    };
    let iOffset = i64::from(recordLocal.tm_gmtoff);
    (iOffset.abs_diff(0) < 86400).then_some(iOffset)
}
