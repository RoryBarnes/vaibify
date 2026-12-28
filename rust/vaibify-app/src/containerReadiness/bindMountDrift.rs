//! Compare declared destinations with a completed mount inspection.
//! The caller has already resolved the declared mode and observed each actual mode.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;

pub(crate) const S_RECREATE_COMMAND: &str = "vaibify restart";

fn fsDescribeMode(bReadWrite: bool) -> &'static str {
    if bReadWrite { "read-write" } else { "read-only" }
}

/// An empty observed list here means a successful inspection with no mounts.
/// Supply only the type, destination and RW flag. No host path is needed.
/// A mode Docker did not report is None. It is unknown, never a mismatch.
pub(crate) fn fsaDescribeBindMountDrift(
    taDeclared: &[(&str, bool)], taObserved: &[(&str, &str, Option<bool>)],
) -> Vec<String> {
    let mut dictActual = BTreeMap::new();
    for &(sType, sDestination, optionalbReadWrite) in taObserved {
        if sType == "bind" { dictActual.insert(sDestination, optionalbReadWrite); }
    }
    let mut saLines = Vec::new();
    for &(sTarget, bWanted) in taDeclared {
        match dictActual.get(sTarget) {
            None => saLines.push(format!("This project declares a bind mount at {sTarget}, but this container \
                was created without it. Create the container again to add it. Run `{S_RECREATE_COMMAND}`.")),
            Some(&Some(bActual)) if bActual != bWanted => saLines.push(format!(
                "This project declares the bind mount at {sTarget} as {}, but this container mounts it {}. \
                 Create the container again to apply the declared mode. Run `{S_RECREATE_COMMAND}`.",
                fsDescribeMode(bWanted), fsDescribeMode(bActual))),
            Some(_) => {}
        }
    }
    saLines
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnNameBothSidesInDeclarationOrderAndIgnoreUnrelatedMounts() {
        let taDeclared = [("/z", false), ("/a", true), ("/space here", false), ("/same", true)];
        let taObserved = [
            ("bind", "/a", Some(false)), ("volume", "/space here", Some(false)), ("bind", "/extra", Some(true)),
            ("bind", "/same", Some(true)), ("bind", "/z", Some(true)), ("volume", "/z", Some(false)),
        ];
        assert_eq!(fsaDescribeBindMountDrift(&taDeclared, &taObserved), [
            "This project declares the bind mount at /z as read-only, but this container mounts it read-write. \
             Create the container again to apply the declared mode. Run `vaibify restart`.",
            "This project declares the bind mount at /a as read-write, but this container mounts it read-only. \
             Create the container again to apply the declared mode. Run `vaibify restart`.",
            "This project declares a bind mount at /space here, but this container was created without it. \
             Create the container again to add it. Run `vaibify restart`.",
        ]);
    }

    #[test]
    fn fnUseExactDestinationsAndTheLastObservedBindForEach() {
        let taDeclared = [("/Data", false)];
        let taObserved = [("bind", "/Data", Some(true)), ("bind", "/Data", Some(false)), ("bind", "/data", Some(true))];
        assert!(fsaDescribeBindMountDrift(&taDeclared, &taObserved).is_empty());
        assert!(fsaDescribeBindMountDrift(&[], &taObserved).is_empty());
        for taMissing in [&taObserved[2..], &[][..]] {
            let saLines = fsaDescribeBindMountDrift(&taDeclared, taMissing);
            assert_eq!(saLines.len(), 1);
            assert!(saLines[0].contains("at /Data, but this container was created without it"));
        }
    }

    #[test]
    fn fnClaimNothingAboutAModeDockerDidNotReport() {
        for bWanted in [false, true] {
            assert!(fsaDescribeBindMountDrift(&[("/data", bWanted)], &[("bind", "/data", None)]).is_empty());
        }
    }
}
