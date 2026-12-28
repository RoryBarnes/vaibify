//! The sealed network of a project and the proxy through which its container reaches the outside:
//! the arguments for Docker, and what Docker's answers mean. Nothing here runs a command. The
//! network has no gateway, so a container on it reaches only the proxy. The proxy reaches the one
//! port of the hub, and only the allowed hosts or, in the mode `web`, every public host.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::net::Ipv4Addr;
use serde_json::{json, Value};

use crate::levelThreeBlockers::flistSplitLines;
use crate::networkAllowlist::ftComputeAllowlist;

const S_LABEL: &str = "vaibify-project-egress";
const S_HUB_HOST: &str = "host.docker.internal";
const S_PORT_FOLDER: &str = "/vaibifyEgressGateway";
const S_PORT_FILE: &str = "/vaibifyEgressGateway/hubPort";
const S_SCRIPT: &str = "/vaibifyEgress/vaibifyEgressProxy.py";
/// The exact image that was reviewed: `python:3.10-slim`.
const S_IMAGE: &str = "python:3.10-slim@sha256:a78e4529630cfe8c5199cafd6e0c28ee1579a13f86274396d8b6b2d80367aa3a";
const I_MOST_REFUSALS: usize = 20;

/// Say whether a text is the identity of a project: 32 hexadecimal digits.
pub(crate) fn fbIsIdentity(sIdentity: &str) -> bool {
    sIdentity.len() == 32 && sIdentity.bytes().all(|iOne| iOne.is_ascii_digit() || (b'a'..=b'f').contains(&iOne))
}

/// Name the network and the proxy of a project, in this order.
pub(crate) fn ftNameParts(sIdentity: &str) -> Result<(String, String), String> {
    if !fbIsIdentity(sIdentity) { return Err(format!("not a project identity: {sIdentity:?}")); }
    Ok((format!("vaibifyProjectEgress-{sIdentity}"), format!("vaibifyProjectProxy-{sIdentity}")))
}

pub(crate) fn flistComposeNetworkArguments(sIdentity: &str) -> Result<Vec<String>, String> {
    let (sNetwork, _) = ftNameParts(sIdentity)?;
    let sLabel = format!("{S_LABEL}={sIdentity}");
    Ok(["network", "create", "--internal", "--ipv6=false", "--opt", "com.docker.network.bridge.gateway_mode_ipv4=isolated", "--label", &sLabel, &sNetwork].map(str::to_owned).to_vec())
}

/// Say whether the network is without a gateway, from its addresses and its gateway mode. An older
/// Docker ignores that mode, and then the container could reach every service on the host that
/// listens on all addresses.
/// An answer that cannot be read never counts as sealed.
pub(crate) fn fbIsSealed(jsonAddresses: &Value, sGatewayMode: &str) -> bool {
    let optionallistAddresses = if jsonAddresses.is_null() { Some(&[][..]) } else { jsonAddresses.as_array().map(Vec::as_slice) };
    let bGateway = optionallistAddresses.is_none_or(|listAddresses| listAddresses.iter().any(|jsonOne| !jsonOne["Gateway"].is_null() && jsonOne["Gateway"] != ""));
    !bGateway && sGatewayMode.trim() == "isolated"
}

/// Find the first subnet of the network that holds IPv4 addresses.
pub(crate) fn foptionalsFindSubnet(jsonAddresses: &Value) -> Option<&str> {
    jsonAddresses.as_array()?.iter().filter_map(|jsonOne| jsonOne["Subnet"].as_str()).find(|sSubnet| !sSubnet.is_empty() && !sSubnet.contains(':'))
}

/// Write a subnet with its first address, as `10.1.0.0/16` for `10.1.2.3/16`.
fn foptionalsNormalizeSubnet(sSubnet: &str) -> Option<String> {
    let (sAddress, sLength) = sSubnet.split_once('/')?;
    let iLength = sLength.parse::<u32>().ok().filter(|iLength| *iLength <= 32 && sLength.bytes().all(|iOne| iOne.is_ascii_digit()))?;
    let iMask = u32::MAX.checked_shl(32 - iLength).unwrap_or(0);
    Some(format!("{}/{iLength}", Ipv4Addr::from(u32::from(sAddress.parse::<Ipv4Addr>().ok()?) & iMask)))
}

/// Read a port of the settings, a number or its digits.
fn foptionaliReadPort(jsonPort: &Value) -> Option<u16> {
    let iPort = match jsonPort { Value::String(sPort) if sPort.bytes().all(|iOne| iOne.is_ascii_digit()) => sPort.parse().ok()?, _ => u16::try_from(jsonPort.as_u64()?).ok()? };
    (iPort > 0).then_some(iPort)
}

/// Give the ports that the project publishes: that of the host, then that of the container.
fn flistReadPorts(jsonSettings: &Value) -> Result<Vec<(u16, u16)>, String> {
    jsonSettings["ports"].as_array().into_iter().flatten().map(|jsonPort| {
        let optionaliContainer = foptionaliReadPort(&jsonPort["container"]);
        let optionaliHost = if jsonPort.get("host").is_some() { foptionaliReadPort(&jsonPort["host"]) } else { optionaliContainer };
        optionaliHost.zip(optionaliContainer).ok_or_else(|| format!("{jsonPort} does not name a port"))
    }).collect()
}

/// Compose the arguments that start the proxy. The settings must have passed `fnCheckSettings`.
/// The proxy has no rights, writes nothing and gets no name of a hub's port: it reads the port
/// from a file in `sPortFolder`, which the hub that connects to the container writes.
pub(crate) fn flistComposeProxyArguments(jsonSettings: &Value, sIdentity: &str, sScriptPath: &str, sPortFolder: &str, sSubnet: &str) -> Result<Vec<String>, String> {
    let (sNetwork, sProxy) = ftNameParts(sIdentity)?;
    let (saHosts, iaPorts) = ftComputeAllowlist(jsonSettings)?;
    let listPorts = flistReadPorts(jsonSettings)?;
    let sSubnet = foptionalsNormalizeSubnet(sSubnet).ok_or_else(|| format!("{sSubnet:?} is not a network"))?;
    if let Some(sPath) = [sScriptPath, sPortFolder].into_iter().find(|sPath| !sPath.starts_with('/') || sPath.contains([',', '"', '\n'])) {
        return Err(format!("Docker cannot share {sPath:?} with the network proxy, because of its name"));
    }
    let mut saArguments = [
        "run", "-d", "--name", &sProxy, "--label", &format!("{S_LABEL}={sIdentity}"), "--network", &sNetwork, "--user", "65534:65534",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--read-only", "--memory", "256m", "--cpus", "0.5", "--pids-limit", "64",
        "--add-host", &format!("{S_HUB_HOST}:host-gateway"), "--mount", &format!("type=bind,source={sScriptPath},target={S_SCRIPT},readonly"),
        "--mount", &format!("type=bind,source={sPortFolder},target={S_PORT_FOLDER},readonly"),
    ].map(str::to_owned).to_vec();
    for (iHost, _) in &listPorts { saArguments.extend(["-p".to_owned(), format!("127.0.0.1:{iHost}:{iHost}")]); }
    let fsJoin = |saParts: Vec<String>| saParts.join(",");
    saArguments.extend([
        S_IMAGE, "python", S_SCRIPT, "--listen-port", "8888", "--allowlist", &saHosts.join(","), "--allowed-ports", &fsJoin(iaPorts.iter().map(u16::to_string).collect()),
        "--bind-cidr", &sSubnet, "--hub-host", S_HUB_HOST, "--hub-port-file", S_PORT_FILE,
    ].map(str::to_owned));
    if !listPorts.is_empty() {
        let sProject = jsonSettings["projectName"].as_str().filter(|sName| fbIsForwardTarget(sName)).ok_or("the project's name cannot stand for a computer, so its ports cannot be published")?;
        saArguments.extend(["--forward".to_owned(), fsJoin(listPorts.iter().map(|(iHost, iContainer)| format!("{iHost}={sProject}:{iContainer}")).collect())]);
    }
    if jsonSettings["networkMode"] == "web" { saArguments.push("--any-public-host".to_owned()); }
    Ok(saArguments)
}

fn fbIsForwardTarget(sName: &str) -> bool {
    let fbIsEnd = |optionaliOne: Option<&u8>| optionaliOne.is_some_and(u8::is_ascii_alphanumeric);
    sName.len() <= 253 && fbIsEnd(sName.as_bytes().first()) && fbIsEnd(sName.as_bytes().last()) && sName.bytes().all(|iOne| iOne.is_ascii_alphanumeric() || b".-".contains(&iOne))
}

/// Read the port of the hub from the proxy's file. 0 means that the proxy serves no hub.
pub(crate) fn fiReadHubPort(sText: &str) -> u16 {
    let sText = sText.trim();
    if !sText.bytes().all(|iOne| iOne.is_ascii_digit()) { return 0; }
    sText.parse().ok().filter(|iPort| *iPort >= 1024).unwrap_or(0)
}

/// Read which hub a running proxy serves, from its command and its file. A proxy of an older
/// vaibify has a fixed port in its command, and nothing can change it but a new start.
pub(crate) fn ftReadPin(jsonCommand: &Value, sPortFile: &str) -> (&'static str, u16) {
    let saCommand: Vec<&str> = jsonCommand.as_array().into_iter().flatten().filter_map(Value::as_str).collect();
    if saCommand.contains(&"--hub-port-file") { return ("pinned", fiReadHubPort(sPortFile)); }
    let sGateway = saCommand.iter().skip_while(|sOne| **sOne != "--hub-gateway").nth(1).copied().unwrap_or_default();
    ("fixed", fiReadHubPort(sGateway.rsplit(':').next().unwrap_or_default()))
}

/// Read the host, the port and the reason from a line of the proxy that reports a refusal. The
/// container chooses host and port, so a port may be too large for a port; it is still reported.
fn foptionaltReadRefusal(sLine: &str) -> Option<(&str, u64, &str)> {
    let mut iterParts = sLine.strip_prefix("vaibify-egress: CONNECT ")?.trim().splitn(3, ' ');
    let (sHost, sPort) = iterParts.next()?.rsplit_once(':')?;
    if iterParts.next()? != "refused" || sPort.is_empty() || !sPort.bytes().all(|iOne| iOne.is_ascii_digit()) { return None; }
    Some((sHost, sPort.parse().unwrap_or(u64::MAX), iterParts.next().unwrap_or_default()))
}

/// List what the proxy refused lately, the most frequent first. The hub's own host cannot be
/// allowed by a setting. A refusal of the port that the proxy serves now is over, so it is left out.
pub(crate) fn flistDescribeRefusals(sLog: &str, iHubPort: u16) -> Vec<Value> {
    let mut listCounts: Vec<(&str, u64, &str, u64)> = Vec::new();
    for (sHost, iPort, sReason) in flistSplitLines(sLog).into_iter().filter_map(foptionaltReadRefusal) {
        match listCounts.iter_mut().find(|(sKnown, iKnown, ..)| *sKnown == sHost && *iKnown == iPort) {
            Some((.., iCount)) => *iCount += 1,
            None => listCounts.push((sHost, iPort, sReason, 1)),
        }
    }
    listCounts.sort_by_key(|(.., iCount)| std::cmp::Reverse(*iCount));
    listCounts.into_iter().take(I_MOST_REFUSALS).filter(|(sHost, iPort, ..)| *sHost != S_HUB_HOST || *iPort != u64::from(iHubPort)).map(|(sHost, iPort, sReason, iCount)| {
        json!({"sHost": sHost, "iPort": iPort, "iCount": iCount, "sReason": sReason, "bAllowable": sHost != S_HUB_HOST})
    }).collect()
}

/// Read the identities that Docker printed as labels, each once and in order.
pub(crate) fn flistReadIdentities(sLabels: &str) -> Vec<String> {
    let setFound: BTreeSet<&str> = flistSplitLines(sLabels).into_iter().map(str::trim).filter(|sLine| fbIsIdentity(sLine)).collect();
    setFound.into_iter().map(str::to_owned).collect()
}

/// Say whether a container other than the proxy is on the network, from the names that Docker
/// printed. Ask only after Docker has answered: silence never means that nothing uses it.
pub(crate) fn fbIsInUse(sNames: &str, sIdentity: &str) -> Result<bool, String> {
    let (_, sProxy) = ftNameParts(sIdentity)?;
    Ok(flistSplitLines(sNames).into_iter().map(str::trim).any(|sName| !sName.is_empty() && sName != sProxy))
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_IDENTITY: &str = "0123456789abcdef0123456789abcdef";

    fn fsCompose(jsonSettings: Value, sPath: &str, sSubnet: &str) -> String {
        flistComposeProxyArguments(&jsonSettings, S_IDENTITY, sPath, "/h/port", sSubnet).map_or_else(|sReason| sReason, |saArguments| saArguments.join(" "))
    }

    #[test]
    fn fnStartAProxyWithoutRights() {
        let sArguments = fsCompose(json!({"projectName": "demo", "networkMode": "allowlist", "ports": [{"container": 8050}, {"host": "9000", "container": 80}]}), "/h/proxy.py", "172.18.4.1/16");
        assert_eq!(sArguments, "run -d --name vaibifyProjectProxy-0123456789abcdef0123456789abcdef --label vaibify-project-egress=0123456789abcdef0123456789abcdef \
            --network vaibifyProjectEgress-0123456789abcdef0123456789abcdef --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges:true --read-only \
            --memory 256m --cpus 0.5 --pids-limit 64 --add-host host.docker.internal:host-gateway \
            --mount type=bind,source=/h/proxy.py,target=/vaibifyEgress/vaibifyEgressProxy.py,readonly --mount type=bind,source=/h/port,target=/vaibifyEgressGateway,readonly \
            -p 127.0.0.1:8050:8050 -p 127.0.0.1:9000:9000 python:3.10-slim@sha256:a78e4529630cfe8c5199cafd6e0c28ee1579a13f86274396d8b6b2d80367aa3a \
            python /vaibifyEgress/vaibifyEgressProxy.py --listen-port 8888 \
            --allowlist api.github.com,arxiv.org,codeload.github.com,export.arxiv.org,files.pythonhosted.org,github.com,objects.githubusercontent.com,pypi.org,raw.githubusercontent.com \
            --allowed-ports 443 --bind-cidr 172.18.0.0/16 --hub-host host.docker.internal --hub-port-file /vaibifyEgressGateway/hubPort --forward 8050=demo:8050,9000=demo:80");
        assert!(!sArguments.contains("--any-public-host") && fsCompose(json!({"networkMode": "web"}), "/h/a", "10.0.0.0/8").ends_with(" --any-public-host"));
    }

    #[test]
    fn fnRefuseAProxyThatCannotWork() {
        for (jsonSettings, sPath, sSubnet, sReason) in [
            (json!({}), "/h/a,b", "10.0.0.0/8", "Docker cannot share"), (json!({}), "/h\"", "10.0.0.0/8", "Docker cannot share"), (json!({}), "/h\n", "10.0.0.0/8", "Docker cannot share"), (json!({}), "h", "10.0.0.0/8", "Docker cannot share"), (json!({}), "/h", "10.0.0.0", "is not a network"),
            (json!({}), "/h", "10.0.0.0/33", "is not a network"), (json!({}), "/h", "10.0.0.0/+8", "is not a network"), (json!({"ports": [{"container": 0}]}), "/h", "10.0.0.0/8", "does not name a port"), (json!({"ports": [{"container": "+80"}]}), "/h", "10.0.0.0/8", "does not name a port"),
            (json!({"ports": [{"host": null, "container": 80}]}), "/h", "10.0.0.0/8", "does not name a port"), (json!({"ports": [{"container": 80}], "projectName": "a b"}), "/h", "10.0.0.0/8", "cannot stand for a computer"),
            (json!({"allowedHosts": ["10.0.0.1"]}), "/h", "10.0.0.0/8", "is not a host name"),
        ] {
            assert!(fsCompose(jsonSettings.clone(), sPath, sSubnet).contains(sReason), "{jsonSettings} {sPath} {sSubnet}");
        }
        for sBad in ["", "0123456789ABCDEF0123456789abcdef", "0123456789abcdef0123456789abcdef\n", "../0123456789abcdef0123456789abc"] {
            assert!(ftNameParts(sBad).is_err() && flistComposeNetworkArguments(sBad).is_err() && fbIsInUse("", sBad).is_err(), "{sBad:?}");
        }
        assert_eq!(foptionalsNormalizeSubnet("10.1.2.3/0").as_deref(), Some("0.0.0.0/0"));
    }

    #[test]
    fn fnTrustOnlyANetworkWithoutAGateway() {
        assert!(flistComposeNetworkArguments(S_IDENTITY).unwrap().join(" ").starts_with("network create --internal --ipv6=false --opt com.docker.network.bridge.gateway_mode_ipv4=isolated --label "));
        let jsonSealed = json!([{"Subnet": "fd00::/64"}, {"Subnet": "172.18.0.0/16"}]);
        assert!(!fbIsSealed(&json!({"Gateway": "172.18.0.1"}), "isolated") && fbIsSealed(&Value::Null, "isolated"));
        assert!(fbIsSealed(&jsonSealed, "isolated\n") && !fbIsSealed(&jsonSealed, "<no value>") && !fbIsSealed(&json!([{}, {"Gateway": "172.18.0.1"}]), "isolated"));
        assert_eq!((foptionalsFindSubnet(&jsonSealed), foptionalsFindSubnet(&json!(null))), (Some("172.18.0.0/16"), None));
        assert_eq!(flistReadIdentities(&format!("b\n {S_IDENTITY}\n\n{S_IDENTITY}\n")), [S_IDENTITY]);
        let sProxy = format!("vaibifyProjectProxy-{S_IDENTITY}");
        assert_eq!((fbIsInUse(&format!("{sProxy}\n\n"), S_IDENTITY), fbIsInUse(&format!("{sProxy}\ndemo\n"), S_IDENTITY)), (Ok(false), Ok(true)));
    }

    #[test]
    fn fnReadWhichHubTheProxyServes() {
        for (sText, iPort) in [("8765\n", 8765), ("", 0), ("80", 0), ("65536", 0), ("+8765", 0), ("87 65", 0), ("08765", 8765)] { assert_eq!(fiReadHubPort(sText), iPort, "{sText:?}"); }
        assert_eq!(ftReadPin(&json!(["--hub-port-file", "/x"]), "8765"), ("pinned", 8765));
        assert_eq!(ftReadPin(&json!(["--hub-gateway", "host:9000"]), "8765"), ("fixed", 9000));
        assert_eq!((ftReadPin(&json!(["--hub-gateway"]), "8765"), ftReadPin(&Value::Null, "8765")), (("fixed", 0), ("fixed", 0)));
    }

    #[test]
    fn fnListWhatTheProxyRefused() {
        let sLog = "vaibify-egress: CONNECT a.org:443 refused host not on allowlist\nvaibify-egress: CONNECT b.org:80 refused port not on allowlist\nvaibify-egress: CONNECT b.org:80 refused later\n\
            vaibify-egress: CONNECT c.org:443 allowed\nvaibify-egress: CONNECT host.docker.internal:9000 refused x\nvaibify-egress: CONNECT host.docker.internal:22 refused x\nvaibify-egress: listening on 1:2\nvaibify-egress: CONNECT d:x refused y\n";
        let listRefusals = flistDescribeRefusals(sLog, 9000);
        assert_eq!(listRefusals.iter().map(|jsonOne| (jsonOne["sHost"].as_str().unwrap(), jsonOne["iCount"].as_u64().unwrap(), jsonOne["bAllowable"] == true)).collect::<Vec<_>>(),
            [("b.org", 2, true), ("a.org", 1, true), ("host.docker.internal", 1, false)]);
        assert_eq!(listRefusals[0], json!({"sHost": "b.org", "iPort": 80, "iCount": 2, "sReason": "port not on allowlist", "bAllowable": true}));
        let sMany: String = (0..30).map(|iOne| format!("vaibify-egress: CONNECT h{iOne}:99999999999999999999 refused\n")).collect();
        assert_eq!((flistDescribeRefusals(&sMany, 0).len(), &flistDescribeRefusals(&sMany, 0)[0]["iPort"]), (20, &json!(u64::MAX)));
    }
}
