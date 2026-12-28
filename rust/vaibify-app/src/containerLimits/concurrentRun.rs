//! Describe the resources that concurrent projects will share in one container.
use super::{I_BYTES_PER_GIGABYTE, I_NANO_CPUS_PER_CPU, fdCalculateCpuLimit, fsFormatSignificantDigits};
use bollard::models::ContainerInspectResponse;
use serde_json::{Value, json};

fn foptionaldReadCpuLimit(recordInspection: &ContainerInspectResponse) -> Option<f64> {
    let recordHost = recordInspection.host_config.as_ref()?;
    if let Some(iNano) = recordHost.nano_cpus.filter(|&iValue| iValue > 0) {
        return Some(fdCalculateCpuLimit(iNano, I_NANO_CPUS_PER_CPU as i64));
    }
    let iQuota = recordHost.cpu_quota.filter(|&iValue| iValue > 0)?;
    let iPeriod = recordHost.cpu_period.filter(|&iValue| iValue > 0)?;
    Some(fdCalculateCpuLimit(iQuota, iPeriod))
}

fn fsDescribeSharing(saNames: &[&str], optionaldCpu: Option<f64>, optionaldMemory: Option<f64>) -> String {
    let sCount = match saNames.len() {
        1 => "1 other project is".to_owned(),
        iCount => format!("{iCount} other projects are"),
    };
    let sCpu = match optionaldCpu {
        Some(dCpu) => format!("{} CPU{}", fsFormatSignificantDigits(dCpu, 6), if dCpu == 1.0 { "" } else { "s" }),
        None => "all the CPUs Docker gives this container".to_owned(),
    };
    let sMemory = match optionaldMemory {
        Some(dMemory) => format!("{} GB of memory", fsFormatSignificantDigits(dMemory, 3)),
        None => "the memory Docker gives this container".to_owned(),
    };
    format!("{sCount} already running a pipeline in this container ({}). The runs will share \
        {sCpu} and {sMemory}, so each will run more slowly, and a script that sizes itself by the machine's \
        core count (for example 'all cores but one') will oversubscribe: inside a container the reported \
        core count is not the CPU limit.", saNames.join(", "))
}

/// Supply this container's live (workflow name, repository path) pairs in slot order.
/// Only a different project needs a fresh inspection. A notice never grants admission.
pub(crate) async fn foptionaljsonDescribeConcurrentRun<F>(
    taLiveProjects: &[(&str, &str)], sRunProject: &str, genericInspect: F,
) -> Option<Value>
where F: AsyncFnOnce() -> Option<ContainerInspectResponse> {
    let mut listProjects = Vec::new();
    let mut saNames = Vec::new();
    for &(sName, sPath) in taLiveProjects {
        if sPath == sRunProject { continue; }
        listProjects.push(json!({"sWorkflowName": sName, "sProjectRepoPath": sPath}));
        saNames.push(if sName.is_empty() { sPath } else { sName });
    }
    if listProjects.is_empty() { return None; }
    let optionalrecordReply = genericInspect().await;
    let optionaldCpu = optionalrecordReply.as_ref().and_then(foptionaldReadCpuLimit);
    let optionaldMemory = optionalrecordReply.and_then(|recordReply| recordReply.host_config?.memory)
        .filter(|&iBytes| iBytes > 0).map(|iBytes| iBytes as f64 / I_BYTES_PER_GIGABYTE as f64);
    Some(json!({
        "iRunningProjectCount": listProjects.len(),
        "listRunningProjects": listProjects,
        "dictContainerLimits": {"fCpuLimit": optionaldCpu, "fMemoryGigabytes": optionaldMemory},
        "sMessage": fsDescribeSharing(&saNames, optionaldCpu, optionaldMemory),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn fnAvoidInspectingWhenThereIsNoOtherProject() {
        for taLive in [&[][..], &[("first", "/one")][..]] {
            assert!(foptionaljsonDescribeConcurrentRun(taLive, "/one", async || {
                panic!("a single project does not need a resource inspection")
            }).await.is_none());
        }
    }

    #[tokio::test]
    async fn fnNameOnlyOtherProjectsInOrderAndUseTheActualQuotas() {
        let taLive = [("Same", "/z"), ("Same", "/mine"), ("", "/a")];
        let recordReply = serde_json::from_value(json!({"HostConfig": {
            "CpuQuota": 150000, "CpuPeriod": 100000, "Memory": 1342177280, "MemorySwap": 2684354560_i64
        }})).unwrap();
        let jsonNotice = foptionaljsonDescribeConcurrentRun(&taLive, "/mine", async || Some(recordReply)).await.unwrap();
        assert_eq!(jsonNotice, json!({
            "iRunningProjectCount": 2,
            "listRunningProjects": [
                {"sWorkflowName": "Same", "sProjectRepoPath": "/z"},
                {"sWorkflowName": "", "sProjectRepoPath": "/a"},
            ],
            "dictContainerLimits": {"fCpuLimit": 1.5, "fMemoryGigabytes": 1.25},
            "sMessage": "2 other projects are already running a pipeline in this container (Same, /a). The runs \
                will share 1.5 CPUs and 1.25 GB of memory, so each will run more slowly, and a script that sizes \
                itself by the machine's core count (for example 'all cores but one') will oversubscribe: inside \
                a container the reported core count is not the CPU limit."
        }));
    }

    #[tokio::test]
    async fn fnPreferNanoCpusAndUseUnroundedQuantitiesForThePayloadAndPlural() {
        for (iNano, sText) in [(1000000000, "1 CPU"), (1000000001, "1 CPUs")] {
            let recordReply = serde_json::from_value(json!({"HostConfig": {
                "NanoCpus": iNano, "CpuQuota": 3, "CpuPeriod": 2, "Memory": 1207959552
            }})).unwrap();
            let jsonNotice = foptionaljsonDescribeConcurrentRun(&[("A", "/a")], "/b", async || Some(recordReply))
                .await.unwrap();
            let sMessage = jsonNotice["sMessage"].as_str().unwrap();
            assert!(sMessage.starts_with("1 other project is already running a pipeline in this container (A)."));
            assert!(sMessage.contains(&format!("share {sText} and 1.12 GB of memory,")));
            assert_eq!(jsonNotice["dictContainerLimits"], json!({
                "fCpuLimit": f64::from(iNano) / 1e9, "fMemoryGigabytes": 1.125,
            }));
        }
    }

    #[tokio::test]
    async fn fnStillWarnWhenLimitsAreUnreadableOrUnset() {
        for jsonReply in [Value::Null, json!({}), json!({"HostConfig": {}}),
            json!({"HostConfig":{"NanoCpus": -1, "CpuQuota": 3, "CpuPeriod": 0, "Memory": -1}}),
            json!({"HostConfig":{"CpuQuota": -1, "CpuPeriod": 100, "Memory": 0}})]
        {
            let optionalrecordReply = serde_json::from_value(jsonReply).unwrap();
            let jsonNotice = foptionaljsonDescribeConcurrentRun(&[("", "/other")], "/mine", async || optionalrecordReply)
                .await.unwrap();
            assert_eq!(jsonNotice["dictContainerLimits"], json!({"fCpuLimit": null, "fMemoryGigabytes": null}));
            assert!(jsonNotice["sMessage"].as_str().unwrap().contains("(/other). The runs will share all the \
                CPUs Docker gives this container and the memory Docker gives this container,"));
        }
    }

    #[test]
    fn fnRoundOnlyTheFinalRatioOfWideQuotaFields() {
        assert_eq!(fdCalculateCpuLimit(9007199254740993, 3), 3002399751580331.0);
        assert_eq!(fdCalculateCpuLimit(9007199254740992, 9007199254740997), 0.9999999999999994);
        assert_eq!(fdCalculateCpuLimit(9007199254740993, 1), 9007199254740992.0);
        assert_eq!(fdCalculateCpuLimit(9007199254740995, 1), 9007199254740996.0);
    }
}
