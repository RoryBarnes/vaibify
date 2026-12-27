//! Shared native application entry points; no production host flip.
#![deny(unsafe_code)]
#![deny(unused_must_use)]

pub mod nativeBootstrap;
pub mod journalReadBoundary;
pub mod journalJsonString;
pub mod journalJsonNumber;
pub mod journalJsonValue;
pub mod journalJsonEncoding;
pub mod journalSnapshotClassification;
pub mod hostHeaderBoundary;
pub mod journalDiskCapture;
pub(crate) mod journalResourceLease;
pub(crate) mod journalDiskStore;
pub(crate) mod journalSession;
pub mod intendedRootRead;

pub mod browserBootstrap;
mod pythonCharacters;
mod sessionTimeout;
mod testMarkerContract;
mod markerFileVerdicts;
mod stepFileTimes;
mod stepLevelWarnings;
mod levelCells;
mod stepLevelCells;
mod stepRepoPaths;
mod declaredBinaries;
mod calendarClock;
mod containerMemory;
mod containerLimits;
mod containerReadiness;
mod resourceMonitor;
mod pendingContainerReads;
mod cgroupMemory;
mod executionOutput;
mod pipelineRunEvents;
mod modTimeBaseline;
mod pipelineTestRunner;
mod pipelineValidator;
mod runAnnouncements;
mod runResults;
mod remoteDataRecords;
mod pipelineState;
mod pipelineSteps;
mod commandStatus;
pub mod nativeBootstrapHttp;
pub mod nativeApplication;
pub(crate) mod requestJsonEncoding;
pub(crate) mod resourceAcquisition;
pub(crate) mod ownedChild;

pub mod dockerDaemon;
pub(crate) mod containerFailure;

pub mod dockerContainerRead;

pub mod dockerExecRead;
pub(crate) mod canonicalJournalOwner;
