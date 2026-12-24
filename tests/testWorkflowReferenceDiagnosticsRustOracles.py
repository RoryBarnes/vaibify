"""Compare original diagnostic groups without erasing warning traversal.

Raw regex recognition and Unicode decimal conversion stay Python responsibilities.
Only set-element order among whole positional groups inside one text is normalized.
No production proxy, native parser, admission or serialized-order parity is claimed.
"""

import hashlib
import json
import re
from pathlib import Path

import pytest

from vaibify.gui import workflowManager


_PATH_CORPUS = Path(__file__).parent / "fixtures/workflowReferenceDiagnostics/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())
_S_REFERENCE_SHA256 = "0f0307d970af2a1d636e4bbbdfdf1b05e3aa578adf3e25bd055f75b0fa7afa22"


def _fdictCaptureOriginalReferenceInputs(sText):
    return {
        "sText": sText,
        "listPositional": [[sNumber, str(int(sNumber)), sVariable]
            for sNumber, sVariable in re.findall(workflowManager.S_STEP_REF_PATTERN, sText)],
        "listSymbolic": [list(tCapture) for tCapture in
            re.findall(workflowManager.S_STEP_SYMBOLIC_PATTERN, sText)],
    }


def _flistReadOriginalPositionalWarningGroups(sText, sStepLabel, iNumber, dictWorkflow, dictRegistry):
    listGroups = []
    for sNumber, sVariable in sorted(workflowManager.fsetExtractStepReferences(sText)):
        saWarnings = []
        sSingleToken = f"{{Step{sNumber}.{sVariable}}}"
        workflowManager._fnCheckCommandReferences(sSingleToken, sStepLabel, iNumber,
            dictWorkflow, dictRegistry, saWarnings)
        listGroups.append({"saCapture": [sNumber, str(int(sNumber)), sVariable],
            "saWarnings": saWarnings})
    return listGroups


def _fdictReadOriginalReferenceReport(sText, iIndex, dictWorkflow, dictRegistry, dictIds):
    saSymbolicWarnings = []
    sStepLabel = f"Step{iIndex + 1:02d}"
    listGroups = _flistReadOriginalPositionalWarningGroups(sText, sStepLabel,
        iIndex + 1, dictWorkflow, dictRegistry)
    workflowManager._fnCheckSymbolicReferences(sText, sStepLabel, iIndex + 1,
        dictRegistry, dictIds, saSymbolicWarnings)
    return {
        "iStepIndex": iIndex, "sText": sText,
        "listPositionalWarningGroups": listGroups,
        "listSymbolicWarnings": saSymbolicWarnings,
        "listResidualStepTokens": workflowManager.flistResidualStepTokens(sText),
        "listResidualWorkflowTokens": workflowManager.flistResidualWorkflowTokens(sText),
    }


def _fiConsumePositionalWarningGroups(saActual, iCursor, listGroups):
    listRemaining = [dictGroup["saWarnings"] for dictGroup in listGroups]
    while listRemaining:
        iMatch = -1
        for iIndex, saWarnings in enumerate(listRemaining):
            if saActual[iCursor:iCursor + len(saWarnings)] == saWarnings:
                iMatch = iIndex
                break
        assert iMatch >= 0, "Positional warning group order or multiplicity changed"
        iCursor += len(listRemaining.pop(iMatch))
    return iCursor


def _fnAssertOriginalWarningTraversal(saActual, listReports):
    iCursor = 0
    for dictReport in listReports:
        iCursor = _fiConsumePositionalWarningGroups(saActual, iCursor,
            dictReport["listPositionalWarningGroups"])
        saSymbolic = dictReport["listSymbolicWarnings"]
        assert saActual[iCursor:iCursor + len(saSymbolic)] == saSymbolic, (
            "Symbolic warning order or step/text traversal changed")
        iCursor += len(saSymbolic)
    assert iCursor == len(saActual), "Unexpected warnings outside the ordered report"


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listAccepted"],
    ids=[dictCase["sName"] for dictCase in _DICT_CORPUS["listAccepted"]])
def testTheOriginalReferenceDiagnosticsMatchIndependentLiterals(dictCase):
    assert hashlib.sha256(Path(workflowManager.__file__).read_bytes()).hexdigest() == _S_REFERENCE_SHA256
    dictWorkflow = dictCase["dictRequest"]["dictWorkflow"]
    dictRegistry = workflowManager.fdictBuildStemRegistry(dictWorkflow)
    dictIds = workflowManager.fdictStepIdToIndex(dictWorkflow)
    listCaptures = []
    listReports = []
    for iIndex, dictStep in enumerate(dictWorkflow["listSteps"]):
        for sText in workflowManager.flistCollectReferenceStrings(dictStep):
            listCaptures.append(_fdictCaptureOriginalReferenceInputs(sText))
            listReports.append(_fdictReadOriginalReferenceReport(sText, iIndex,
                dictWorkflow, dictRegistry, dictIds))
    assert listCaptures == dictCase["dictRequest"]["listCaptures"]
    saWarnings = [sWarning for dictReport in listReports for sWarning in
        [sValue for dictGroup in dictReport["listPositionalWarningGroups"]
            for sValue in dictGroup["saWarnings"]] + dictReport["listSymbolicWarnings"]]
    assert {"listTextReports": listReports, "listWarnings": saWarnings} == dictCase["dictExpected"]
    _fnAssertOriginalWarningTraversal(workflowManager.flistValidateReferences(dictWorkflow), listReports)


def _flistCreateWarningTraversalFixture():
    return [
        {"listPositionalWarningGroups": [{"saWarnings": ["deprecated-A", "suffix-A"]},
            {"saWarnings": ["deprecated-B"]}], "listSymbolicWarnings": ["symbolic-A", "symbolic-B"]},
        {"listPositionalWarningGroups": [{"saWarnings": ["deprecated-C", "suffix-C"]}],
            "listSymbolicWarnings": ["symbolic-C"]},
    ]


def testTheComparisonAllowsOnlyWholeGroupsWithinOneText():
    _fnAssertOriginalWarningTraversal(["deprecated-B", "deprecated-A", "suffix-A",
        "symbolic-A", "symbolic-B", "deprecated-C", "suffix-C", "symbolic-C"],
        _flistCreateWarningTraversalFixture())


@pytest.mark.parametrize("saActual", [
    ["suffix-A", "deprecated-A", "deprecated-B", "symbolic-A", "symbolic-B", "deprecated-C", "suffix-C", "symbolic-C"],
    ["deprecated-A", "deprecated-B", "suffix-A", "symbolic-A", "symbolic-B", "deprecated-C", "suffix-C", "symbolic-C"],
    ["deprecated-A", "suffix-A", "deprecated-B", "symbolic-B", "symbolic-A", "deprecated-C", "suffix-C", "symbolic-C"],
    ["deprecated-C", "suffix-C", "symbolic-C", "deprecated-A", "suffix-A", "deprecated-B", "symbolic-A", "symbolic-B"],
    ["deprecated-A", "suffix-A", "symbolic-A", "symbolic-B", "deprecated-C", "suffix-C", "symbolic-C"],
    ["deprecated-A", "suffix-A", "deprecated-B", "symbolic-A", "symbolic-B", "deprecated-C", "suffix-C", "symbolic-C", "extra"],
])
def testTheComparisonRefusesWarningSequenceLoss(saActual):
    with pytest.raises(AssertionError):
        _fnAssertOriginalWarningTraversal(saActual, _flistCreateWarningTraversalFixture())


def testTheComparisonKeepsIdenticalRawAliasGroupsAsDistinctOccurrences():
    listReports = [{"listPositionalWarningGroups": [{"saWarnings": ["deprecated-A"]},
        {"saWarnings": ["deprecated-A"]}], "listSymbolicWarnings": []}]
    _fnAssertOriginalWarningTraversal(["deprecated-A", "deprecated-A"], listReports)
    with pytest.raises(AssertionError):
        _fnAssertOriginalWarningTraversal(["deprecated-A"], listReports)
