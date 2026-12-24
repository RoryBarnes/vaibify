//! Dependency order and one-pass downstream membership over materialized adjacency.
#![forbid(unsafe_code)]

use alloc::{collections::BTreeSet, string::String, vec, vec::Vec};

pub fn flistCreateReverseTopologicalOrder(listChildren: &[Vec<usize>]) -> Vec<usize> {
    let iStepCount = listChildren.len();
    let mut listInDegree = vec![0usize; iStepCount];
    for listDownstream in listChildren {
        for &iChild in listDownstream {
            if iChild < iStepCount {
                listInDegree[iChild] += 1;
            }
        }
    }
    let mut listOrder: Vec<usize> = (0..iStepCount)
        .filter(|&iIndex| listInDegree[iIndex] == 0).collect();
    let mut listVisited = vec![false; iStepCount];
    let mut iReadyIndex = 0;
    while iReadyIndex < listOrder.len() {
        let iCurrent = listOrder[iReadyIndex];
        iReadyIndex += 1;
        listVisited[iCurrent] = true;
        for &iChild in &listChildren[iCurrent] {
            if iChild < iStepCount {
                listInDegree[iChild] -= 1;
                if listInDegree[iChild] == 0 {
                    listOrder.push(iChild);
                }
            }
        }
    }
    for (iIndex, &bVisited) in listVisited.iter().enumerate() {
        if !bVisited {
            listOrder.push(iIndex);
        }
    }
    listOrder.reverse();
    listOrder
}

/// Propagate current child membership once in the original reverse order.
/// Cycles retain the legacy partial result; this is not fixed-point reachability.
pub fn flistCreateDownstreamIndices(listChildren: &[Vec<usize>]) -> Result<Vec<Vec<usize>>, String> {
    let iStepCount = listChildren.len();
    if listChildren.iter().any(|listRow| listRow.iter().any(|&iChild| iChild >= iStepCount)) {
        return Err(String::from("downstream child index must be within the graph"));
    }
    let mut listMembership: Vec<BTreeSet<usize>> = vec![BTreeSet::new(); iStepCount];
    for iIndex in flistCreateReverseTopologicalOrder(listChildren) {
        for &iChild in &listChildren[iIndex] {
            let setInherited = listMembership[iChild].clone();
            let _ = listMembership[iIndex].insert(iChild);
            listMembership[iIndex].extend(setInherited);
        }
    }
    Ok(listMembership.into_iter().map(|setMembers| setMembers.into_iter().collect()).collect())
}
