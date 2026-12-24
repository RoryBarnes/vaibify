//! Fixed one-shot journal wire; authority and persistence remain in Python.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]
#[cfg(not(any(target_os = "macos", target_os = "linux")))]
compile_error!("Vaibify journal runtime supports macOS and Linux only");

pub mod journalBridge;

pub mod workflowPlanning;

pub mod workflowFieldTypes;

pub mod workflowSaveProjection;

pub mod ownershipRegistry;
