//! Explicit pure candidate presentation; the public Python commands stay held.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use vaibify_domain::stepLabels::flistCreateStepLabels;

pub fn fsDescribeStepLabels(saArguments: &[OsString]) -> Result<String, String> {
    if saArguments.first().and_then(|sArgument| sArgument.to_str()) != Some("step-labels") {
        return Err(String::from("usage: vaibify-native-candidate step-labels [A|I ...]"));
    }
    let mut listInteractive: Vec<bool> = Vec::with_capacity(saArguments.len() - 1);
    for sArgument in &saArguments[1..] {
        match sArgument.to_str() {
            Some("A") => listInteractive.push(false),
            Some("I") => listInteractive.push(true),
            _ => return Err(String::from("step kind must be A or I")),
        }
    }
    Ok(flistCreateStepLabels(&listInteractive).join(" "))
}

#[cfg(test)]
mod tests {
    use super::fsDescribeStepLabels;
    use std::ffi::OsString;

    #[test]
    fn fnDescribeMixedStepsFromExplicitArguments() {
        let saArguments = [OsString::from("step-labels"), OsString::from("A"),
            OsString::from("I"), OsString::from("A")];
        assert_eq!(fsDescribeStepLabels(&saArguments), Ok(String::from("A01 I01 A02")));
    }

    #[test]
    fn fnRefuseAnUnknownRouteOrKind() {
        assert!(fsDescribeStepLabels(&[]).is_err());
        assert_eq!(fsDescribeStepLabels(&[OsString::from("step-labels"),
            OsString::from("wrong")]), Err(String::from("step kind must be A or I")));
    }
}


pub fn fsDescribeStepName(saArguments: &[OsString]) -> Result<String, String> {
    if saArguments.len() != 2 || saArguments[0].to_str() != Some("step-name") {
        return Err(String::from("usage: vaibify-native-candidate step-name <name>"));
    }
    let sArgument = saArguments[1].to_str().ok_or_else(
        || String::from("step name must be valid Unicode"),
    )?;
    let sName = vaibify_domain::operationJournal::PythonString::fsCreateFromUnicode(sArgument);
    let (sTrimmed, sSlug) = vaibify_domain::stepNames::ftValidateStepNameAndCreateSlug(&sName)?;
    Ok(format!("{sTrimmed}\n{sSlug}"))
}
