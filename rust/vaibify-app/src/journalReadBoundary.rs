//! Pure read observations. These values grant no root, resource, or IO authority.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fmt;
use std::io;

pub const I_MAXIMUM_JOURNAL_READ_BYTES: usize = 262144;

/// Captured bytes await lexical decoding and domain validation, even when empty.
pub struct CapturedJournalBytes {
    baContent: Vec<u8>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JournalReadLimitError {
    pub iObservedBytes: usize,
}

impl CapturedJournalBytes {
    pub fn frecordCapture(baContent: Vec<u8>) -> Result<Self, JournalReadLimitError> {
        if baContent.len() > I_MAXIMUM_JOURNAL_READ_BYTES {
            return Err(JournalReadLimitError { iObservedBytes: baContent.len() });
        }
        Ok(Self { baContent })
    }

    pub fn fbaBorrowBytes(&self) -> &[u8] {
        &self.baContent
    }

    pub fn fbaConsumeBytes(self) -> Vec<u8> {
        self.baContent
    }
}

impl fmt::Display for JournalReadLimitError {
    fn fmt(&self, recordFormatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(recordFormatter, "journal capture exceeds the bounded read size ({} > {})",
            self.iObservedBytes, I_MAXIMUM_JOURNAL_READ_BYTES)
    }
}

impl Error for JournalReadLimitError {}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalReadPhase {
    Open,
    InspectSize,
    Read,
}

#[derive(Debug)]
pub struct JournalReadFailure {
    recordPhase: JournalReadPhase,
    errorRead: io::Error,
}

impl JournalReadFailure {
    pub fn frecordReadPhase(&self) -> JournalReadPhase {
        self.recordPhase
    }

    pub fn ferrorBorrowIoError(&self) -> &io::Error {
        &self.errorRead
    }
}

impl fmt::Display for JournalReadFailure {
    fn fmt(&self, recordFormatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        let sPhase = match self.recordPhase {
            JournalReadPhase::Open => "open",
            JournalReadPhase::InspectSize => "size inspection",
            JournalReadPhase::Read => "read",
        };
        write!(recordFormatter, "journal {sPhase} failed: {}", self.errorRead)
    }
}

impl Error for JournalReadFailure {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        Some(&self.errorRead)
    }
}

/// Memory ownership only: this is neither admission nor a validated journal.
pub enum JournalReadObservation {
    Absent,
    Unreadable(JournalReadFailure),
    Captured(CapturedJournalBytes),
}

pub fn frecordClassifyJournalReadFailure(
    recordPhase: JournalReadPhase, errorRead: io::Error,
) -> JournalReadObservation {
    if recordPhase == JournalReadPhase::Open && errorRead.kind() == io::ErrorKind::NotFound {
        JournalReadObservation::Absent
    } else {
        JournalReadObservation::Unreadable(JournalReadFailure { recordPhase, errorRead })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnKeepCapturedEmptyAndNonUtf8BytesUnclassified() {
        for baExpected in [vec![], vec![255, 0, 123], vec![120, 121]] {
            let recordBytes = CapturedJournalBytes::frecordCapture(baExpected.clone()).unwrap();
            assert_eq!(recordBytes.fbaBorrowBytes(), baExpected.as_slice());
            let recordObservation = JournalReadObservation::Captured(recordBytes);
            match recordObservation {
                JournalReadObservation::Captured(recordOwned) => {
                    assert_eq!(recordOwned.fbaConsumeBytes(), baExpected);
                }
                _ => panic!("captured bytes must not become absence or a read failure"),
            }
        }
    }

    #[test]
    fn fnEnforceTheReadByteBoundary() {
        let recordMaximum = CapturedJournalBytes::frecordCapture(vec![120; 262144]).unwrap();
        assert_eq!(recordMaximum.fbaBorrowBytes().len(), 262144);
        match CapturedJournalBytes::frecordCapture(vec![120; 262145]) {
            Err(errorLimit) => {
                assert_eq!(errorLimit.iObservedBytes, 262145);
                assert!(errorLimit.to_string().contains("bounded read size"));
            }
            Ok(_) => panic!("a capture above the read limit must be refused"),
        }
    }

    #[test]
    fn fnTreatOnlyOpenNotFoundAsAbsent() {
        let recordMissing = frecordClassifyJournalReadFailure(
            JournalReadPhase::Open, io::Error::from(io::ErrorKind::NotFound));
        assert!(matches!(recordMissing, JournalReadObservation::Absent));
        for recordPhase in [JournalReadPhase::InspectSize, JournalReadPhase::Read] {
            let recordMissing = frecordClassifyJournalReadFailure(
                recordPhase, io::Error::from(io::ErrorKind::NotFound));
            match recordMissing {
                JournalReadObservation::Unreadable(errorRead) => {
                    assert_eq!(errorRead.frecordReadPhase(), recordPhase);
                    assert_eq!(errorRead.ferrorBorrowIoError().kind(), io::ErrorKind::NotFound);
                }
                _ => panic!("a later-phase missing error must remain unreadable"),
            }
        }
    }

    #[test]
    fn fnPreserveTheReadErrorAndItsPhase() {
        for (recordPhase, recordKind) in [
            (JournalReadPhase::Open, io::ErrorKind::PermissionDenied),
            (JournalReadPhase::Read, io::ErrorKind::Interrupted),
            (JournalReadPhase::Read, io::ErrorKind::Other),
            (JournalReadPhase::Read, io::ErrorKind::PermissionDenied),
        ] {
            let recordObservation = frecordClassifyJournalReadFailure(
                recordPhase, io::Error::from(recordKind));
            match recordObservation {
                JournalReadObservation::Unreadable(errorRead) => {
                    assert_eq!(errorRead.frecordReadPhase(), recordPhase);
                    assert_eq!(errorRead.ferrorBorrowIoError().kind(), recordKind);
                    assert!(errorRead.source().is_some());
                    assert!(errorRead.to_string().starts_with("journal "));
                }
                _ => panic!("a nonmissing read error must remain unreadable"),
            }
        }
    }
}
