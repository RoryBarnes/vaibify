//! The architecture of Docker's machine beside the platform that a published project requires.
//! Whether they match decides if the user is offered emulation. A machine that cannot be asked
//! is unknown, never a match.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

/// Describe Docker's machine for a project that requires this platform, such as `linux/arm64`.
/// `sArchitecture` is empty when the machine did not say.
pub(crate) fn fjsonDescribeDaemon(bReachable: bool, sArchitecture: &str, sRequiredPlatform: &str) -> Value {
    let sKnown = if bReachable { sArchitecture } else { "" };
    json!({
        "bReachable": bReachable,
        "sArchitecture": sKnown,
        "sRequiredPlatform": sRequiredPlatform,
        "bArchitectureMatches": !sKnown.is_empty() && sKnown == fsReadArchitecture(sRequiredPlatform),
    })
}

/// Read the architecture in a platform: what follows the first slash, or all of it.
fn fsReadArchitecture(sPlatform: &str) -> String {
    let sLower = sPlatform.trim().to_lowercase();
    sLower.split_once('/').map_or(sLower.as_str(), |tParts| tParts.1).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnMatchOnlyAKnownArchitecture() {
        for (bReachable, sArchitecture, sPlatform, bExpected) in [
            (true, "arm64", "linux/arm64", true), (true, "arm64", " Linux/ARM64 ", true), (true, "arm64", "arm64", true),
            (true, "amd64", "linux/arm64", false), (true, "arm64", "linux/arm64/v8", false), (true, "", "", false), (false, "arm64", "linux/arm64", false),
        ] {
            let jsonDaemon = fjsonDescribeDaemon(bReachable, sArchitecture, sPlatform);
            assert_eq!(jsonDaemon["bArchitectureMatches"], bExpected, "{sArchitecture} {sPlatform}");
            assert_eq!(jsonDaemon["sRequiredPlatform"], sPlatform);
        }
        assert_eq!(fjsonDescribeDaemon(false, "arm64", "linux/arm64")["sArchitecture"], "");
    }
}
