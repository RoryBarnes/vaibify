//! What saving a new memory or CPU limit does to a container that runs now, and what to tell the
//! user about it. A lower memory limit is never applied to a running container, because Linux
//! would stop one of its processes. Nothing here changes a container.
#![forbid(unsafe_code)]

use bollard::models::{ContainerInspectResponse, HostConfig};
use serde_json::{json, Value};
use crate::containerLimits::DesiredContainerLimits;
use crate::containerMemory::current::fsFormatByteAmount;

const I_NANO_CPUS_PER_CPU: i128 = 1_000_000_000;

#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) enum LimitChange {
    Nothing,
    /// Change the running container. `Some` is the new limit of memory and swap together, and -1
    /// means none; a change of the CPU limit has no such value.
    Now(Option<i128>),
    /// Wait for the next start, for this reason.
    NextStart(&'static str),
}

fn foptionalrecordReadHost(optionalrecordInspection: Option<&ContainerInspectResponse>) -> Option<&HostConfig> {
    optionalrecordInspection.and_then(|recordInspection| recordInspection.host_config.as_ref())
}

/// Docker writes "no limit" as 0 or leaves the number out.
fn foptionaliReadPositive(optionaliValue: Option<i64>) -> Option<i128> { optionaliValue.filter(|iValue| *iValue > 0).map(i128::from) }

/// Plan the change of the memory limit. `None` for the container means that it could not be read.
pub(crate) fn frecordPlanMemory(recordDesired: &DesiredContainerLimits, optionalrecordInspection: Option<&ContainerInspectResponse>) -> LimitChange {
    let Some(recordHost) = foptionalrecordReadHost(optionalrecordInspection) else { return LimitChange::NextStart("the running limit is unreadable"); };
    let optionaliDesired = recordDesired.optionaldMemoryBytes.map(|dBytes| dBytes as i128);
    match (foptionaliReadPositive(recordHost.memory), optionaliDesired) {
        (iRunning, iDesired) if iRunning == iDesired => LimitChange::Nothing,
        (None, _) => LimitChange::NextStart("Docker cannot add a memory limit to a running container"),
        (_, None) => LimitChange::NextStart("Docker cannot remove a memory limit from a running container"),
        (Some(iRunning), Some(iDesired)) if iDesired < iRunning => LimitChange::NextStart("lowering a running container's memory limit can make the kernel kill a process"),
        // Docker raises the limit only together with the one for memory and swap. That one is
        // never lowered here, for the same reason.
        (_, Some(iDesired)) => match recordHost.memory_swap.map_or(0, i128::from) {
            0 => LimitChange::NextStart("the swap limit is unknown"),
            iSwap if iSwap < 0 => LimitChange::Now(Some(-1)),
            iSwap => LimitChange::Now(Some(iSwap.max(iDesired))),
        },
    }
}

/// Plan the change of the CPU limit. It only slows a container down, so it can always be applied
/// now, unless the container has the other form of this limit.
pub(crate) fn frecordPlanCpu(recordDesired: &DesiredContainerLimits, optionalrecordInspection: Option<&ContainerInspectResponse>) -> LimitChange {
    let Some(recordHost) = foptionalrecordReadHost(optionalrecordInspection) else { return LimitChange::NextStart("the running limit is unreadable"); };
    match foptionaliReadPositive(recordHost.nano_cpus) {
        Some(iRunning) if iRunning == recordDesired.iCpuCount as i128 * I_NANO_CPUS_PER_CPU => LimitChange::Nothing,
        None if foptionaliReadPositive(recordHost.cpu_quota).and(foptionaliReadPositive(recordHost.cpu_period)).is_some() =>
            LimitChange::NextStart("the container's CPU limit is set as a quota, which a live change would conflict with"),
        _ => LimitChange::Now(None),
    }
}

fn fsDescribeSavedMemory(recordDesired: &DesiredContainerLimits) -> String {
    recordDesired.optionaldMemoryBytes.map_or("vaibify.yml now sets no memory limit.".into(), |dBytes| format!("The memory limit in vaibify.yml is now {}.", fsFormatByteAmount(dBytes)))
}

fn fsDescribeSavedCpu(recordDesired: &DesiredContainerLimits, bCpuLimited: bool) -> String {
    match (bCpuLimited, recordDesired.iCpuCount) {
        (false, iCount) => format!("vaibify.yml now sets no CPU limit, so the container gets all cores but one ({iCount})."),
        (true, 1) => "The CPU limit in vaibify.yml is now 1 CPU.".into(),
        (true, iCount) => format!("The CPU limit in vaibify.yml is now {iCount} CPUs."),
    }
}

fn fsDescribeSaved(recordDesired: &DesiredContainerLimits, bMemory: bool, bCpuLimited: bool) -> String {
    if bMemory { fsDescribeSavedMemory(recordDesired) } else { fsDescribeSavedCpu(recordDesired, bCpuLimited) }
}

fn fjsonMakeOutcome(bMemory: bool, sOutcome: &str, sSentence: String) -> Value {
    json!({"sField":if bMemory { "memory" } else { "cpu" }, "sOutcome":sOutcome, "sSentence":sSentence})
}

/// Describe a saved limit of a project whose container does not run.
pub(crate) fn fjsonDescribeSavedLimit(recordDesired: &DesiredContainerLimits, bMemory: bool, bCpuLimited: bool) -> Value {
    fjsonMakeOutcome(bMemory, "nextStart", format!("{} It applies the next time the container starts.", fsDescribeSaved(recordDesired, bMemory, bCpuLimited)))
}

/// Describe what came of a planned change. Only a new look at the container can say that a change
/// was applied; the exit code of Docker cannot. `sFailure` holds the words of Docker, if any.
pub(crate) fn fjsonDescribeOutcome(recordDesired: &DesiredContainerLimits, bMemory: bool, bCpuLimited: bool, recordPlan: LimitChange, optionalrecordAfter: Option<&ContainerInspectResponse>, sFailure: &str) -> Value {
    let sSaved = fsDescribeSaved(recordDesired, bMemory, bCpuLimited);
    if let LimitChange::NextStart(sReason) = recordPlan {
        return fjsonMakeOutcome(bMemory, "nextStart", format!("{sSaved} It applies the next time the container starts: {sReason}."));
    }
    let recordLeft = if bMemory { frecordPlanMemory(recordDesired, optionalrecordAfter) } else { frecordPlanCpu(recordDesired, optionalrecordAfter) };
    if recordLeft == LimitChange::Nothing { return fjsonMakeOutcome(bMemory, "applied", format!("{sSaved} The running container has it now.")); }
    let sWhy = if sFailure.is_empty() { String::new() } else { format!(" ({sFailure})") };
    fjsonMakeOutcome(bMemory, "failed", format!("{sSaved} It could not be applied to the running container{sWhy}; it applies the next time the container starts."))
}

#[cfg(test)]
mod tests {
    use super::*;

    const I_GIGABYTE: i64 = 1 << 30;

    fn frecordInspect(jsonHost: Value) -> ContainerInspectResponse {
        ContainerInspectResponse { host_config: Some(serde_json::from_value(jsonHost).unwrap()), ..Default::default() }
    }

    fn frecordDesire(sCpuLimit: &str, dGigabytes: f64) -> DesiredContainerLimits { DesiredContainerLimits::foptionalrecordResolve(sCpuLimit, 8, dGigabytes).unwrap() }

    #[test]
    fn fnRaiseTheMemoryLimitAndNeverLowerIt() {
        let fsPlan = |dGigabytes: f64, iMemory: i64, iSwap: i64| match frecordPlanMemory(&frecordDesire("0", dGigabytes), Some(&frecordInspect(json!({"Memory":iMemory, "MemorySwap":iSwap})))) {
            LimitChange::Nothing => "nothing".to_string(),
            LimitChange::Now(optionaliSwap) => format!("now {}", optionaliSwap.unwrap()),
            LimitChange::NextStart(sReason) => sReason.to_string(),
        };
        assert_eq!(fsPlan(4.0, 4 * I_GIGABYTE, 0), "nothing");
        assert_eq!(fsPlan(0.0, 0, 0), "nothing");
        assert_eq!(fsPlan(4.0, 2 * I_GIGABYTE, 2 * I_GIGABYTE), format!("now {}", 4 * I_GIGABYTE));
        assert_eq!(fsPlan(4.0, 2 * I_GIGABYTE, 6 * I_GIGABYTE), format!("now {}", 6 * I_GIGABYTE));
        assert_eq!(fsPlan(4.0, 2 * I_GIGABYTE, -1), "now -1");
        assert_eq!(fsPlan(4.0, 2 * I_GIGABYTE, 0), "the swap limit is unknown");
        assert!(fsPlan(1.0, 2 * I_GIGABYTE, 2 * I_GIGABYTE).starts_with("lowering"));
        assert!(fsPlan(1.0, 0, 0).starts_with("Docker cannot add"));
        assert!(fsPlan(0.0, 2 * I_GIGABYTE, 0).starts_with("Docker cannot remove"));
        assert_eq!(frecordPlanMemory(&frecordDesire("0", 0.0), Some(&ContainerInspectResponse::default())), LimitChange::NextStart("the running limit is unreadable"));
    }

    #[test]
    fn fnChangeTheCpuLimitUnlessItIsAQuota() {
        let recordDesired = frecordDesire("2", 0.0);
        for (jsonHost, recordExpected) in [
            (json!({"NanoCpus":2_000_000_000_i64}), LimitChange::Nothing), (json!({"NanoCpus":1_000_000_000_i64}), LimitChange::Now(None)), (json!({}), LimitChange::Now(None)), (json!({"CpuQuota":50000}), LimitChange::Now(None)),
            (json!({"CpuQuota":50000, "CpuPeriod":100000}), LimitChange::NextStart("the container's CPU limit is set as a quota, which a live change would conflict with")),
        ] { assert_eq!(frecordPlanCpu(&recordDesired, Some(&frecordInspect(jsonHost.clone()))), recordExpected, "{jsonHost}"); }
        assert_eq!(frecordPlanCpu(&recordDesired, None), LimitChange::NextStart("the running limit is unreadable"));
    }

    #[test]
    fn fnBelieveOnlyTheContainer() {
        let recordDesired = frecordDesire("1", 4.0);
        let fsTell = |recordPlan: LimitChange, iMemory: i64, sFailure: &str| {
            let jsonFound = fjsonDescribeOutcome(&recordDesired, true, true, recordPlan, Some(&frecordInspect(json!({"Memory":iMemory, "MemorySwap":-1}))), sFailure);
            format!("{}: {}", jsonFound["sOutcome"].as_str().unwrap(), jsonFound["sSentence"].as_str().unwrap())
        };
        assert_eq!(fsTell(LimitChange::Now(None), 4 * I_GIGABYTE, "a warning"), "applied: The memory limit in vaibify.yml is now 4 GB. The running container has it now.");
        assert_eq!(fsTell(LimitChange::Now(None), 2 * I_GIGABYTE, "no"), "failed: The memory limit in vaibify.yml is now 4 GB. It could not be applied to the running container (no); it applies the next time the container starts.");
        assert_eq!(fsTell(LimitChange::NextStart("why"), 4 * I_GIGABYTE, ""), "nextStart: The memory limit in vaibify.yml is now 4 GB. It applies the next time the container starts: why.");
        assert_eq!(fjsonDescribeSavedLimit(&recordDesired, false, true), json!({"sField":"cpu", "sOutcome":"nextStart", "sSentence":"The CPU limit in vaibify.yml is now 1 CPU. It applies the next time the container starts."}));
        assert_eq!(fjsonDescribeSavedLimit(&frecordDesire("0", 0.0), false, false)["sSentence"], "vaibify.yml now sets no CPU limit, so the container gets all cores but one (7). It applies the next time the container starts.");
        assert_eq!(fjsonDescribeSavedLimit(&frecordDesire("0", 0.0), true, false)["sSentence"], "vaibify.yml now sets no memory limit. It applies the next time the container starts.");
    }
}
