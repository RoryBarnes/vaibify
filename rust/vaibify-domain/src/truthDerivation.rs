//! Pure private truth-derivation prototype; no observations, persistence or admission.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

use alloc::collections::{btree_map::Entry, BTreeMap, BTreeSet};
use alloc::string::{String, ToString};
use alloc::vec;
use alloc::vec::Vec;

use crate::unicodeUppercase::{IA_DECIMAL_ZEROES, LIST_UPPERCASE_MAPPINGS};

pub const T_TEST_CATEGORY_AXIS_KEYS: [(&str, &str); 3] = [
    ("integrity", "sIntegrity"), ("qualitative", "sQualitative"),
    ("quantitative", "sQuantitative"),
];
pub const T_UNICODE_CASE_VERSION: (u8, u8, u8) = crate::unicodeUppercase::T_UNICODE_VERSION;
const I_MAXIMUM_INTEGER_TEXT_DIGITS: usize = 4300;


pub use crate::operationJournal::{
    PythonString as TruthString, StringInputError as TruthStringInputError,
};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TruthInteger {
    sCanonicalDecimal: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum TruthIntegerInputError {
    NoDigits,
    NotDecimal,
}

impl TruthInteger {
    /// Decimal description of an already-decoded Python integer, not a raw-number parser.
    pub fn fiCreateFromDecimal(sDecimal: &str) -> Result<Self, TruthIntegerInputError> {
        let (bNegative, sDigits) = match sDecimal.strip_prefix('-') {
            Some(sRemaining) => (true, sRemaining),
            None => (false, sDecimal),
        };
        if sDigits.is_empty() { return Err(TruthIntegerInputError::NoDigits); }
        if !sDigits.bytes().all(|iByte| iByte.is_ascii_digit()) {
            return Err(TruthIntegerInputError::NotDecimal);
        }
        let sMagnitude = sDigits.trim_start_matches('0');
        let mut sCanonicalDecimal = String::new();
        if sMagnitude.is_empty() {
            sCanonicalDecimal.push('0');
        } else {
            if bNegative { sCanonicalDecimal.push('-'); }
            sCanonicalDecimal.push_str(sMagnitude);
        }
        Ok(Self { sCanonicalDecimal })
    }

    pub fn fsBorrowCanonicalDecimal(&self) -> &str {
        &self.sCanonicalDecimal
    }

    fn fbEqualsFloat(&self, dNumber: f64) -> bool {
        if dNumber == 0.0 { return self.sCanonicalDecimal == "0"; }
        if !dNumber.is_finite() { return false; }
        let iBits = dNumber.to_bits();
        let iEncodedExponent = ((iBits >> 52) & 0x7ff) as i32;
        let mut iMagnitude = iBits & ((1_u64 << 52) - 1);
        let mut iPowerOfTwo = -1074;
        if iEncodedExponent != 0 {
            iMagnitude |= 1_u64 << 52;
            iPowerOfTwo = iEncodedExponent - 1023 - 52;
        }
        if iPowerOfTwo < 0 {
            let iRightShift = (-iPowerOfTwo) as u32;
            if iRightShift >= 64 || iMagnitude & ((1_u64 << iRightShift) - 1) != 0 {
                return false;
            }
            iMagnitude >>= iRightShift;
            iPowerOfTwo = 0;
        }
        let mut listDigits: Vec<u8> = iMagnitude.to_string().bytes().rev()
            .map(|iByte| iByte - b'0').collect();
        for _ in 0..iPowerOfTwo {
            let mut iCarry = 0;
            for iDigit in &mut listDigits {
                let iProduct = *iDigit * 2 + iCarry;
                *iDigit = iProduct % 10;
                iCarry = iProduct / 10;
            }
            if iCarry != 0 { listDigits.push(iCarry); }
        }
        let mut sDecimal = String::new();
        if iBits >> 63 != 0 { sDecimal.push('-'); }
        sDecimal.extend(listDigits.iter().rev().map(|iDigit| char::from(b'0' + *iDigit)));
        self.sCanonicalDecimal == sDecimal
    }
}

/// Compatibility inputs owned by this leaf only; not an application JSON framework.
#[derive(Clone, Debug)]
pub enum TruthValue {
    Null,
    Boolean(bool),
    Integer(TruthInteger),
    Float(f64),
    String(TruthString),
    List(Vec<TruthValue>),
    Object(TruthObject),
}

impl TruthValue {
    fn fbIsTruthy(&self) -> bool {
        match self {
            Self::Null => false,
            Self::Boolean(bValue) => *bValue,
            Self::Integer(iValue) => iValue.sCanonicalDecimal != "0",
            Self::Float(dValue) => *dValue != 0.0,
            Self::String(sValue) => !sValue.flistBorrowCodepoints().is_empty(),
            Self::List(listValues) => !listValues.is_empty(),
            Self::Object(dictValues) => !dictValues.listEntries.is_empty(),
        }
    }

    fn fbEqualsUnicode(&self, sText: &str) -> bool {
        matches!(self, Self::String(sValue) if sValue.fbEqualsUnicode(sText))
    }
}

impl PartialEq for TruthValue {
    fn eq(&self, jsonOther: &Self) -> bool {
        match (self, jsonOther) {
            (Self::Null, Self::Null) => true,
            (Self::Boolean(bLeft), Self::Boolean(bRight)) => bLeft == bRight,
            (Self::Integer(iLeft), Self::Integer(iRight)) => iLeft == iRight,
            (Self::Float(dLeft), Self::Float(dRight)) => dLeft == dRight,
            (Self::String(sLeft), Self::String(sRight)) => sLeft == sRight,
            (Self::List(listLeft), Self::List(listRight)) => listLeft == listRight,
            (Self::Object(dictLeft), Self::Object(dictRight)) => dictLeft == dictRight,
            (Self::Boolean(bValue), Self::Integer(iValue))
            | (Self::Integer(iValue), Self::Boolean(bValue)) => {
                iValue.sCanonicalDecimal == if *bValue { "1" } else { "0" }
            }
            (Self::Boolean(bValue), Self::Float(dValue))
            | (Self::Float(dValue), Self::Boolean(bValue)) => {
                *dValue == if *bValue { 1.0 } else { 0.0 }
            }
            (Self::Integer(iValue), Self::Float(dValue))
            | (Self::Float(dValue), Self::Integer(iValue)) => iValue.fbEqualsFloat(*dValue),
            _ => false,
        }
    }
}

#[derive(Clone, Debug)]
pub struct TruthObject {
    listEntries: Vec<(TruthString, TruthValue)>,
    dictEntryIndices: BTreeMap<TruthString, usize>,
}

impl TruthObject {
    pub fn fdictCreateEmpty() -> Self {
        Self { listEntries: Vec::new(), dictEntryIndices: BTreeMap::new() }
    }

    pub fn fnInsert(&mut self, sKey: TruthString, jsonValue: TruthValue) {
        match self.dictEntryIndices.entry(sKey) {
            Entry::Occupied(dictIndexEntry) => {
                // Only this method appends entries/indices; no method removes or reorders them.
                let tStoredEntry = self.listEntries.get_mut(*dictIndexEntry.get())
                    .expect("private truth-object index must reference its ordered entry");
                tStoredEntry.1 = jsonValue;
            }
            Entry::Vacant(dictIndexEntry) => {
                let iEntryIndex = self.listEntries.len();
                self.listEntries.push((dictIndexEntry.key().clone(), jsonValue));
                let _ = dictIndexEntry.insert(iEntryIndex);
            }
        }
    }

    pub fn flistBorrowEntries(&self) -> &[(TruthString, TruthValue)] {
        &self.listEntries
    }

    fn foptionaljsonFind(&self, sKey: &TruthString) -> Option<&TruthValue> {
        self.dictEntryIndices.get(sKey).map(|iEntryIndex| {
            &self.listEntries.get(*iEntryIndex)
                .expect("private truth-object index must reference its ordered entry").1
        })
    }

    fn foptionaljsonFindUnicode(&self, sKey: &str) -> Option<&TruthValue> {
        self.foptionaljsonFind(&TruthString::fsCreateFromUnicode(sKey))
    }

    fn fnInsertUnicode(&mut self, sKey: &str, jsonValue: TruthValue) {
        self.fnInsert(TruthString::fsCreateFromUnicode(sKey), jsonValue);
    }
}

impl PartialEq for TruthObject {
    fn eq(&self, dictOther: &Self) -> bool {
        self.listEntries.len() == dictOther.listEntries.len()
            && self.listEntries.iter().all(|(sKey, jsonValue)| {
                dictOther.foptionaljsonFind(sKey).is_some_and(|jsonOther| jsonValue == jsonOther)
            })
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TruthDerivationError {
    AttributeError,
    ValueError,
    TypeError,
    OverflowError,
}

#[derive(Clone, Debug, PartialEq)]
pub struct TestAxes {
    dictFields: TruthObject,
}

impl TestAxes {
    pub fn fdictBorrowFields(&self) -> &TruthObject {
        &self.dictFields
    }
}

fn fdictRequireObject(jsonInput: &TruthValue) -> Result<&TruthObject, TruthDerivationError> {
    match jsonInput {
        TruthValue::Object(dictInput) => Ok(dictInput),
        _ => Err(TruthDerivationError::AttributeError),
    }
}

fn fjsonCreateText(sText: &str) -> TruthValue {
    TruthValue::String(TruthString::fsCreateFromUnicode(sText))
}

fn flistReadIterable(jsonInput: &TruthValue) -> Result<Vec<TruthValue>, TruthDerivationError> {
    match jsonInput {
        TruthValue::List(listValues) => Ok(listValues.clone()),
        TruthValue::Object(dictValues) => Ok(dictValues.listEntries.iter()
            .map(|(sKey, _)| TruthValue::String(sKey.clone())).collect()),
        TruthValue::String(sText) => Ok(sText.flistBorrowCodepoints().iter().map(|iCodepoint| {
            TruthValue::String(TruthString::fsCreateFromCodepoints(vec![*iCodepoint])
                .expect("a code point borrowed from a validated PythonString remains in range"))
        }).collect()),
        _ => Err(TruthDerivationError::TypeError),
    }
}

pub fn fsRunVerdictFromHashes(
    jsonExpected: &TruthValue, jsonOnDisk: &TruthValue,
) -> Result<TruthString, TruthDerivationError> {
    if !jsonExpected.fbIsTruthy() { return Ok(TruthString::fsCreateFromUnicode("unrecorded")); }
    let dictExpected = fdictRequireObject(jsonExpected)?;
    let optionaldictOnDisk = if jsonOnDisk.fbIsTruthy() {
        Some(fdictRequireObject(jsonOnDisk)?)
    } else { None };
    let mut bAnyMissing = false;
    let mut bAnyChanged = false;
    for (sPath, jsonExpectedHash) in &dictExpected.listEntries {
        let optionaljsonActual = optionaldictOnDisk.and_then(|dictOnDisk| dictOnDisk.foptionaljsonFind(sPath));
        match optionaljsonActual {
            Some(jsonActual) if jsonActual.fbIsTruthy() => {
                if jsonActual != jsonExpectedHash { bAnyChanged = true; }
            }
            _ => bAnyMissing = true,
        }
    }
    Ok(TruthString::fsCreateFromUnicode(if bAnyMissing { "outputs-missing" }
        else if bAnyChanged { "outputs-changed" } else { "match" }))
}

pub fn frecordComputeTestAxes(
    jsonLatestRun: &TruthValue, jsonOnDiskHashes: &TruthValue,
    jsonAvailableCategories: &TruthValue, jsonCategoryStates: &TruthValue,
) -> Result<TestAxes, TruthDerivationError> {
    if !jsonLatestRun.fbIsTruthy() { return Ok(frecordCreateEmptyTestAxes()); }
    let dictLatestRun = fdictRequireObject(jsonLatestRun)?;
    let jsonEmpty = TruthValue::Object(TruthObject::fdictCreateEmpty());
    let jsonExpected = dictLatestRun.foptionaljsonFindUnicode("dictOutputHashes")
        .filter(|jsonValue| jsonValue.fbIsTruthy()).unwrap_or(&jsonEmpty);
    let listChanged = flistChangedOutputs(jsonExpected, jsonOnDiskHashes)?;
    let mut dictFields = TruthObject::fdictCreateEmpty();
    dictFields.fnInsertUnicode("sUser", fjsonCreateText(""));
    dictFields.fnInsertUnicode("sLastTestRun", dictLatestRun.foptionaljsonFindUnicode("sRunAtUtc")
        .cloned().unwrap_or_else(|| fjsonCreateText("")));
    dictFields.fnInsertUnicode("listModifiedFiles", TruthValue::List(listChanged.into_iter()
        .map(TruthValue::String).collect()));
    let dictStates = if jsonCategoryStates.fbIsTruthy() {
        fdictRequireObject(jsonCategoryStates)?
    } else { fdictRequireObject(&jsonEmpty)? };
    fnFillCategoryAxes(&mut dictFields, dictStates, jsonAvailableCategories)?;
    fnFillUnitTestAxis(&mut dictFields, dictStates)?;
    Ok(TestAxes { dictFields })
}

fn frecordCreateEmptyTestAxes() -> TestAxes {
    let mut dictFields = TruthObject::fdictCreateEmpty();
    dictFields.fnInsertUnicode("sUser", fjsonCreateText(""));
    dictFields.fnInsertUnicode("sLastTestRun", fjsonCreateText(""));
    dictFields.fnInsertUnicode("listModifiedFiles", TruthValue::List(Vec::new()));
    dictFields.fnInsertUnicode("sUnitTest", fjsonCreateText("untested"));
    for (_, sAxisKey) in T_TEST_CATEGORY_AXIS_KEYS {
        dictFields.fnInsertUnicode(sAxisKey, fjsonCreateText("untested"));
    }
    TestAxes { dictFields }
}

fn flistChangedOutputs(
    jsonExpected: &TruthValue, jsonOnDisk: &TruthValue,
) -> Result<Vec<TruthString>, TruthDerivationError> {
    let dictExpected = fdictRequireObject(jsonExpected)?;
    let mut listChanged = Vec::new();
    for (sPath, jsonExpectedHash) in &dictExpected.listEntries {
        // Python consults .get only during iteration: an empty baseline ignores null observation.
        let dictOnDisk = fdictRequireObject(jsonOnDisk)?;
        if let Some(jsonActual) = dictOnDisk.foptionaljsonFind(sPath) {
            if jsonActual.fbIsTruthy() && jsonActual != jsonExpectedHash {
                listChanged.push(sPath.clone());
            }
        }
    }
    listChanged.sort();
    Ok(listChanged)
}

fn fnFillCategoryAxes(
    dictFields: &mut TruthObject, dictStates: &TruthObject, jsonAvailable: &TruthValue,
) -> Result<(), TruthDerivationError> {
    let mut setSeen = BTreeSet::new();
    for (sCategory, jsonState) in &dictStates.listEntries {
        let dictState = fdictRequireObject(jsonState)?;
        if !fbHasMarkerInformation(dictState) { continue; }
        dictFields.fnInsert(fsAxisKeyForCategory(sCategory), fjsonMarkerAxisFromState(dictState));
        let _ = setSeen.insert(sCategory.clone());
    }
    if jsonAvailable.fbIsTruthy() {
        for jsonCategory in flistReadIterable(jsonAvailable)? {
            let sCategory = match jsonCategory {
                TruthValue::String(sCategory) => sCategory,
                _ => return Err(TruthDerivationError::TypeError),
            };
            if !setSeen.contains(&sCategory) {
                let sKey = fsAxisKeyForCategory(&sCategory);
                if dictFields.foptionaljsonFind(&sKey).is_none() {
                    dictFields.fnInsert(sKey, fjsonCreateText("untested"));
                }
            }
        }
    }
    Ok(())
}

fn fbHasMarkerInformation(dictState: &TruthObject) -> bool {
    dictState.foptionaljsonFindUnicode("bHasMarkerInfo").is_some_and(TruthValue::fbIsTruthy)
}

fn fjsonMarkerAxisFromState(dictState: &TruthObject) -> TruthValue {
    if let Some(jsonState) = dictState.foptionaljsonFindUnicode("sState") {
        if jsonState.fbEqualsUnicode("passed") { return fjsonCreateText("passed-from-marker"); }
        if jsonState.fbEqualsUnicode("failed") { return fjsonCreateText("failed"); }
    }
    if let Some(jsonReason) = dictState.foptionaljsonFindUnicode("sNotCurrentBecause") {
        if jsonReason.fbEqualsUnicode("outputs-changed") || jsonReason.fbEqualsUnicode("outputs-missing") {
            return jsonReason.clone();
        }
    }
    fjsonCreateText("untested")
}

fn fsAxisKeyForCategory(sCategory: &TruthString) -> TruthString {
    let mut listCodepoints = vec![u32::from('s')];
    if let Some((iFirst, listRemaining)) = sCategory.flistBorrowCodepoints().split_first() {
        match LIST_UPPERCASE_MAPPINGS.binary_search_by_key(iFirst, |tMapping| tMapping.0) {
            Ok(iMappingIndex) => {
                let tMapping = LIST_UPPERCASE_MAPPINGS.get(iMappingIndex)
                    .expect("binary search must reference an existing generated uppercase entry");
                listCodepoints.extend_from_slice(tMapping.1);
            }
            Err(_) => listCodepoints.push(*iFirst),
        }
        listCodepoints.extend_from_slice(listRemaining);
    }
    TruthString::fsCreateFromCodepoints(listCodepoints)
        .expect("validated source code points and pinned Unicode mappings remain in range")
}

fn fnFillUnitTestAxis(
    dictFields: &mut TruthObject, dictStates: &TruthObject,
) -> Result<(), TruthDerivationError> {
    let mut listAxes = Vec::new();
    for (sCategory, jsonState) in &dictStates.listEntries {
        let dictState = fdictRequireObject(jsonState)?;
        if fbHasMarkerInformation(dictState) {
            // Category fill inserted this key and available defaults cannot remove/replace it.
            listAxes.push(dictFields.foptionaljsonFind(&fsAxisKeyForCategory(sCategory))
                .expect("every marked category must already have a derived axis"));
        }
    }
    let jsonUnitTest = if listAxes.iter().any(|jsonAxis| jsonAxis.fbEqualsUnicode("failed")) {
        fjsonCreateText("failed")
    } else if let Some(jsonFirst) = listAxes.first() {
        if listAxes.iter().all(|jsonAxis| *jsonAxis == *jsonFirst) {
            (**jsonFirst).clone()
        } else { fjsonCreateText("untested") }
    } else { fjsonCreateText("untested") };
    dictFields.fnInsertUnicode("sUnitTest", jsonUnitTest);
    Ok(())
}

pub fn fsAggregateUnitTestFromAxes(jsonAxisValues: &TruthValue) -> Result<TruthString, TruthDerivationError> {
    if !jsonAxisValues.fbIsTruthy() { return Ok(TruthString::fsCreateFromUnicode("unnecessary")); }
    if let TruthValue::String(sText) = jsonAxisValues {
        let sNeedle = TruthString::fsCreateFromUnicode("failed");
        let iaNeedle = sNeedle.flistBorrowCodepoints();
        if sText.flistBorrowCodepoints().windows(iaNeedle.len()).any(|listWindow| listWindow == iaNeedle) {
            return Ok(TruthString::fsCreateFromUnicode("failed"));
        }
    }
    let listAxes = flistReadIterable(jsonAxisValues)?;
    let sStatus = if listAxes.iter().any(|jsonAxis| jsonAxis.fbEqualsUnicode("failed")) { "failed" }
        else if listAxes.iter().any(|jsonAxis| {
            !["passed", "passed-from-marker", "unnecessary"].iter().any(|sGreen| jsonAxis.fbEqualsUnicode(sGreen))
        }) { "untested" }
        else if listAxes.iter().any(|jsonAxis| jsonAxis.fbEqualsUnicode("passed-from-marker")) { "passed-from-marker" }
        else if listAxes.iter().any(|jsonAxis| jsonAxis.fbEqualsUnicode("passed")) { "passed" }
        else { "unnecessary" };
    Ok(TruthString::fsCreateFromUnicode(sStatus))
}

pub fn fsResolveCategoryAxisFromState(jsonState: &TruthValue) -> Result<TruthString, TruthDerivationError> {
    if !jsonState.fbIsTruthy() { return Ok(TruthString::fsCreateFromUnicode("untested")); }
    let dictState = fdictRequireObject(jsonState)?;
    let sStatus = match dictState.foptionaljsonFindUnicode("sState") {
        Some(jsonValue) if jsonValue.fbEqualsUnicode("passed") => "passed",
        Some(jsonValue) if jsonValue.fbEqualsUnicode("failed") => "failed",
        _ => "untested",
    };
    Ok(TruthString::fsCreateFromUnicode(sStatus))
}

pub fn fsResolveUnitTestFromExitCode(jsonExitCode: &TruthValue) -> Result<TruthString, TruthDerivationError> {
    if !jsonExitCode.fbIsTruthy() { return Ok(TruthString::fsCreateFromUnicode("passed")); }
    let bZero = match jsonExitCode {
        TruthValue::Integer(iExitCode) => iExitCode.sCanonicalDecimal == "0",
        TruthValue::Boolean(bExitCode) => !*bExitCode,
        TruthValue::Float(dExitCode) => {
            if dExitCode.is_nan() { return Err(TruthDerivationError::ValueError); }
            if dExitCode.is_infinite() { return Err(TruthDerivationError::OverflowError); }
            *dExitCode > -1.0 && *dExitCode < 1.0
        }
        TruthValue::String(sExitCode) => fbParseIntegerStringIsZero(sExitCode)?,
        _ => return Err(TruthDerivationError::TypeError),
    };
    Ok(TruthString::fsCreateFromUnicode(if bZero { "passed" } else { "failed" }))
}

fn fbParseIntegerStringIsZero(sText: &TruthString) -> Result<bool, TruthDerivationError> {
    let mut listDigits = sText.flistBorrowCodepoints();
    while let Some((iFirst, listRemaining)) = listDigits.split_first() {
        if !fbIsIntegerWhitespace(*iFirst) { break; }
        listDigits = listRemaining;
    }
    while let Some((iLast, listRemaining)) = listDigits.split_last() {
        if !fbIsIntegerWhitespace(*iLast) { break; }
        listDigits = listRemaining;
    }
    if let Some((iFirst, listRemaining)) = listDigits.split_first() {
        if *iFirst == u32::from('+') || *iFirst == u32::from('-') { listDigits = listRemaining; }
    }
    let mut bPreviousDigit = false;
    let mut bAnyNonzero = false;
    let mut iDigitCount = 0;
    for iCodepoint in listDigits {
        if *iCodepoint == u32::from('_') && bPreviousDigit {
            bPreviousDigit = false;
            continue;
        }
        let optionaliDigit = IA_DECIMAL_ZEROES.iter().find_map(|iZero| {
            if *iCodepoint >= *iZero && *iCodepoint - *iZero < 10 { Some(*iCodepoint - *iZero) } else { None }
        });
        match optionaliDigit {
            Some(iDigit) => {
                iDigitCount += 1;
                bPreviousDigit = true;
                bAnyNonzero |= iDigit != 0;
            }
            None => return Err(TruthDerivationError::ValueError),
        }
    }
    if !bPreviousDigit || iDigitCount > I_MAXIMUM_INTEGER_TEXT_DIGITS {
        return Err(TruthDerivationError::ValueError);
    }
    Ok(!bAnyNonzero)
}

fn fbIsIntegerWhitespace(iCodepoint: u32) -> bool {
    matches!(iCodepoint, 0x9..=0xd | 0x20 | 0x85 | 0xa0 | 0x1680
        | 0x2000..=0x200a | 0x2028 | 0x2029 | 0x202f | 0x205f | 0x3000)
}
