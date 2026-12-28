//! Iterative ownership of decoded journal trees, including ignored header values.
use super::{DecodedJournalObject, DecodedJournalValue, PythonString};
use alloc::vec::Vec;
use core::{fmt, mem};

enum DecodedCloneFrame<'a> {
    Visit(&'a DecodedJournalValue),
    CompleteArray(usize),
    CompleteObject(&'a DecodedJournalObject),
}

impl Clone for DecodedJournalValue {
    fn clone(&self) -> Self {
        let mut listPending = alloc::vec![DecodedCloneFrame::Visit(self)];
        let mut listCloned = Vec::new();
        while let Some(recordFrame) = listPending.pop() {
            match recordFrame {
                DecodedCloneFrame::Visit(jsonSource) => match jsonSource {
                    Self::Null => listCloned.push(Self::Null),
                    Self::Boolean(bValue) => listCloned.push(Self::Boolean(*bValue)),
                    Self::Integer(iValue) => listCloned.push(Self::Integer(iValue.clone())),
                    Self::Float(dValue) => listCloned.push(Self::Float(f64::from_bits(dValue.to_bits()))),
                    Self::String(sValue) => listCloned.push(Self::String(sValue.clone())),
                    Self::Array(listValues) => {
                        listPending.push(DecodedCloneFrame::CompleteArray(listValues.len()));
                        for jsonChild in listValues.iter().rev() {
                            listPending.push(DecodedCloneFrame::Visit(jsonChild));
                        }
                    }
                    Self::Object(dictValues) => {
                        listPending.push(DecodedCloneFrame::CompleteObject(dictValues));
                        for (_, jsonChild) in dictValues.listEntries.iter().rev() {
                            listPending.push(DecodedCloneFrame::Visit(jsonChild));
                        }
                    }
                },
                DecodedCloneFrame::CompleteArray(iChildren) => {
                    let listChildren = listCloned.split_off(listCloned.len() - iChildren);
                    listCloned.push(Self::Array(listChildren));
                }
                DecodedCloneFrame::CompleteObject(dictSource) => {
                    let listChildren = listCloned.split_off(
                        listCloned.len() - dictSource.listEntries.len(),
                    );
                    let mut dictCloned = DecodedJournalObject::fdictCreateEmpty();
                    for ((sKey, _), jsonChild) in dictSource.listEntries.iter().zip(listChildren) {
                        dictCloned.fnInsertDecoded(sKey.clone(), jsonChild);
                    }
                    listCloned.push(Self::Object(dictCloned));
                }
            }
        }
        listCloned.pop().expect("one decoded input produces exactly one cloned value")
    }
}

impl DecodedJournalValue {
    fn fnDrainChildren(&mut self, listPending: &mut Vec<Self>) {
        match self {
            Self::Array(listChildren) => listPending.append(listChildren),
            Self::Object(dictChildren) => {
                let listEntries = mem::take(&mut dictChildren.listEntries);
                dictChildren.dictEntryIndices.clear();
                for (_, jsonChild) in listEntries {
                    listPending.push(jsonChild);
                }
            }
            _ => {}
        }
    }
}

impl Drop for DecodedJournalValue {
    fn drop(&mut self) {
        let mut listPending = Vec::new();
        self.fnDrainChildren(&mut listPending);
        while let Some(mut jsonChild) = listPending.pop() {
            jsonChild.fnDrainChildren(&mut listPending);
        }
    }
}

impl fmt::Debug for DecodedJournalValue {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Null => formatter.write_str("Null"),
            Self::Boolean(_) => formatter.write_str("Boolean"),
            Self::Integer(_) => formatter.write_str("Integer"),
            Self::Float(_) => formatter.write_str("Float"),
            Self::String(sValue) => formatter.debug_struct("String")
                .field("iCodepoints", &sValue.fiReadLength()).finish(),
            Self::Array(listValues) => formatter.debug_struct("Array")
                .field("iChildren", &listValues.len()).finish(),
            Self::Object(dictValues) => fmt::Debug::fmt(dictValues, formatter),
        }
    }
}

impl Clone for DecodedJournalObject {
    fn clone(&self) -> Self {
        Self {
            listEntries: self.listEntries.iter()
                .map(|(sKey, jsonValue)| (sKey.clone(), jsonValue.clone())).collect(),
            dictEntryIndices: self.dictEntryIndices.clone(),
        }
    }
}

impl fmt::Debug for DecodedJournalObject {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.debug_struct("DecodedJournalObject")
            .field("iEntries", &self.listEntries.len()).finish()
    }
}

impl DecodedJournalObject {
    pub fn flistBorrowEntries(&self) -> &[(PythonString, DecodedJournalValue)] {
        &self.listEntries
    }

    pub fn foptionaljsonFindPythonString(
        &self, sKey: &PythonString,
    ) -> Option<&DecodedJournalValue> {
        self.dictEntryIndices.get(sKey)
            .and_then(|iIndex| self.listEntries.get(*iIndex))
            .map(|(_, jsonValue)| jsonValue)
    }

    pub fn foptionaljsonFindMutable(
        &mut self, sKey: &PythonString,
    ) -> Option<&mut DecodedJournalValue> {
        let iIndex = *self.dictEntryIndices.get(sKey)?;
        self.listEntries.get_mut(iIndex).map(|(_, jsonValue)| jsonValue)
    }

    pub fn fbRemoveDecoded(&mut self, sKey: &PythonString) -> bool {
        let Some(iIndex) = self.dictEntryIndices.remove(sKey) else {
            return false;
        };
        let _ = self.listEntries.remove(iIndex);
        for (iIndex, (sStoredKey, _)) in self.listEntries.iter().enumerate() {
            let _ = self.dictEntryIndices.insert(sStoredKey.clone(), iIndex);
        }
        true
    }
}
