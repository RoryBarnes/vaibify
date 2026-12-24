#![allow(non_snake_case)]
use vaibify_domain::operationJournal::JournalV1;

pub fn fiReadMovedJournalLength(journalOriginal: JournalV1) -> usize {
    let journalMoved = journalOriginal;
    journalOriginal.flistBorrowOperations().len()
}

fn main() {}
