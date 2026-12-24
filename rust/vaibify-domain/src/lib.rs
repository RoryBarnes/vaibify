//! Effect-free domain values and validation shared by Vaibify adapters.
#![no_std]
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

extern crate alloc;

pub mod operationJournal;

mod unicodeUppercase;
pub mod truthDerivation;

pub mod resourceIdentity;

pub mod ownershipIdentity;

pub mod stepLabels;

pub mod stepNames;

pub mod workflowDependencies;

pub mod pythonWhitespace;

pub mod stepExitExplanation;
