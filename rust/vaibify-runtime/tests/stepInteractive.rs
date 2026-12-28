//! Ordinary classifier cases use existing decoded types and shared literal oracles.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, JournalInteger, PythonString};
use vaibify_domain::stepLabels::{fbClassifyDecodedStep, flistCreateStepLabels, foptionaliFindStepIndex};

fn fjsonCreateString(listCodepoints: &[u32]) -> DecodedJournalValue {
    DecodedJournalValue::String(PythonString::fsCreateFromCodepoints(listCodepoints.to_vec()).expect("literal codepoints"))
}

fn fjsonCreateObject(listEntries: Vec<(&str, DecodedJournalValue)>) -> DecodedJournalValue {
    let mut dictValue = DecodedJournalObject::fdictCreateEmpty();
    for (sKey, jsonValue) in listEntries {
        dictValue.fnInsertDecoded(PythonString::fsCreateFromUnicode(sKey), jsonValue);
    }
    DecodedJournalValue::Object(dictValue)
}

#[test]
fn fnClassifyTheLiteralOrdinaryValuesThroughTheRealAdapter() {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/stepInteractive/sharedExpectedOracles.json",
    )).expect("literal expected oracles");
    let listExpected = jsonFixture["listCases"].as_array().expect("literal oracle array");
    assert_eq!(jsonFixture["iSchemaVersion"].as_u64(), Some(1));
    assert_eq!(listExpected.len(), 101);
    let listCases: Vec<(&str, DecodedJournalValue)> = vec![
        ("top-null", DecodedJournalValue::Null),
        ("top-false", DecodedJournalValue::Boolean(false)),
        ("top-true", DecodedJournalValue::Boolean(true)),
        ("top-zero", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("0").expect("literal integer"))),
        ("top-one", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("1").expect("literal integer"))),
        ("top-text", fjsonCreateString(&[0x74, 0x72, 0x75, 0x65])),
        ("top-empty-array", DecodedJournalValue::Array(vec![])),
        ("top-nonempty-array", DecodedJournalValue::Array(vec![fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Boolean(true))])])),
        ("missing-key", fjsonCreateObject(vec![])),
        ("wrong-case-key", fjsonCreateObject(vec![("BInteractive", DecodedJournalValue::Boolean(true))])),
        ("unrelated-key", fjsonCreateObject(vec![("sName", fjsonCreateString(&[0x78]))])),
        ("flag-null", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Null)])),
        ("flag-bool-false", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Boolean(false))])),
        ("flag-bool-true", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Boolean(true))])),
        ("flag-integer-zero", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("0").expect("literal integer")))])),
        ("flag-integer-one", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("1").expect("literal integer")))])),
        ("flag-integer-negative", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("-1").expect("literal integer")))])),
        ("flag-integer-large", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("100000000000000000000000000000000000000000000000000000000000000000000000000000000").expect("literal integer")))])),
        ("flag-float-zero", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x0000000000000000)))])),
        ("flag-float-negative-zero", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x8000000000000000)))])),
        ("flag-float-positive", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x3fd0000000000000)))])),
        ("flag-float-negative", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0xbfd0000000000000)))])),
        ("flag-empty-array", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Array(vec![]))])),
        ("flag-false-element-array", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Array(vec![DecodedJournalValue::Boolean(false)]))])),
        ("flag-null-element-array", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Array(vec![DecodedJournalValue::Null]))])),
        ("flag-empty-object", fjsonCreateObject(vec![("bInteractive", fjsonCreateObject(vec![]))])),
        ("flag-nonempty-object", fjsonCreateObject(vec![("bInteractive", fjsonCreateObject(vec![("x", DecodedJournalValue::Null)]))])),
        ("string-27", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[]))])),
        ("string-28", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x66, 0x61, 0x6c, 0x73, 0x65]))])),
        ("string-29", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x30]))])),
        ("string-30", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x6e, 0x6f]))])),
        ("string-31", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x6f, 0x66, 0x66]))])),
        ("string-32", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x6e, 0x6f, 0x6e, 0x65]))])),
        ("string-33", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x6e, 0x75, 0x6c, 0x6c]))])),
        ("string-34", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x46, 0x41, 0x4c, 0x53, 0x45]))])),
        ("string-35", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x46, 0x61, 0x4c, 0x73, 0x45]))])),
        ("string-36", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x4e, 0x55, 0x4c, 0x4c]))])),
        ("string-37", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x20, 0x4e, 0x6f, 0x4e, 0x65, 0x20]))])),
        ("string-38", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x74, 0x72, 0x75, 0x65]))])),
        ("string-39", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x79, 0x65, 0x73]))])),
        ("string-40", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x6f, 0x6e]))])),
        ("string-41", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x31]))])),
        ("string-42", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x30, 0x30]))])),
        ("string-43", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2d, 0x30]))])),
        ("string-44", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x30, 0x2e, 0x30]))])),
        ("string-45", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x46, 0x61, 0x6c, 0x73, 0x65, 0x21]))])),
        ("string-46", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x66, 0x61, 0x6c, 0x73, 0x65, 0x20, 0x66, 0x61, 0x6c, 0x73, 0x65]))])),
        ("string-47", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x66, 0x20, 0x61, 0x6c, 0x73, 0x65]))])),
        ("string-48", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x46, 0x61, 0x6c, 0x73, 0x65, 0x0]))])),
        ("string-49", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x200b, 0x66, 0x61, 0x6c, 0x73, 0x65]))])),
        ("string-50", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xfeff, 0x66, 0x61, 0x6c, 0x73, 0x65]))])),
        ("string-51", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x180e, 0x66, 0x61, 0x6c, 0x73, 0x65]))])),
        ("string-52", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xff26, 0x61, 0x6c, 0x73, 0x65]))])),
        ("string-53", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x212a]))])),
        ("string-54", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x130]))])),
        ("string-55", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xd800]))])),
        ("string-56", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xdfff]))])),
        ("trim-U0009", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x9, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x9]))])),
        ("trim-U000A", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xa, 0x46, 0x61, 0x4c, 0x73, 0x45, 0xa]))])),
        ("trim-U000B", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xb, 0x46, 0x61, 0x4c, 0x73, 0x45, 0xb]))])),
        ("trim-U000C", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xc, 0x46, 0x61, 0x4c, 0x73, 0x45, 0xc]))])),
        ("trim-U000D", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xd, 0x46, 0x61, 0x4c, 0x73, 0x45, 0xd]))])),
        ("trim-U001C", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x1c, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x1c]))])),
        ("trim-U001D", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x1d, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x1d]))])),
        ("trim-U001E", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x1e, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x1e]))])),
        ("trim-U001F", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x1f, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x1f]))])),
        ("trim-U0020", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x20, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x20]))])),
        ("trim-U0085", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x85, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x85]))])),
        ("trim-U00A0", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0xa0, 0x46, 0x61, 0x4c, 0x73, 0x45, 0xa0]))])),
        ("trim-U1680", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x1680, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x1680]))])),
        ("trim-U2000", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2000, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2000]))])),
        ("trim-U2001", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2001, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2001]))])),
        ("trim-U2002", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2002, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2002]))])),
        ("trim-U2003", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2003, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2003]))])),
        ("trim-U2004", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2004, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2004]))])),
        ("trim-U2005", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2005, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2005]))])),
        ("trim-U2006", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2006, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2006]))])),
        ("trim-U2007", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2007, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2007]))])),
        ("trim-U2008", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2008, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2008]))])),
        ("trim-U2009", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2009, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2009]))])),
        ("trim-U200A", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x200a, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x200a]))])),
        ("trim-U2028", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2028, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2028]))])),
        ("trim-U2029", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x2029, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x2029]))])),
        ("trim-U202F", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x202f, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x202f]))])),
        ("trim-U205F", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x205f, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x205f]))])),
        ("trim-U3000", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x3000, 0x46, 0x61, 0x4c, 0x73, 0x45, 0x3000]))])),
        ("all-whitespace", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x9, 0xa, 0xb, 0xc, 0xd, 0x1c, 0x1d, 0x1e, 0x1f, 0x20, 0x85, 0xa0, 0x1680, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000]))])),
        ("embedded-control", fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x66, 0x61, 0x6c, 0x1c, 0x73, 0x65]))])),
        ("nested-container-not-recursive", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Array(vec![DecodedJournalValue::Array(vec![]), fjsonCreateObject(vec![]), DecodedJournalValue::Boolean(false), DecodedJournalValue::Null, DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("0").expect("literal integer"))]))])),
        ("positive-zero", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x0000000000000000)))])),
        ("negative-zero", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x8000000000000000)))])),
        ("positive-subnormal", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x0000000000000001)))])),
        ("negative-subnormal", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x8000000000000001)))])),
        ("positive-infinity", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x7ff0000000000000)))])),
        ("negative-infinity", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0xfff0000000000000)))])),
        ("quiet-NaN", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0x7ff8000000000000)))])),
        ("negative-quiet-NaN", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Float(f64::from_bits(0xfff8000000000000)))])),
        ("canonical-integer-0", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("0").expect("canonical literal")))])),
        ("canonical-integer-1", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("1").expect("canonical literal")))])),
        ("canonical-integer-2", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("-1").expect("canonical literal")))])),
        ("canonical-integer-3", fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("99999999999999999999999999999999999999999999999999").expect("canonical literal")))])),
    ];
    assert_eq!(listCases.len(), listExpected.len());
    for ((sCase, jsonStep), jsonExpected) in listCases.iter().zip(listExpected) {
        assert_eq!(Some(*sCase), jsonExpected["sCase"].as_str());
        assert_eq!(Some(fbClassifyDecodedStep(jsonStep)), jsonExpected["bExpectedInteractive"].as_bool(), "{sCase}");
    }
}

#[test]
fn fnFeedTheRawKindsIntoTheExistingLabelKernel() {
    let listSteps = vec![
        fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x20, 0x46, 0x41, 0x4c, 0x53, 0x45, 0x20]))]),
        fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Array(vec![DecodedJournalValue::Boolean(false)]))]),
        DecodedJournalValue::Null,
        fjsonCreateObject(vec![("bInteractive", DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("-1").expect("literal integer")))]),
        fjsonCreateObject(vec![("bInteractive", fjsonCreateString(&[0x1c, 0x6e, 0x75, 0x6c, 0x6c, 0x1f]))]),
    ];
    let listKinds: Vec<bool> = listSteps.iter().map(fbClassifyDecodedStep).collect();
    assert_eq!(listKinds, vec![false, true, false, true, false]);
    assert_eq!(flistCreateStepLabels(&listKinds), vec!["A01", "I01", "A02", "I02", "A03"]);
    assert_eq!(foptionaliFindStepIndex(&listKinds, true, 2), Some(3));
    assert_eq!(foptionaliFindStepIndex(&listKinds, false, 3), Some(4));
}
