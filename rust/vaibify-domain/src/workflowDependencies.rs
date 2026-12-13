//! Reverse dependency order over an already-materialized adjacency sequence.
#![forbid(unsafe_code)]

use alloc::{vec, vec::Vec};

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
