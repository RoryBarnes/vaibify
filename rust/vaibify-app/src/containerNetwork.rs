//! Which network a container really has, whatever its project asks for: a container that only
//! says it is sealed must not be shown as sealed.
#![forbid(unsafe_code)]

use bollard::models::ContainerInspectResponse;

const S_SEALED_FLAG: &str = "vaibify's sealed flag is set but";

fn foptionalsExplainBrokenSeal(listNetworks: &[(&str, &str)]) -> Option<String> {
    match listNetworks {
        [] => Some(format!("{S_SEALED_FLAG} it is attached to no network")),
        [(sName @ ("bridge" | "default" | "host" | "none"), _)] => Some(format!("{S_SEALED_FLAG} it is attached to the built-in network `{sName}`")),
        [(_, "")] => None,
        [(sName, sGateway)] => Some(format!("{S_SEALED_FLAG} its attachment to `{sName}` has a gateway ({sGateway})")),
        _ => Some(format!("{S_SEALED_FLAG} it is attached to {} networks ({})", listNetworks.len(), listNetworks.iter().map(|(sName, _)| *sName).collect::<Vec<&str>>().join(", "))),
    }
}

/// Tell the state of a container's network, and what shows it: `unknown`, `isolated`, `sealed`,
/// `open`, or `disagreement` if the container says one thing and is attached to another.
pub(crate) fn ftAssessNetwork(optionalrecordInspection: Option<&ContainerInspectResponse>) -> (&'static str, String) {
    let Some(recordInspection) = optionalrecordInspection.filter(|recordFound| **recordFound != ContainerInspectResponse::default()) else { return ("unknown", "the daemon did not describe this container".into()); };
    let fbHasFlag = |sFlag: &str| recordInspection.config.as_ref().and_then(|recordConfig| recordConfig.env.as_ref()).is_some_and(|saFlags| saFlags.iter().any(|sOne| sOne == sFlag));
    let sMode = recordInspection.host_config.as_ref().and_then(|recordHost| recordHost.network_mode.as_deref()).unwrap_or_default();
    match (sMode == "none", fbHasFlag("VAIBIFY_NETWORK_ISOLATED=true")) {
        (true, true) => return ("isolated", "vaibify created it with `--network none`".into()),
        (true, false) => return ("isolated", "its NetworkMode is `none`, though vaibify's own isolation flag is absent from its environment".into()),
        (false, true) => return ("disagreement", format!("vaibify's isolation flag is set in its environment but its NetworkMode is `{sMode}`")),
        (false, false) => {}
    }
    let mut listNetworks: Vec<(&str, &str)> = recordInspection.network_settings.as_ref().and_then(|recordSettings| recordSettings.networks.as_ref()).into_iter().flatten()
        .map(|(sName, recordNetwork)| (sName.as_str(), recordNetwork.gateway.as_deref().unwrap_or_default())).collect();
    listNetworks.sort_unstable();
    if fbHasFlag("VAIBIFY_NETWORK_MODE=allowlist") || fbHasFlag("VAIBIFY_NETWORK_MODE=web") {
        return match foptionalsExplainBrokenSeal(&listNetworks) {
            Some(sReason) => ("disagreement", sReason),
            None => ("sealed", format!("vaibify's sealed flag is set and its one attachment, `{}`, has no gateway", listNetworks[0].0)),
        };
    }
    if listNetworks.is_empty() { return ("disagreement", "it is attached to no network at all, and it was not created isolated".into()); }
    let saParts: Vec<String> = listNetworks.iter().map(|(sName, sGateway)| if sGateway.is_empty() { format!("`{sName}` (no gateway)") } else { format!("`{sName}` (gateway {sGateway})") }).collect();
    ("open", format!("attached to {} with no sealed flag", saParts.join(", ")))
}

/// Report whether the project's file and the container name the same state. A container that could
/// not be read never disagrees.
pub(crate) fn fbNetworkAgrees(sFileMode: &str, sState: &str) -> bool {
    matches!((sFileMode, sState), (_, "unknown") | ("isolated", "isolated") | ("open", "open") | ("web" | "allowlist", "sealed"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};

    fn fsAssess(sMode: &str, saFlags: &[&str], jsonNetworks: Value) -> String {
        let recordInspection: ContainerInspectResponse = serde_json::from_value(json!({"HostConfig":{"NetworkMode":sMode}, "Config":{"Env":saFlags}, "NetworkSettings":{"Networks":jsonNetworks}})).unwrap();
        let (sState, sEvidence) = ftAssessNetwork(Some(&recordInspection));
        format!("{sState}: {sEvidence}")
    }

    #[test]
    fn fnCallANetworkSealedOnlyIfItIs() {
        const S_FLAG: &str = "VAIBIFY_NETWORK_MODE=web";
        assert_eq!(fsAssess("n", &[S_FLAG], json!({"n":{"Gateway":""}})), "sealed: vaibify's sealed flag is set and its one attachment, `n`, has no gateway");
        assert_eq!(fsAssess("n", &["VAIBIFY_NETWORK_MODE=allowlist"], json!({"n":{}})), "sealed: vaibify's sealed flag is set and its one attachment, `n`, has no gateway");
        for (jsonNetworks, sReason) in [
            (json!({}), "it is attached to no network"), (json!({"n":{"Gateway":"10.0.0.1"}}), "its attachment to `n` has a gateway (10.0.0.1)"),
            (json!({"bridge":{}}), "it is attached to the built-in network `bridge`"), (json!({"n":{}, "m":{}}), "it is attached to 2 networks (m, n)"),
        ] { assert_eq!(fsAssess("n", &[S_FLAG], jsonNetworks), format!("disagreement: vaibify's sealed flag is set but {sReason}")); }
    }

    #[test]
    fn fnTellIsolatedFromOpen() {
        const S_FLAG: &str = "VAIBIFY_NETWORK_ISOLATED=true";
        assert_eq!(fsAssess("none", &[S_FLAG], json!({"none":{}})), "isolated: vaibify created it with `--network none`");
        assert!(fsAssess("none", &["x"], json!({})).starts_with("isolated: its NetworkMode is `none`, though"));
        assert_eq!(fsAssess("bridge", &[S_FLAG], json!({"bridge":{}})), "disagreement: vaibify's isolation flag is set in its environment but its NetworkMode is `bridge`");
        assert_eq!(fsAssess("bridge", &[], json!({"n":{}, "bridge":{"Gateway":"g"}})), "open: attached to `bridge` (gateway g), `n` (no gateway) with no sealed flag");
        assert!(fsAssess("bridge", &[], json!({})).starts_with("disagreement: it is attached to no network at all"));
        for optionalrecordEmpty in [None, Some(ContainerInspectResponse::default())] { assert_eq!(ftAssessNetwork(optionalrecordEmpty.as_ref()).0, "unknown"); }
    }

    #[test]
    fn fnCompareTheFileWithTheContainer() {
        for (sFileMode, sState, bExpected) in [("web", "sealed", true), ("allowlist", "sealed", true), ("web", "open", false), ("open", "open", true), ("isolated", "isolated", true), ("", "open", false), ("", "unknown", true), ("open", "disagreement", false)] {
            assert_eq!(fbNetworkAgrees(sFileMode, sState), bExpected, "{sFileMode} {sState}");
        }
    }
}
