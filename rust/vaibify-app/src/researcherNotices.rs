//! What the open page has to tell the researcher although they did not do it: an agent in the
//! container changed the project, or was refused something. The page asks for news again and again
//! and says which notice it saw last, so an answer that got lost is repeated. The hub writes every
//! sentence itself; text from an agent never reaches one.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde::Serialize;
use serde_json::{json, Value};

/// A page that was away for longer misses the oldest. It loads the project again on its return.
const I_NOTICES_KEPT: usize = 50;

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "lowercase")]
pub(crate) enum NoticeLevel { Info, Warning, Error }

#[derive(Default)]
struct ContainerNotices { iNewest: u64, listNotices: Vec<(u64, Value)>, setToldOnce: BTreeSet<String> }

/// The notices of every container. The numbers rise over all of them while the hub runs, so
/// a page that stays open while its container is gone for a while misses nothing afterwards.
#[derive(Default)]
pub(crate) struct ResearcherNotices { iLastNumber: u64, dictContainers: BTreeMap<String, ContainerNotices> }

impl ResearcherNotices {
    pub(crate) fn fnQueue(&mut self, sContainerId: &str, recordLevel: NoticeLevel, sMessage: &str) {
        self.iLastNumber += 1;
        let recordContainer = self.dictContainers.entry(sContainerId.to_owned()).or_default();
        recordContainer.iNewest = self.iLastNumber;
        recordContainer.listNotices.push((self.iLastNumber, json!({"iNoticeId": self.iLastNumber, "sLevel": recordLevel, "sMessage": sMessage})));
        let iTooMany = recordContainer.listNotices.len().saturating_sub(I_NOTICES_KEPT);
        recordContainer.listNotices.drain(..iTooMany);
    }

    /// Queue a notice about a lasting condition, which every request meets again, only the first time.
    pub(crate) fn fnQueueOnce(&mut self, sContainerId: &str, sCondition: &str, recordLevel: NoticeLevel, sMessage: &str) {
        if self.dictContainers.entry(sContainerId.to_owned()).or_default().setToldOnce.insert(sCondition.to_owned()) { self.fnQueue(sContainerId, recordLevel, sMessage); }
    }

    /// Say that an agent changed the project. The caller has saved the change, knows that the
    /// request came from an agent, and calls this once for a request.
    pub(crate) fn fnAnnounceAgentChange(&mut self, sContainerId: &str, sOperation: &str) {
        let mut iterLetters = sOperation.chars();
        let sStart: String = iterLetters.next().into_iter().flat_map(char::to_lowercase).collect();
        self.fnQueue(sContainerId, NoticeLevel::Info, &format!("An in-container agent changed this project: {sStart}{}.", iterLetters.as_str()));
    }

    /// The part of the answer to a page that saw a notice last. A page that has just loaded the
    /// project gives a negative number: it gets no history, only the newest number.
    pub(crate) fn fjsonDescribeNews(&self, sContainerId: &str, iLastSeen: i64) -> Value {
        let optionalrecordContainer = self.dictContainers.get(sContainerId);
        let listNotices = optionalrecordContainer.map_or(&[][..], |recordContainer| recordContainer.listNotices.as_slice());
        let listNews: Vec<&Value> = listNotices.iter().filter(|(iNumber, _)| u64::try_from(iLastSeen).is_ok_and(|iSeen| *iNumber > iSeen)).map(|(_, jsonNotice)| jsonNotice).collect();
        json!({"listResearcherNotices": listNews, "iNewestNoticeId": optionalrecordContainer.map_or(0, |recordContainer| recordContainer.iNewest)})
    }

    /// Forget the containers that are gone. The caller adds the projects on the host, which Docker does
    /// not list, and does not call this while Docker gives no list.
    pub(crate) fn fnKeepOnly(&mut self, setContainerIds: &BTreeSet<String>) { self.dictContainers.retain(|sContainerId, _| setContainerIds.contains(sContainerId)); }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fsaReadNews(recordNotices: &ResearcherNotices, sContainerId: &str, iLastSeen: i64) -> Vec<String> {
        recordNotices.fjsonDescribeNews(sContainerId, iLastSeen)["listResearcherNotices"].as_array().unwrap().iter().map(|jsonNotice| jsonNotice["sMessage"].as_str().unwrap().to_owned()).collect()
    }

    #[test]
    fn fnRepeatANoticeUntilThePageHasSeenIt() {
        let mut recordNotices = ResearcherNotices::default();
        recordNotices.fnQueue("idOne", NoticeLevel::Warning, "first");
        recordNotices.fnQueue("idTwo", NoticeLevel::Error, "other");
        recordNotices.fnAnnounceAgentChange("idOne", "Delete a step");
        assert!(fsaReadNews(&recordNotices, "idOne", -1).is_empty() && fsaReadNews(&recordNotices, "idThree", 0).is_empty());
        for _ in 0..2 { assert_eq!(fsaReadNews(&recordNotices, "idOne", 0), ["first", "An in-container agent changed this project: delete a step."]); }
        let jsonNews = recordNotices.fjsonDescribeNews("idOne", 1);
        assert_eq!(jsonNews, json!({"iNewestNoticeId": 3, "listResearcherNotices": [{"iNoticeId": 3, "sLevel": "info", "sMessage": "An in-container agent changed this project: delete a step."}]}));
        assert!(fsaReadNews(&recordNotices, "idOne", 3).is_empty());
    }

    #[test]
    fn fnKeepTheNewestNoticesAndTellALastingConditionOnce() {
        let mut recordNotices = ResearcherNotices::default();
        for iNotice in 0..60 { recordNotices.fnQueue("idOne", NoticeLevel::Info, &iNotice.to_string()); }
        let saNews = fsaReadNews(&recordNotices, "idOne", 0);
        assert_eq!((saNews.len(), saNews[0].as_str(), saNews[49].as_str()), (50, "10", "59"));
        for sContainerId in ["idOne", "idOne", "idTwo"] { recordNotices.fnQueueOnce(sContainerId, "old client", NoticeLevel::Warning, "rebuild"); }
        assert_eq!((fsaReadNews(&recordNotices, "idOne", 60).len(), fsaReadNews(&recordNotices, "idTwo", 0).len()), (1, 1));
        // The container goes and comes back while the page stays open. The page saw number 61.
        recordNotices.fnKeepOnly(&BTreeSet::from(["idTwo".to_owned()]));
        assert_eq!((fsaReadNews(&recordNotices, "idOne", 0).len(), fsaReadNews(&recordNotices, "idTwo", 0).len()), (0, 1));
        recordNotices.fnQueueOnce("idOne", "old client", NoticeLevel::Warning, "rebuild again");
        assert_eq!(fsaReadNews(&recordNotices, "idOne", 61), ["rebuild again"]);
    }
}
