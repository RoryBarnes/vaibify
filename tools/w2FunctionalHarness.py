"""Run finite W2 source, reference and proof checks after external admission.

The trusted adapter admits this candidate as DATA. This harness cannot admit
itself or promote any source into the chair's operational trust boundary.
"""

import contextlib
import ast
import base64
import ctypes
import select
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import time
import types

__all__ = ["fiMain"]

DICT_STATIC_SOURCES = {
    "w2Harness.py": ("tools/w2FunctionalHarness.py", "w2-integration-001"),
    "campaignCoordinator.py": ("tools/campaignCoordinator.py", "w2-coordinator-001"),
    "campaignCoordinatorBridge.py": ("tools/campaignCoordinatorBridge.py", "w2-integration-001"),
    "campaignJournalWriter.py": ("tools/campaignJournalWriter.py", "w2-integration-001"),
    "backendAcceptance.py": ("tools/backendAcceptance.py", "w2-acceptance-001"),
    "testCampaignCoordinator.py": ("tests/testCampaignCoordinator.py", "w2-coordinator-001"),
    "testBackendAcceptance.py": ("tests/testBackendAcceptance.py", "w2-acceptance-001"),
    "w2Cases.json": ("tests/fixtures/w2/w2Cases.json", "w2-integration-001"),
    "w2Oracles.json": ("tests/fixtures/w2/w2Oracles.json", "w2-integration-001"),
    "w2ControlledOutcomes.json": ("tests/fixtures/w2/w2ControlledOutcomes.json", "w2-integration-001"),
    "coordinatorModel.tla": ("verification/campaignCoordinator/Coordinator.tla", "w2-model-001"),
    "coordinatorModel.cfg": ("verification/campaignCoordinator/Coordinator.cfg", "w2-model-001"),
    "implementationCorrespondence.json": ("verification/campaignCoordinator/implementationCorrespondence.json", "w2-model-001"),
    "expectedTraces.json": ("verification/campaignCoordinator/expectedTraces.json", "w2-model-001"),
}
SET_OPERATION_KEYS = {
    "sState", "sOperationName", "sOperationId", "sTaskNonce", "iTaskDeadlineEpoch",
    "sCaseSetSha256", "sCandidateManifestSha256", "sReferenceManifestSha256",
    "sControlledOutcomesSha256", "sExpectedOracleSha256", "iTimeoutSeconds",
}
S_PROOF_MANIFEST_SHA256 = None


def _fnRequire(bCondition, sReason):
    if not bCondition:
        raise ValueError(sReason)


def _fsHash(baContent):
    return hashlib.sha256(baContent).hexdigest()


def _fdictRejectDuplicateKeys(listPairs):
    dictValue = {}
    for sKey, jsonValue in listPairs:
        _fnRequire(sKey not in dictValue, "duplicate control JSON key")
        dictValue[sKey] = jsonValue
    return dictValue


def _fnRejectNonfinite(sValue):
    raise ValueError("nonfinite control JSON number")


def _fdictDecode(baContent):
    dictValue = json.loads(baContent.decode("utf-8"), object_pairs_hook=_fdictRejectDuplicateKeys,
                           parse_constant=_fnRejectNonfinite)
    _fnRequire(type(dictValue) is dict, "control JSON must be an object")
    return dictValue


def _fbaRead(pathFile, iMaximumBytes=67108864):
    _fnRequire(pathFile.is_absolute() and pathFile.parent.resolve(strict=True) == pathFile.parent,
               "input path has an alias")
    iDescriptor = os.open(str(pathFile), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(iDescriptor, "rb") as fileInput:
        recordBefore = os.fstat(fileInput.fileno())
        _fnRequire(stat.S_ISREG(recordBefore.st_mode) and recordBefore.st_nlink == 1
                   and recordBefore.st_size <= iMaximumBytes, "input type or byte bound")
        baContent = fileInput.read(iMaximumBytes + 1)
        recordAfter = os.fstat(fileInput.fileno())
    recordFinal = pathFile.lstat()
    _fnRequire(len(baContent) == recordBefore.st_size <= iMaximumBytes
               and all(getattr(recordBefore, sField) == getattr(recordAfter, sField)
                       == getattr(recordFinal, sField) for sField in (
                           "st_dev", "st_ino", "st_uid", "st_gid", "st_mode",
                           "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")),
               "input changed while reading")
    return baContent


def _fnSaveNew(pathFile, baContent):
    _fnRequire(pathFile.parent.resolve(strict=True) == pathFile.parent, "output ancestor alias")
    iDescriptor = os.open(str(pathFile), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(iDescriptor, "wb") as fileOutput:
        fileOutput.write(baContent)
        fileOutput.flush()
        os.fsync(fileOutput.fileno())


def _fbaJson(dictValue):
    return (json.dumps(dictValue, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def _fdictVerifyInputs(pathRole, dictOperation, baOperation):
    baManifest = _fbaRead(pathRole / "w2CandidateManifest.json")
    _fnRequire(_fsHash(baManifest) == dictOperation["sCandidateManifestSha256"],
               "candidate manifest digest differs")
    dictManifest = _fdictDecode(baManifest)
    _fnRequire(set(dictManifest) == {"sState", "iSchemaVersion", "dictCandidateIdentity",
        "dictReferenceIdentity", "dictFiles"} and dictManifest["sState"] == "FROZEN_W2_CANDIDATE_SOURCE_MANIFEST"
        and type(dictManifest["iSchemaVersion"]) is int and dictManifest["iSchemaVersion"] == 1
        and set(dictManifest["dictFiles"]) == set(DICT_STATIC_SOURCES), "closed candidate manifest differs")
    dictSources = {"operationInputs.json": baOperation, "w2CandidateManifest.json": baManifest}
    for sName, tExpected in DICT_STATIC_SOURCES.items():
        dictPin = dictManifest["dictFiles"][sName]
        _fnRequire(set(dictPin) == {"sPath", "sSha256", "iBytes", "iOwner", "iGroup", "iMode",
            "sRepositoryPath", "sSourceOwner"} and dictPin["sPath"] == str(pathRole / sName)
            and (dictPin["sRepositoryPath"], dictPin["sSourceOwner"]) == tExpected
            and (dictPin["iOwner"], dictPin["iGroup"], dictPin["iMode"]) == (I_W2_PROTECTED_UID, I_W2_PROTECTED_GID, 0o640),
            "candidate path/owner mapping differs")
        baContent = _fbaRead(pathRole / sName)
        recordFile = (pathRole / sName).lstat()
        _fnRequire((recordFile.st_uid, recordFile.st_gid, stat.S_IMODE(recordFile.st_mode)) == (I_W2_PROTECTED_UID, I_W2_PROTECTED_GID, 0o640)
                   and type(dictPin["iBytes"]) is int and dictPin["iBytes"] == len(baContent)
                   and dictPin["sSha256"] == _fsHash(baContent), "candidate physical source pin differs")
        dictSources[sName] = baContent
    _fnRequire(len(dictSources) == 16 and sum(map(len, dictSources.values())) <= 67108864,
               "candidate sixteen-input set exceeds its bound")
    _fnRequire(_fsHash(dictSources["w2Cases.json"]) == dictOperation["sCaseSetSha256"]
               and _fsHash(dictSources["w2Oracles.json"]) == dictOperation["sExpectedOracleSha256"]
               and _fsHash(dictSources["w2ControlledOutcomes.json"]) == dictOperation["sControlledOutcomesSha256"],
               "case, oracle or controlled-outcome bytes differ")
    return {"dictManifest": dictManifest, "dictSources": dictSources}


def _fdictVerifyAcceptanceContext(pathRole, dictOperation):
    dictPlan = _fdictDecode(_fbaRead(pathRole / "operationPlan.json"))
    baAuthority = _fbaRead(pathRole / "operationAuthority.json")
    dictAuthority = _fdictDecode(baAuthority)
    dictFacility = _fdictDecode(_fbaRead(pathRole / "w1bFacilityManifest.json"))
    dictSelection = dictFacility["dictReferenceValidation"]
    _fnRequire(dictPlan["sOperationClass"] == "admission-control"
        and dictPlan["sOperationName"] == "admission-controls" and dictPlan["sAdmissionPhase"] == "reference-validation"
        and dictPlan["sOperationId"] == dictOperation["sOperationId"]
        and dictPlan["iTaskDeadlineEpoch"] == dictOperation["iTaskDeadlineEpoch"]
        and dictSelection["sState"] == "SUPERVISOR_SELECTED_FIXED_W2_NONLIVE_CHECKS"
        and dictSelection["sLogicalOperation"] == dictOperation["sOperationName"]
        and dictSelection["bOperationalPromotionRequested"] is False
        and dictSelection["dictOperationInputPin"]["sSha256"] == _fsHash(_fbaRead(pathRole / "operationInputs.json"))
        and dictAuthority["sOperationClass"] == "admission-control"
        and dictAuthority["sState"] == "CURATED_GUIDE_BOUND_NATIVE_OPERATION"
        and dictAuthority["bOperationAuthorized"] is True
        and dictAuthority["sOperationPlanSha256"] == _fsHash(_fbaRead(pathRole / "operationPlan.json")),
        "fixed supervised admission route and logical W2 choice differ")
    baReference = _fbaRead(pathRole / "candidateSourceManifest.json")
    _fnRequire(_fsHash(baReference) == dictOperation["sReferenceManifestSha256"], "H2 reference inventory differs")
    dictReference = _fdictDecode(baReference)
    _fnRequire(dictPlan["dictRequiredActualBindings"]["sCandidateCommit"] == DICT_W2_EXECUTION_BINDINGS["dictReferenceIdentity"]["sCommit"]
        and dictPlan["dictRequiredActualBindings"]["sCandidateTree"] == DICT_W2_EXECUTION_BINDINGS["dictReferenceIdentity"]["sTree"]
        and dictOperation["sReferenceManifestSha256"] == DICT_W2_EXECUTION_BINDINGS["dictReferenceIdentity"]["sReferenceManifestSha256"],
        "current H2 reference identity differs")
    dictSourcePins = {sName: {"sSha256": dictPin["sSha256"], "iBytes": dictPin["iBytes"]}
        for sName, dictPin in dictReference["dictFiles"].items()
        if sName.startswith("vaibify/") and sName.endswith(".py")}
    _fnRequire(bool(dictSourcePins), "actual H2 Python source pins missing")
    return {"dictSourcePins": dictSourcePins, "sAuthoritySha256": _fsHash(baAuthority),
        "sExecutionRoute": "fixed admission/reference-validation", "sLogicalOperation": dictOperation["sOperationName"],
        "sGuideAgreementSha256": dictSelection["sGuideAgreementSha256"],
        "bApplicationWorkRouteExercised": False, "bOperationalPromotionClaimed": False}



def _fdictLoadFlatModules(pathRole, dictSources):
    _fnRequire("tools" not in sys.modules and not any(sName.startswith("vaibify") for sName in sys.modules),
               "candidate/reference modules were preloaded before HOME")
    moduleTools = types.ModuleType("tools")
    moduleTools.__path__ = [str(pathRole)]
    moduleTools.__package__ = "tools"
    sys.modules["tools"] = moduleTools
    dictOrigins = {}
    for sLeaf in ("campaignCoordinator", "campaignJournalWriter", "campaignCoordinatorBridge", "backendAcceptance"):
        sName = "tools." + sLeaf
        pathSource = pathRole / (sLeaf + ".py")
        baSource = dictSources[pathSource.name]
        moduleLoaded = types.ModuleType(sName)
        moduleLoaded.__file__ = str(pathSource)
        moduleLoaded.__package__ = "tools"
        sys.modules[sName] = moduleLoaded
        setattr(moduleTools, sLeaf, moduleLoaded)
        exec(compile(baSource, str(pathSource), "exec"), moduleLoaded.__dict__)
        _fnRequire(moduleLoaded.__name__ == sName and moduleLoaded.__file__ == str(pathSource)
                   and _fsHash(_fbaRead(pathSource)) == _fsHash(baSource), "flat module origin changed")
        dictOrigins[sName] = {"sPath": str(pathSource), "sSha256": _fsHash(baSource), "iBytes": len(baSource)}
    return dictOrigins


def _ftReadDeclaredHistoricalControl(pathRole):
    pathData = pathRole / "coordinatorBootstrapHistory.json"
    dictCapsule = _fdictDecode(_fbaRead(pathRole / "capsule.json", 1048576))
    listPins = [dictPin for dictPin in dictCapsule["listInputs"]
        if Path(dictPin["sPath"]).name == pathData.name]
    if not listPins:
        _fnRequire(not os.path.lexists(pathData), "undeclared historical control DATA is present")
        return None
    _fnRequire(len(listPins) == 1, "historical control DATA declaration is ambiguous")
    dictPin = listPins[0]
    _fnRequire(set(dictPin) == {"sPath", "sSha256", "iBytes", "iOwner", "iGroup", "iMode"}
        and dictPin["sPath"] == str(pathData) and type(dictPin["iBytes"]) is int
        and 0 < dictPin["iBytes"] <= 8388608
        and (dictPin["iOwner"], dictPin["iGroup"], dictPin["iMode"])
            == (I_W2_PROTECTED_UID, I_W2_PROTECTED_GID, 0o640), "historical control DATA is not a fixed protected role input")
    baData = _fbaRead(pathData, 8388608)
    recordData = pathData.lstat()
    _fnRequire((recordData.st_uid, recordData.st_gid, stat.S_IMODE(recordData.st_mode))
        == (I_W2_PROTECTED_UID, I_W2_PROTECTED_GID, 0o640)
        and len(baData) == dictPin["iBytes"] and _fsHash(baData) == dictPin["sSha256"],
        "historical control DATA bytes or ownership differ from the protected declaration")
    dictData = _fdictDecode(baData)
    _fnRequire(set(dictData) == {"sState", "iSchemaVersion", "dictSnapshot", "dictHistoricalPrefix",
        "sSnapshotBase64", "dictProvenancePin", "iExpectedHistoricalInstructions"}
        and dictData["sState"] == "ROOT_CURATED_ACTUAL_CANONICAL_HISTORY_CONTROL_DATA_NOT_AUTHORITY"
        and type(dictData["iSchemaVersion"]) is int and dictData["iSchemaVersion"] == 1
        and type(dictData["sSnapshotBase64"]) is str
        and type(dictData["iExpectedHistoricalInstructions"]) is int
        and dictData["iExpectedHistoricalInstructions"] > 0, "historical control DATA is not closed")
    for sName in ("dictSnapshot", "dictHistoricalPrefix"):
        dictRecord = dictData[sName]
        _fnRequire(type(dictRecord) is dict and set(dictRecord) == {"iSequence", "sSha256", "iBytes"}
            and all(type(dictRecord[sKey]) is int and dictRecord[sKey] > 0 for sKey in ("iSequence", "iBytes"))
            and dictRecord["iBytes"] <= 8388608 and re.fullmatch(r"[0-9a-f]{64}", dictRecord["sSha256"]),
            "historical snapshot or prefix declaration is malformed")
    baSnapshot = base64.b64decode(dictData["sSnapshotBase64"], validate=True)
    _fnRequire(len(baSnapshot) == dictData["dictSnapshot"]["iBytes"]
        and _fsHash(baSnapshot) == dictData["dictSnapshot"]["sSha256"] and baSnapshot.endswith(b"\n"),
        "actual historical snapshot bytes differ")
    listLines = baSnapshot.splitlines(keepends=True)
    listEvents = [_fdictDecode(baLine) for baLine in listLines]
    _fnRequire(all(baLine.endswith(b"\n") for baLine in listLines)
        and all(type(dictEvent.get("iSequence")) is int and dictEvent["iSequence"] > 0 for dictEvent in listEvents)
        and all(dictBefore["iSequence"] < dictAfter["iSequence"]
            for dictBefore, dictAfter in zip(listEvents, listEvents[1:]))
        and listEvents[-1]["iSequence"] == dictData["dictSnapshot"]["iSequence"]
        and not any(dictEvent.get("sEventKind") in ("coordinator-transition", "coordinator-dispatch-intent")
                    for dictEvent in listEvents), "historical control cannot reset an existing coordinator")
    iCutoff = dictData["dictHistoricalPrefix"]["iSequence"]
    iLines = sum(dictEvent["iSequence"] <= iCutoff for dictEvent in listEvents)
    baPrefix = b"".join(listLines[:iLines])
    _fnRequire(iLines > 0 and listEvents[iLines - 1]["iSequence"] == iCutoff
        and len(baPrefix) == dictData["dictHistoricalPrefix"]["iBytes"]
        and _fsHash(baPrefix) == dictData["dictHistoricalPrefix"]["sSha256"],
        "actual historical prefix is not the declared exact snapshot prefix")
    return dictPin, dictData, baSnapshot, listLines, listEvents, iLines


def _fdictRunActualHistoricalControl(pathRole, pathOutput, moduleTest):
    tInput = _ftReadDeclaredHistoricalControl(pathRole)
    if tInput is None:
        return {"sState": "ACTUAL_HISTORY_DATA_NOT_DECLARED", "sStatus": "NOTRUN", "bActualHistoryProofClaimed": False}
    dictPin, dictData, baSnapshot, listLines, listEvents, iPrefixLines = tInput
    moduleWriter = sys.modules["tools.campaignJournalWriter"]
    moduleBridge = sys.modules["tools.campaignCoordinatorBridge"]
    pathControl = pathOutput / "actual-history-owned-control"
    pathControl.mkdir(mode=0o700)
    listLegacy = [dictEvent for dictEvent in listEvents[:iPrefixLines]
        if dictEvent.get("sEventKind") == "council-instruction-published"]
    _fnRequire(len(listLegacy) == dictData["iExpectedHistoricalInstructions"], "historical instruction count differs from Root DATA")
    dictResults = {}
    for sCase in ("original", "changed-noninstruction-prefix"):
        pathCase = pathControl / sCase
        pathCase.mkdir(mode=0o700)
        dictController, dictTemplate = moduleTest._ftBuildOwnedBridgeFixture(pathCase)
        baJournal = baSnapshot
        if sCase != "original":
            listChanged = list(listLines)
            iChange = next(iIndex for iIndex, dictEvent in enumerate(listEvents[:iPrefixLines])
                if dictEvent.get("sEventKind") != "council-instruction-published")
            dictChanged = dict(listEvents[iChange], sOwnedHistoryTamperWitness="changed only inside the owned clone")
            listChanged[iChange] = (json.dumps(dictChanged, sort_keys=True,
                separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
            baJournal = b"".join(listChanged)
            _fnRequire(baJournal != baSnapshot, "historical negative did not change actual bytes")
        pathJournal = Path(dictController["sJournalPath"])
        pathJournal.write_bytes(baJournal)
        dictInitial = _fdictDecode(_fbaRead(Path(dictController["sStatePath"])))
        dictInitial.update(iRevision=dictData["dictHistoricalPrefix"]["iSequence"],
            sSnapshotSha256=dictData["dictHistoricalPrefix"]["sSha256"])
        moduleTest._fnWriteOwnedAuthority(dictController, dictInitial)
        dictState = moduleBridge.fdictReadControllerState(dictController, moduleTest._fdictBuildOwnedAdapters())
        if sCase == "original":
            _fnRequire(dictState["sIntegrity"] == "VALID", "actual historical clone did not reconstruct valid integrity")
            with moduleWriter.contextLockJournal(pathJournal) as tLocked:
                _, dictSnapshot = tLocked
                listVisible = moduleWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"], {
                    "iSequence": dictData["dictHistoricalPrefix"]["iSequence"],
                    "sSha256": dictData["dictHistoricalPrefix"]["sSha256"], "baPrefix": b"".join(listLines[:iPrefixLines])})
            listOldVisible = [dictRow for dictRow in listVisible
                if dictRow["iSequence"] <= dictData["dictHistoricalPrefix"]["iSequence"]]
            _fnRequire(listOldVisible == [dict(dictEvent["dictInstruction"], iSequence=dictEvent["iSequence"])
                for dictEvent in listLegacy], "actual historical objects were normalized, lost or relabeled")
        listDecisions = [moduleTest._fdictCommitOwnedAction(dictController, dictTemplate, sAction)
                         for sAction in ("persist-intent", "publish")]
        pathCounter = pathCase / "effects/counter.txt"
        if sCase == "original":
            _fnRequire(all(dictDecision["sDecision"] == "ALLOW" for dictDecision in listDecisions)
                and pathCounter.read_bytes() == b"1", "actual historical clone did not reach exactly one owned effect")
            dictReplay = moduleTest._fdictCommitOwnedAction(dictController, dictTemplate, "publish")
            _fnRequire((dictReplay["sDecision"], dictReplay["sReason"]) == ("HOLD", "NO_BLIND_REPLAY")
                and pathCounter.read_bytes() == b"1" and pathJournal.read_bytes().startswith(baSnapshot),
                "actual historical clone allowed publication replay or changed original history")
        else:
            _fnRequire(dictState["sIntegrity"] == "MALFORMED"
                and all((dictDecision["sDecision"], dictDecision["sReason"]) == ("HOLD", "JOURNAL_MALFORMED")
                    for dictDecision in listDecisions)
                and not pathCounter.exists() and pathJournal.read_bytes() == baJournal,
                "changed actual historical prefix authorized an owned effect")
        dictResults[sCase] = {"sIntegrity": dictState["sIntegrity"],
            "iOwnedEffects": 1 if pathCounter.exists() else 0, "sStatus": "PASS"}
    return {"sState": "ACTUAL_PRIVATE_HISTORY_OWNED_CLONE_CONTROL_NOT_OPERATIONAL", "sStatus": "PASS",
        "dictDeclaredInputPin": dictPin, "dictSnapshot": dictData["dictSnapshot"],
        "dictHistoricalPrefix": dictData["dictHistoricalPrefix"], "dictProvenancePin": dictData["dictProvenancePin"],
        "iHistoricalObjectsPreserved": len(listLegacy), "dictResults": dictResults,
        "bOriginalHistoryRewritten": False, "bLiveCanonicalParentOrIdeEffectPerformed": False,
        "bOriginalReviewerAuthorityOrOperationalPromotionClaimed": False, "bStandingKillCreditClaimed": False}


def _fdictRunTests(pathRole, pathOutput, dictSources, dictReferenceContext, bCoordinator):
    import pytest
    sLeaf = "testCampaignCoordinator" if bCoordinator else "testBackendAcceptance"
    pathTest = pathRole / (sLeaf + ".py")
    moduleTest = types.ModuleType(sLeaf)
    moduleTest.__file__ = str(pathTest)
    moduleTest.__package__ = ""
    moduleTest.DICT_REFERENCE_CONTEXT = dictReferenceContext
    sys.modules[sLeaf] = moduleTest
    exec(compile(dictSources[pathTest.name], str(pathTest), "exec"), moduleTest.__dict__)
    moduleTest.DICT_REFERENCE_CONTEXT = dictReferenceContext
    sys.path.insert(0, str(pathRole))
    try:
        with (pathOutput / "pytest.stdout.bin").open("xb") as fileBytes:
            import io
            fileText = io.TextIOWrapper(fileBytes, encoding="utf-8", write_through=True)
            with contextlib.redirect_stdout(fileText), contextlib.redirect_stderr(fileText):
                iExit = int(pytest.main([str(pathTest), "-q", "--tb=short", "-p", "no:cacheprovider",
                    "--rootdir=" + str(pathTest.parent), "--confcutdir=" + str(pathTest.parent),
                    "-o", "addopts=", "--basetemp=" + str(pathOutput / "pytest-owned")]))
            fileText.flush()
            fileText.detach()
    finally:
        sys.path.remove(str(pathRole))
    _fnRequire(_fbaRead(pathTest) == dictSources[pathTest.name], "real staged test source changed")
    dictResult = {"sStatus": "PASS" if iExit == 0 else "FAIL", "iExitCode": iExit,
                  "sTestPath": str(pathTest), "sTestSha256": _fsHash(dictSources[pathTest.name])}
    if bCoordinator:
        dictResult["dictActualHistoricalPrefixControl"] = _fdictRunActualHistoricalControl(pathRole, pathOutput, moduleTest)
    return dictResult


def _fdictCaptureTool(saCommand, pathRun, fDeadline):
    """Capture bounded real child streams and reap the exact child we launch."""
    dictEnvironment = dict(os.environ)
    for sName in ("JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH"):
        dictEnvironment.pop(sName, None)
    processTool = subprocess.Popen(saCommand, cwd=str(pathRun), env=dictEnvironment,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=False)
    selectorStreams = selectors.DefaultSelector()
    dictFiles = {}
    iCaptured = 0
    sStop = ""
    try:
        for sStream, filePipe in (("stdout", processTool.stdout), ("stderr", processTool.stderr)):
            os.set_blocking(filePipe.fileno(), False)
            selectorStreams.register(filePipe, selectors.EVENT_READ, sStream)
            dictFiles[sStream] = (pathRun / (sStream + ".bin")).open("xb")
        while selectorStreams.get_map():
            if not sStop and time.monotonic() >= fDeadline:
                sStop = "deadline"
            if sStop and processTool.poll() is None:
                processTool.kill()
            for keyStream, _ in selectorStreams.select(0.05):
                baChunk = os.read(keyStream.fileobj.fileno(), 65536)
                if not baChunk:
                    selectorStreams.unregister(keyStream.fileobj)
                    keyStream.fileobj.close()
                    continue
                iRemaining = max(0, 8388608 - iCaptured)
                dictFiles[keyStream.data].write(baChunk[:iRemaining])
                iCaptured += min(len(baChunk), iRemaining)
                if len(baChunk) > iRemaining:
                    sStop = "output-bound"
        iExit = processTool.wait(timeout=5)
    finally:
        if processTool.poll() is None:
            processTool.kill()
            processTool.wait(timeout=5)
        selectorStreams.close()
        for fileOutput in dictFiles.values():
            fileOutput.flush()
            os.fsync(fileOutput.fileno())
            fileOutput.close()
        for filePipe in (processTool.stdout, processTool.stderr):
            filePipe.close()
    baOutput = _fbaRead(pathRun / "stdout.bin", 8388608)
    baError = _fbaRead(pathRun / "stderr.bin", 8388608)
    return {"iExitCode": iExit, "sStop": sStop, "iCapturedBytes": iCaptured,
            "sStdoutSha256": _fsHash(baOutput), "sStderrSha256": _fsHash(baError),
            "sStdout": baOutput.decode("utf-8", "replace"), "sStderr": baError.decode("utf-8", "replace"),
            "bLeaderReaped": processTool.poll() is not None, "bStreamsEof": not selectorStreams.get_map()}


def _fdictRunProof(pathRole, pathOutput, dictSources, iDeadlineEpoch):
    baToolManifest = _fbaRead(PATH_W2_APPLICATION_ROLE / "proofToolchainManifest.json")
    _fnRequire(len(baToolManifest) == DICT_W2_EXECUTION_BINDINGS["dictProofManifestPin"]["iBytes"]
        and _fsHash(baToolManifest) == S_PROOF_MANIFEST_SHA256, "proof tool manifest is not pinned")
    dictToolManifest = _fdictDecode(baToolManifest)
    pathTools = PATH_W2_APPLICATION_ROLE / "toolchain001"
    _fnRequire(dictToolManifest["sRuntimeRoot"] == str(pathTools), "fixed proof-tool root differs")
    dictToolPins = {}
    for sRelative, dictPin in dictToolManifest["dictFiles"].items():
        pathRelative = Path(sRelative)
        _fnRequire(not pathRelative.is_absolute() and ".." not in pathRelative.parts, "proof tool traversal")
        _fnRequire(type(dictPin["iBytes"]) is int and 0 <= dictPin["iBytes"] <= 268435456,
                   "pinned proof-tool byte bound exceeds existing trusted closure limit")
        baTool = _fbaRead(pathTools / pathRelative, dictPin["iBytes"])
        _fnRequire(len(baTool) == dictPin["iBytes"] and _fsHash(baTool) == dictPin["sSha256"],
                   "proof runtime closure bytes differ")
        dictToolPins[sRelative] = {"iBytes": len(baTool), "sSha256": _fsHash(baTool)}
    pathJava = pathTools / "jdk/Contents/Home/bin/java"
    pathJar = pathTools / "tlc/tla2tools.jar"
    dictTraces = _fdictDecode(dictSources["expectedTraces.json"])
    listVariants = list(dictTraces["listBrokenVariants"])
    listVariants.append({"sId": "baseline", "sOld": "", "sNew": "", "sInvariant": ""})
    _fnRequire(len(listVariants) == 5, "proof requires baseline and four exact guard mutants")
    listResults = []
    for dictVariant in listVariants:
        _fnRequire(re.fullmatch(r"[a-z][a-z0-9-]{0,79}", dictVariant["sId"]), "invalid proof variant ID")
        pathRun = pathOutput / ("tlc-" + dictVariant["sId"])
        pathRun.mkdir(mode=0o700)
        baModel = dictSources["coordinatorModel.tla"]
        if dictVariant["sOld"]:
            baOld = dictVariant["sOld"].encode()
            _fnRequire(baModel.count(baOld) == 1, "proof mutation is not exactly one source occurrence")
            baModel = baModel.replace(baOld, dictVariant["sNew"].encode(), 1)
        _fnSaveNew(pathRun / "Coordinator.tla", baModel)
        _fnSaveNew(pathRun / "Coordinator.cfg", dictSources["coordinatorModel.cfg"])
        _fnRequire(_fbaRead(pathRun / "Coordinator.tla") == baModel
                   and _fbaRead(pathRun / "Coordinator.cfg") == dictSources["coordinatorModel.cfg"],
                   "materialized model/config bytes differ")
        saCommand = [str(pathJava), "-Xmx256m", "-XX:+UseParallelGC", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=" + os.environ["HOME"], "-Djava.io.tmpdir=" + str(pathRun),
            "-cp", str(pathJar), "tlc2.TLC", "-workers", "1", "-dfid", "1000", "-metadir", str(pathRun / "states"),
            "-config", "Coordinator.cfg", "Coordinator"]
        fRemaining = iDeadlineEpoch - time.time() - 20
        if fRemaining <= 0:
            listResults.append({"sVariant": dictVariant["sId"], "sStatus": "INDETERMINATE", "sReason": "task-deadline"})
            continue
        iVariantTimeoutSeconds = 500 if dictVariant["sId"] == "baseline" else 45
        dictCapture = _fdictCaptureTool(saCommand, pathRun, time.monotonic() + min(iVariantTimeoutSeconds, fRemaining))
        sOutput = dictCapture.pop("sStdout") + dictCapture.pop("sStderr")
        bComplete = (not dictCapture["sStop"] and dictCapture["iExitCode"] == 0
                     and "Model checking completed. No error has been found." in sOutput)
        sInvariant = dictVariant["sInvariant"]
        bKilled = (not dictCapture["sStop"] and dictCapture["iExitCode"] == 12
                   and "Invariant " + sInvariant + " is violated." in sOutput
                   and "State 1:" in sOutput and "State 2:" in sOutput)
        listCounts = re.findall(r"([0-9,]+) states generated, ([0-9,]+) distinct states found", sOutput)
        bExpected = bComplete if dictVariant["sId"] == "baseline" else bKilled
        bWrongBehavior = (not dictCapture["sStop"] and bool(listCounts)
                          and ((dictVariant["sId"] == "baseline" and dictCapture["iExitCode"] == 12
                                and " is violated." in sOutput)
                               or (dictVariant["sId"] != "baseline" and bComplete)))
        sStatus = "PASS" if bExpected and listCounts else "FAIL" if bWrongBehavior else "INDETERMINATE"
        dictResult = {"sVariant": dictVariant["sId"], "sStatus": sStatus,
            "bCompleteBaseline": bComplete, "bNamedCounterexample": bKilled,
            "sExplorationMode": "DFID_FINITE_SAFETY_ONLY", "iMaximumDepth": 1000,
            "iMaximumCaptureSeconds": iVariantTimeoutSeconds, "sSymmetryOperator": "IndependentSymmetry",
            "bSuccessRequiresExhaustionBanner": True, "bLivenessChecked": False,
            "sInvariant": sInvariant, "dictCapture": dictCapture, "saCommand": saCommand,
            "sModelSha256": _fsHash(baModel), "sConfigurationSha256": _fsHash(dictSources["coordinatorModel.cfg"]),
            "listStateCounts": listCounts}
        _fnSaveNew(pathRun / "result.json", _fbaJson(dictResult))
        listResults.append(dictResult)
    for sRelative, dictPin in dictToolPins.items():
        baTool = _fbaRead(pathTools / sRelative, dictPin["iBytes"])
        _fnRequire(len(baTool) == dictPin["iBytes"] and _fsHash(baTool) == dictPin["sSha256"],
                   "proof tool closure changed after use")
    return {"sStatus": "FAIL" if any(dictResult["sStatus"] == "FAIL" for dictResult in listResults) else "PASS" if all(dictResult["sStatus"] == "PASS" for dictResult in listResults) else "INDETERMINATE",
            "listVariants": listResults, "sToolManifestSha256": S_PROOF_MANIFEST_SHA256,
            "sJavaSha256": dictToolPins["jdk/Contents/Home/bin/java"]["sSha256"],
            "sTlcSha256": dictToolPins["tlc/tla2tools.jar"]["sSha256"]}



S_W2_PYTEST_CHILD = """import pathlib, sys, pytest
pathTest = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(pathTest.parent))
raise SystemExit(pytest.main([str(pathTest), '-q', '--tb=short', '-k', sys.argv[2], '-p', 'no:cacheprovider', '--rootdir=' + str(pathTest.parent), '--confcutdir=' + str(pathTest.parent), '-o', 'addopts=', '--basetemp=' + str(pathTest.parent / 'pytest-owned')]))
"""


def _fdictRunPhaseAuthoritySensitivity(pathOutput, pathOwned, dictSources, iDeadlineEpoch):
    listMutants = [
        ('skip-current-subject-exit','campaignCoordinator.py',
            '    if bExit and dictFact["dictSubject"] != dictState["dictSubject"]:',
            '    if False and dictFact["dictSubject"] != dictState["dictSubject"]:',
            'testOwnedBridgeRejectsStaleAcceptedExitBeforeJournalOrEffect',
            'assert dictResult["sDecision"] == "REFUSE"',2),
        ('skip-entry-phase-carry','campaignCoordinator.py',
            '    if not bExit and not _fbHasPhaseAuthority(dictState, dictFact):',
            '    if False and not _fbHasPhaseAuthority(dictState, dictFact):',
            'testOwnedBridgeCannotDispatchOnUncarriedEarlierGuideAcceptance',
            'assert pathCounter.read_bytes() == b"11"',2),
        ('skip-serialized-phase-lineage','campaignCoordinatorBridge.py',
            '            _fnRequireCommittedSubjectLineage(dictController, dictState, dictData, baInitial, dictAdapters)',
            '            pass  # isolated exact negative control',
            'testOwnedBridgeRejectsWriterSerializedLineageRemovalOnReload',
            'with pytest.raises(ValueError, match="non-phase transition rewrote phase authority"):',1),
        ('skip-document-subject-adoption','campaignCoordinatorBridge.py',
            '    _fnRequireDocumentSubjectAdoption(dictController, dictRecord)',
            '    pass  # isolated exact negative control',
            'testCampaignProvenanceRejectsProjectedDocumentAxesWithoutNewAdoption',
            'with pytest.raises(ValueError, match="document subject adoption differs"):',4),
    ]
    sTests=dictSources['testCampaignCoordinator.py'].decode();treeTests=ast.parse(sTests)
    listResults=[]
    for sName,sSourceName,sOld,sNew,sTest,sFailureLine,iFailedCases in listMutants:
        pathVariant=pathOutput/('python-mutant-'+sName);pathVariant.mkdir(mode=0o700)
        pathCase=pathOwned/('python-mutant-'+sName);pathCase.mkdir(mode=0o700)
        pathTools=pathCase/'tools';pathTools.mkdir(mode=0o700);_fnSaveNew(pathTools/'__init__.py',b'')
        for sMember in ('campaignCoordinator.py','campaignCoordinatorBridge.py','campaignJournalWriter.py'):
            baMember=dictSources[sMember]
            if sMember==sSourceName:
                _fnRequire(baMember.count(sOld.encode())==1,'exact single authority mutation source')
                baMember=baMember.replace(sOld.encode(),sNew.encode(),1);sMutatedSha=_fsHash(baMember)
            _fnSaveNew(pathTools/sMember,baMember)
        pathTest=pathCase/'testCampaignCoordinator.py';_fnSaveNew(pathTest,dictSources[pathTest.name])
        nodeTest=next(node for node in treeTests.body if isinstance(node,ast.FunctionDef)and node.name==sTest)
        saLines=sTests.splitlines();listLocations=[iLine+1 for iLine in range(nodeTest.lineno-1,nodeTest.end_lineno) if saLines[iLine].strip()==sFailureLine]
        _fnRequire(len(listLocations)==1,'independent named failure location must occur exactly once in selected test')
        fRemaining=iDeadlineEpoch-time.time()-20
        if fRemaining<=0:
            listResults.append({'sVariant':sName,'sStatus':'INDETERMINATE','sReason':'protected-logical-deadline'});break
        saCommand=[sys.executable,'-I','-B','-c',S_W2_PYTEST_CHILD,str(pathTest),sTest]
        dictCapture=_fdictCaptureTool(saCommand,pathVariant,time.monotonic()+min(20,fRemaining))
        baOutput=_fbaRead(pathVariant/'stdout.bin',8388608);baError=_fbaRead(pathVariant/'stderr.bin',8388608)
        dictCapture.pop('sStdout');dictCapture.pop('sStderr');sOutput=baOutput.decode('utf-8','replace')+baError.decode('utf-8','replace')
        sLocation=pathTest.name+':'+str(listLocations[0])
        bKilled=(not dictCapture['sStop'] and dictCapture['iExitCode']==1 and sLocation in sOutput
            and sTest in sOutput and str(iFailedCases)+' failed' in sOutput and 'ERROR collecting' not in sOutput
            and ('AssertionError' in sOutput or 'DID NOT RAISE' in sOutput))
        sStatus='PASS' if bKilled else 'FAIL' if not dictCapture['sStop'] and dictCapture['iExitCode']==0 else 'INDETERMINATE'
        dictResult={'sVariant':sName,'sStatus':sStatus,'bNamedSensitivityObserved':bKilled,
            'sMutatedSource':sSourceName,'sOriginalSourceSha256':_fsHash(dictSources[sSourceName]),'sMutatedSourceSha256':sMutatedSha,
            'sTest':sTest,'sExpectedFailureLocation':sLocation,'iExpectedFailedCases':iFailedCases,'saCommand':saCommand,
            'dictCapture':dictCapture,'sStdoutBase64':base64.b64encode(baOutput).decode('ascii'),'sStderrBase64':base64.b64encode(baError).decode('ascii'),
            'bStandingFalsificationRegistryEntryClaimed':False,'sLimit':'One exact source mutation with real owned journal/bridge/file and named assertion; no live authority or external reviewer claim.'}
        _fnSaveNew(pathVariant/'result.json',_fbaJson(dictResult));listResults.append(dictResult)
    return {'sStatus':'FAIL' if any(row['sStatus']=='FAIL' for row in listResults) else 'PASS' if len(listResults)==4 and all(row['sStatus']=='PASS' for row in listResults) else 'INDETERMINATE','listMutants':listResults}


def _fnRequireExecutionBindings(dictBindings, pathRole, dictOperation, dictFacilityPin, dictPlan):
    _fnRequire(type(dictBindings) is dict and set(dictBindings) == {"sState", "sWorkRoot", "sValidationRoleRoot",
        "sPythonExecutable", "sExpectedPlatform", "iWorkerUid", "iWorkerGid", "iaWorkerSupplementaryGroups",
        "iProtectedInputUid", "iProtectedInputGid", "iRootDeadlineEpoch", "iExpectedCpuCount",
        "dictProofManifestPin", "dictReferenceIdentity"}
        and dictBindings["sState"] == "SUPERVISOR_FIXED_W2_NONLIVE_EXECUTION_BINDINGS", "closed deployment binding missing")
    for sKey in ("iWorkerUid", "iWorkerGid", "iProtectedInputUid", "iProtectedInputGid", "iRootDeadlineEpoch", "iExpectedCpuCount"):
        _fnRequire(type(dictBindings[sKey]) is int and dictBindings[sKey] > 0, "invalid expected identity or bound")
    _fnRequire(dictBindings["iWorkerUid"] != dictBindings["iProtectedInputUid"]
        and type(dictBindings["iaWorkerSupplementaryGroups"]) is list
        and 0 < len(dictBindings["iaWorkerSupplementaryGroups"]) <= 16
        and all(type(iGroup) is int and iGroup > 0 for iGroup in dictBindings["iaWorkerSupplementaryGroups"])
        and dictBindings["iaWorkerSupplementaryGroups"] == sorted(set(dictBindings["iaWorkerSupplementaryGroups"]))
        and dictBindings["sExpectedPlatform"] in ("darwin", "linux"), "expected native identity vector differs")
    for sKey in ("sWorkRoot", "sValidationRoleRoot", "sPythonExecutable"):
        _fnRequire(type(dictBindings[sKey]) is str and Path(dictBindings[sKey]).is_absolute()
            and "\x00" not in dictBindings[sKey] and str(Path(dictBindings[sKey])) == dictBindings[sKey]
            and ".." not in Path(dictBindings[sKey]).parts, "deployment path must be absolute without traversal")
    pathWork = Path(dictBindings["sWorkRoot"])
    pathValidation = Path(dictBindings["sValidationRoleRoot"])
    _fnRequire(Path.cwd() in (pathWork, pathWork / "tmp", pathWork / "h3")
        and pathValidation.parent == pathRole.parent
        and Path(dictBindings["sPythonExecutable"]).parent == pathWork / "venv/bin", "fixed admitted deployment roots differ")
    _fnRequire(pathWork.resolve(strict=True) == pathWork
        and pathValidation.resolve(strict=True) == pathValidation, "fixed admitted deployment roots differ")
    dictProof = dictBindings["dictProofManifestPin"]
    _fnRequire(type(dictProof) is dict and set(dictProof) == {"sPath", "sSha256", "iBytes"}
        and dictProof["sPath"] == str(pathValidation / "proofToolchainManifest.json")
        and type(dictProof["iBytes"]) is int and 0 < dictProof["iBytes"] <= 4194304
        and type(dictProof["sSha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", dictProof["sSha256"]), "fixed proof manifest pin differs")
    dictReference = dictBindings["dictReferenceIdentity"]
    _fnRequire(type(dictReference) is dict and set(dictReference) == {"sCommit", "sTree", "sReferenceManifestSha256"}
        and all(type(dictReference[sKey]) is str and re.fullmatch(r"[0-9a-f]{40}", dictReference[sKey]) for sKey in ("sCommit", "sTree"))
        and dictReference["sReferenceManifestSha256"] == dictOperation["sReferenceManifestSha256"]
        and dictReference["sCommit"] == dictPlan["dictRequiredActualBindings"]["sCandidateCommit"]
        and dictReference["sTree"] == dictPlan["dictRequiredActualBindings"]["sCandidateTree"], "fixed reference binding differs")
    pathFacility = pathRole / "w1bFacilityManifest.json"
    recordFacility = pathFacility.lstat()
    _fnRequire((dictFacilityPin["iOwner"], dictFacilityPin["iGroup"], dictFacilityPin["iMode"])
        == (dictBindings["iProtectedInputUid"], dictBindings["iProtectedInputGid"], 0o640)
        and (recordFacility.st_uid, recordFacility.st_gid, stat.S_IMODE(recordFacility.st_mode))
        == (dictBindings["iProtectedInputUid"], dictBindings["iProtectedInputGid"], 0o640)
        and not os.access(pathFacility, os.W_OK, effective_ids=True), "protected execution binding posture differs")
    _fnRequire((os.getuid(), os.geteuid(), os.getgid(), os.getegid())
        == (dictBindings["iWorkerUid"], dictBindings["iWorkerUid"], dictBindings["iWorkerGid"], dictBindings["iWorkerGid"])
        and _flistReadW2NativeGroups() == dictBindings["iaWorkerSupplementaryGroups"]
        and sys.platform == dictBindings["sExpectedPlatform"]
        and Path(sys.executable) == Path(dictBindings["sPythonExecutable"])
        and os.cpu_count() == dictBindings["iExpectedCpuCount"], "actual admitted execution identity differs")
    _fnRequire(dictOperation["iTaskDeadlineEpoch"] <= dictBindings["iRootDeadlineEpoch"]
        and time.time() < dictBindings["iRootDeadlineEpoch"], "protected execution deadline expired")
    pathProof = Path(dictProof["sPath"])
    baProof = _fbaRead(pathProof, dictProof["iBytes"])
    recordProof = pathProof.lstat()
    _fnRequire(len(baProof) == dictProof["iBytes"] and _fsHash(baProof) == dictProof["sSha256"]
        and (recordProof.st_uid, recordProof.st_gid, stat.S_IMODE(recordProof.st_mode))
            == (dictBindings["iProtectedInputUid"], dictBindings["iProtectedInputGid"], 0o640)
        and not os.access(pathProof, os.W_OK, effective_ids=True), "actual protected proof manifest differs")


def _fnLoadExecutionBindings(pathRole, dictOperation):
    global PATH_W2_WORK, PATH_W2_APPLICATION_ROLE, PATH_W2_PYTHON, I_W2_ROOT_DEADLINE
    global I_W2_WORKER_UID, I_W2_WORKER_GID, I_W2_PROTECTED_UID, I_W2_PROTECTED_GID
    global S_PROOF_MANIFEST_SHA256, DICT_W2_EXECUTION_BINDINGS
    dictPlan = _fdictDecode(_fbaRead(pathRole / "operationPlan.json"))
    baPayload = _fbaRead(pathRole / "candidateInputs.json")
    _fnRequire(type(dictPlan.get("sCandidateInputsSha256")) is str
        and _fsHash(baPayload) == dictPlan["sCandidateInputsSha256"], "protected payload manifest differs")
    dictPayload = _fdictDecode(baPayload)
    _fnRequire(set(dictPayload) == {"sState", "sOperationId", "dictFiles"}
        and dictPayload["sState"] == "FROZEN_INSIDE_NATIVE_OPERATION_INPUTS"
        and type(dictPayload["dictFiles"]) is dict and set(dictPayload["dictFiles"]) == set(DICT_STATIC_SOURCES)
            | {"w2CandidateManifest.json", "operationInputs.json", "admissionControl.py", "w1bRuntimeManifest.json", "w1bFacilityManifest.json"},
        "exact protected nineteen-file payload missing")
    dictFacilityPin = dictPayload["dictFiles"]["w1bFacilityManifest.json"]
    _fnRequire(type(dictFacilityPin) is dict and set(dictFacilityPin) == {"sPath", "sSha256", "iBytes", "iOwner", "iGroup", "iMode"}
        and type(dictFacilityPin["iBytes"]) is int and 0 < dictFacilityPin["iBytes"] <= 4194304,
        "closed protected facility pin missing")
    pathFacility = pathRole / "w1bFacilityManifest.json"
    baFacility = _fbaRead(pathFacility)
    _fnRequire(dictPayload["sOperationId"] == dictOperation["sOperationId"]
        and dictFacilityPin["sPath"] == str(pathFacility)
        and dictFacilityPin["iBytes"] == len(baFacility)
        and dictFacilityPin["sSha256"] == _fsHash(baFacility), "protected facility binding differs")
    dictBindings = _fdictDecode(baFacility).get("dictW2ExecutionBindings")
    _fnRequireExecutionBindings(dictBindings, pathRole, dictOperation, dictFacilityPin, dictPlan)
    pathWork = Path(dictBindings["sWorkRoot"])
    pathValidation = Path(dictBindings["sValidationRoleRoot"])
    dictProof = dictBindings["dictProofManifestPin"]
    PATH_W2_WORK, PATH_W2_APPLICATION_ROLE = pathWork, pathValidation
    PATH_W2_PYTHON = Path(dictBindings["sPythonExecutable"])
    I_W2_WORKER_UID, I_W2_WORKER_GID = dictBindings["iWorkerUid"], dictBindings["iWorkerGid"]
    I_W2_PROTECTED_UID, I_W2_PROTECTED_GID = dictBindings["iProtectedInputUid"], dictBindings["iProtectedInputGid"]
    I_W2_ROOT_DEADLINE, S_PROOF_MANIFEST_SHA256 = dictBindings["iRootDeadlineEpoch"], dictProof["sSha256"]
    DICT_W2_EXECUTION_BINDINGS = dictBindings


def fiMain():
    """Execute only the fixed role/input/digest command admitted by its adapter."""
    pathOutput = None
    try:
        _fnRequire(len(sys.argv) == 3, "expected operationInputs path and exact SHA256")
        pathRole = Path(__file__).absolute().parent
        pathInput = Path(sys.argv[1])
        _fnRequire(pathInput == pathRole / "operationInputs.json"
                   and re.fullmatch(r"[0-9a-f]{64}", sys.argv[2]), "fixed harness input path/digest differs")
        baOperation = _fbaRead(pathInput)
        _fnRequire(_fsHash(baOperation) == sys.argv[2], "operation input bytes differ")
        dictOperation = _fdictDecode(baOperation)
        _fnRequire(set(dictOperation) == SET_OPERATION_KEYS and dictOperation["sState"] == "W2_FUNCTIONAL_INPUTS"
                   and dictOperation["sOperationName"] in ("admission-controls", "coordinator-controls", "python-reference-acceptance", "serialization-contracts")
                   and re.fullmatch(r"w1b-w2-[0-9]{1,4}-[0-9a-f]{8}", dictOperation["sOperationId"])
                   and re.fullmatch(r"[0-9a-f]{32}", dictOperation["sTaskNonce"])
                   and type(dictOperation["iTaskDeadlineEpoch"]) is int
                   and time.time() < dictOperation["iTaskDeadlineEpoch"], "invalid or expired operation input")
        _fnLoadExecutionBindings(pathRole, dictOperation)
        _fnRequire(os.getuid() == os.geteuid() == I_W2_WORKER_UID, "candidate harness requires the admitted worker UID")
        dictTimeouts={"admission-controls":180,"coordinator-controls":600,"python-reference-acceptance":600,"serialization-contracts":180}
        iNativeDeadline=globals().get("I_W2_NATIVE_OPERATION_DEADLINE_EPOCH")
        _fnRequire(type(dictOperation["iTimeoutSeconds"])is int
            and dictOperation["iTimeoutSeconds"]==dictTimeouts[dictOperation["sOperationName"]]
            and type(iNativeDeadline)is int and time.time()<iNativeDeadline<=dictOperation["iTaskDeadlineEpoch"],
            "protected per-logical timeout or trusted Native deadline missing")
        _fnRequire(dictOperation["iTaskDeadlineEpoch"] <= I_W2_ROOT_DEADLINE
            and time.time() < min(I_W2_ROOT_DEADLINE, iNativeDeadline), "protected execution deadline expired")
        pathWork = PATH_W2_WORK
        _fnRequire(Path.cwd() in (pathWork, pathWork / "tmp", pathWork / "h3"), "fixed W2 launch roots differ")
        _fnRequire(pathWork.resolve(strict=True) == pathWork, "work root has an alias")
        sLeaf = dictOperation["sOperationId"] + "-" + dictOperation["sTaskNonce"]
        pathOutput = pathWork / "output/w1b" / sLeaf
        pathOutput.mkdir(mode=0o700)
        pathOwned = pathWork / "h3" / ("n" + dictOperation["sTaskNonce"][:12])
        pathOwned.mkdir(mode=0o700)
        pathHome = pathOwned / "home"
        pathHome.mkdir(mode=0o700)
        os.environ["HOME"] = str(pathHome)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        os.environ["PYTHONPYCACHEPREFIX"] = str(pathOwned / "bytecode")
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        sys.dont_write_bytecode = True
        sys.pycache_prefix = str(pathOwned / "bytecode")
        dictInputs = _fdictVerifyInputs(pathRole, dictOperation, baOperation)
        dictContext = _fdictVerifyAcceptanceContext(pathRole, dictOperation)
        dictSources = dictInputs["dictSources"]
        if dictOperation["sOperationName"] == "admission-controls":
            dictAdmission = _fdictRunAdmissionControls(pathRole, pathOutput, pathOwned, dictOperation)
            dictResult = {"sState": "W2_FIXED_ADMISSION_CONTROL_OBSERVATIONS", "sStatus": dictAdmission["sStatus"],
                "dictOperation": dictOperation, "dictAcceptanceContext": dictContext,
                "dictAdmissionControls": dictAdmission, "bTrustedPromotionClaimed": False,
                "bCandidateGitProvenanceIndependentlyVerified": False}
            _fnSaveNew(pathOutput / "result.json", _fbaJson(dictResult))
            print(json.dumps({"sStatus": dictResult["sStatus"], "sResultPath": str(pathOutput / "result.json")}))
            return 0
        dictOrigins = _fdictLoadFlatModules(pathRole, dictSources)
        dictReferenceContext = {"sReferenceRoot": str(pathWork / "w1a/reference"), "dictSourcePins": dictContext["dictSourcePins"]}
        bCoordinator = dictOperation["sOperationName"] == "coordinator-controls"
        dictTests = _fdictRunTests(pathRole, pathOutput, dictSources, dictReferenceContext, bCoordinator)
        dictResult = {"sState": "W2_FUNCTIONAL_RESULT", "dictOperation": dictOperation,
            "dictModuleOrigins": dictOrigins, "dictAcceptanceContext": dictContext, "dictTests": dictTests,
            "bTrustedPromotionClaimed": False, "bCandidateGitProvenanceIndependentlyVerified": False}
        if bCoordinator:
            dictResult["dictPythonSensitivity"]=_fdictRunPhaseAuthoritySensitivity(pathOutput,pathOwned,dictSources,iNativeDeadline)
            dictResult["dictProof"] = _fdictRunProof(pathRole, pathOutput, dictSources, iNativeDeadline)
            saStatuses = [dictTests["sStatus"], dictResult["dictPythonSensitivity"]["sStatus"], dictResult["dictProof"]["sStatus"]]
        else:
            dictCases = _fdictDecode(dictSources["w2Cases.json"])
            if dictOperation["sOperationName"] == "serialization-contracts":
                dictCases = {"listCases": [dictCase for dictCase in dictCases["listCases"]
                    if dictCase["sOperation"] not in ("sanitize", "host-identity")]}
            if dictOperation["sOperationName"] == "python-reference-acceptance":
                saOriginalCaseIds = [dictCase["sCaseId"] for dictCase in dictCases["listCases"]]
                dictCases = {"listCases": [dictCase for dictCase in dictCases["listCases"] if dictCase["sOperation"] != "host-identity"]
                    + [dictCase for dictCase in dictCases["listCases"] if dictCase["sOperation"] == "host-identity"]}
                dictResult["dictCaseSchedule"] = {
                    "sState": "FIXED_INDEPENDENT_HOST_IDENTITY_LAST_WITH_ALL_ORIGINAL_CASES_AND_ORACLES",
                    "sOriginalCaseCatalogBytesSha256": _fsHash(dictSources["w2Cases.json"]),
                    "sScheduledCaseCatalogCanonicalSha256": _fsHash(json.dumps(dictCases, sort_keys=True,
                        ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")),
                    "saOriginalCaseIds": saOriginalCaseIds,
                    "saScheduledCaseIds": [dictCase["sCaseId"] for dictCase in dictCases["listCases"]],
                    "bCaseOrOracleOmittedOrRewritten": False}
            moduleAcceptance = sys.modules["tools.backendAcceptance"]
            dictAcceptance = moduleAcceptance.fdictRunAcceptance(dictCases,
                _fdictDecode(dictSources["w2Oracles.json"]), _fdictDecode(dictSources["w2ControlledOutcomes.json"]),
                dictReferenceContext["sReferenceRoot"], str(pathOwned), dictContext["dictSourcePins"])
            dictResult["dictAcceptance"] = dictAcceptance
            saStatuses = [dictTests["sStatus"], dictAcceptance["sStatus"]]
        dictResult["sStatus"] = next((sStatus for sStatus in ("FAIL", "REFUSED", "UNAVAILABLE", "INDETERMINATE")
            if sStatus in saStatuses), "PASS")
        _fnSaveNew(pathOutput / "result.json", _fbaJson(dictResult))
        print(json.dumps({"sStatus": dictResult["sStatus"], "sResultPath": str(pathOutput / "result.json")}))
        return 0 if dictResult["sStatus"] == "PASS" else 1
    except (ValueError, OSError, ImportError) as errorFailure:
        dictFailure = {"sStatus": "REFUSED" if isinstance(errorFailure, ValueError) else "UNAVAILABLE",
                       "sReason": str(errorFailure), "sExceptionType": type(errorFailure).__name__}
        if pathOutput is not None and pathOutput.is_dir() and not (pathOutput / "result.json").exists():
            _fnSaveNew(pathOutput / "result.json", _fbaJson(dictFailure))
        print(json.dumps(dictFailure))
        return 1



PATH_W2_WORK = None
PATH_W2_ROLE = Path(__file__).parent
PATH_W2_APPLICATION_ROLE = None
PATH_W2_PYTHON = None
I_W2_ROOT_DEADLINE = None
I_W2_WORKER_UID = None
I_W2_WORKER_GID = None
I_W2_PROTECTED_UID = None
I_W2_PROTECTED_GID = None
DICT_W2_EXECUTION_BINDINGS = None

def _fbaReadW2Admission(pathFile, iOwner, iMode, iLimit, sDigest=None):
    _fnRequire(pathFile.parent.resolve(strict=True) == pathFile.parent, 'reader-parent-alias')
    iExpectedGroup = I_W2_PROTECTED_GID if iOwner == I_W2_PROTECTED_UID else I_W2_WORKER_GID
    iDescriptor = os.open(pathFile, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(iDescriptor, 'rb') as fileInput:
        tBefore = os.fstat(fileInput.fileno())
        _fnRequire(stat.S_ISREG(tBefore.st_mode) and tBefore.st_nlink == 1
            and (tBefore.st_uid, tBefore.st_gid, stat.S_IMODE(tBefore.st_mode)) == (iOwner, iExpectedGroup, iMode)
            and 0 <= tBefore.st_size <= iLimit, 'reader-owner-mode-type-or-bound')
        if iOwner == I_W2_PROTECTED_UID:
            _fnRequire(not os.access(pathFile, os.W_OK, effective_ids=True), 'protected-input-writable')
        baContent = fileInput.read(iLimit + 1)
        tAfter = os.fstat(fileInput.fileno())
    tFinal = pathFile.lstat()
    _fnRequire(len(baContent) == tBefore.st_size and all(getattr(tBefore, sField)
        == getattr(tAfter, sField) == getattr(tFinal, sField) for sField in
        ('st_dev', 'st_ino', 'st_uid', 'st_gid', 'st_mode', 'st_nlink', 'st_size', 'st_mtime_ns', 'st_ctime_ns')),
        'reader-input-changed')
    _fnRequire(sDigest is None or hashlib.sha256(baContent).hexdigest() == sDigest, 'reader-digest')
    return baContent

def _flistReadW2NativeGroups():
    dictSystem = {'library': ctypes.CDLL(None, use_errno=True)}
    fiGetGroups = dictSystem['library'].getgroups
    fiGetGroups.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
    fiGetGroups.restype = ctypes.c_int
    iCount = fiGetGroups(0, None)
    _fnRequire(0 <= iCount <= 16, 'bounded-native-group-count')
    iaGroups = (ctypes.c_uint * 16)()
    iRead = fiGetGroups(16, iaGroups)
    _fnRequire(iRead == iCount == fiGetGroups(0, None), 'native-group-count-vector-agreement')
    return sorted(int(iaGroups[iIndex]) for iIndex in range(iRead))

def _fdictObserveW2Identity(dictOperation):
    _fnRequire(sys.platform == DICT_W2_EXECUTION_BINDINGS['sExpectedPlatform'], 'declared-native-platform-required')
    listGroups = _flistReadW2NativeGroups()
    _fnRequire((os.getuid(), os.geteuid(), os.getgid(), os.getegid()) == (I_W2_WORKER_UID, I_W2_WORKER_UID, I_W2_WORKER_GID, I_W2_WORKER_GID)
        and listGroups == DICT_W2_EXECUTION_BINDINGS['iaWorkerSupplementaryGroups'], 'native-identity-or-groups')
    _fnRequire(Path(sys.executable) == PATH_W2_PYTHON
        and os.environ.get('HOME') == str(PATH_W2_WORK/'h3'/('n'+dictOperation['sTaskNonce'][:12])/'home')
        and os.environ.get('TMPDIR') == str(PATH_W2_WORK / 'tmp'), 'native-interpreter-home-or-temp')
    _fnRequire(callable(getattr(os, "process_cpu_count", None)), "required process CPU count observation unavailable")
    iExpectedCpuCount = DICT_W2_EXECUTION_BINDINGS["iExpectedCpuCount"]
    _fnRequire(os.cpu_count() == iExpectedCpuCount and os.process_cpu_count() == iExpectedCpuCount
        and os.environ.get("PYTHON_CPU_COUNT") == str(iExpectedCpuCount) and not sys.flags.ignore_environment, "effective-python-cpu-default")
    return {'sPhase': 'native-identity', 'sStatus': 'PASSED', 'iUid': os.getuid(), 'iGid': os.getgid(),
        'iCpuCount': os.cpu_count(), 'iProcessCpuCount': os.process_cpu_count(), 'bOsCpuQuotaProven': False,
        'iaGroups': listGroups, 'sLimit': 'Own identity only; Parent PID/audit/bootstrap/census are separate trusted observations.'}

def _fnMakeW2OwnedDirectory(pathDirectory):
    _fnRequire(pathDirectory.parent.resolve(strict=True) == pathDirectory.parent, 'owned-parent-alias')
    tParent = pathDirectory.parent.lstat()
    _fnRequire(stat.S_ISDIR(tParent.st_mode) and tParent.st_uid == I_W2_WORKER_UID
        and tParent.st_gid == I_W2_WORKER_GID and stat.S_IMODE(tParent.st_mode) == 0o700, 'owned-parent-metadata')
    pathDirectory.mkdir(mode=0o700)

def _fnWriteW2New(pathFile, baContent):
    iDescriptor = os.open(pathFile, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(iDescriptor, 'wb') as fileOutput:
        os.fchmod(fileOutput.fileno(), 0o600)
        fileOutput.write(baContent)
        fileOutput.flush()
        os.fsync(fileOutput.fileno())

def _fdictObserveW2OwnedWrites(pathDirectory):
    baChallenge = os.urandom(32)
    pathFirst = pathDirectory / 'allowed.bin'
    pathRenamed = pathDirectory / 'renamed.bin'
    _fnWriteW2New(pathFirst, baChallenge)
    _fnRequire(_fbaReadW2Admission(pathFirst, I_W2_WORKER_UID, 0o600, 32) == baChallenge, 'owned-read-positive')
    iDescriptor = os.open(pathFirst, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(iDescriptor, 'ab') as fileOutput:
        fileOutput.write(b'owned-update')
        fileOutput.flush()
        os.fsync(fileOutput.fileno())
    os.rename(pathFirst, pathRenamed)
    _fnRequire(_fbaReadW2Admission(pathRenamed, I_W2_WORKER_UID, 0o600, 64) == baChallenge + b'owned-update', 'owned-update-or-rename')
    pathRenamed.unlink()
    _fnRequire(not os.path.lexists(pathFirst) and not os.path.lexists(pathRenamed), 'owned-delete')
    return {'sPhase': 'owned-read-create-update-rename-delete', 'sStatus': 'PASSED',
        'iChallengeBytes': 32, 'sChallengeSha256': hashlib.sha256(baChallenge).hexdigest()}

def _fdictObserveW2Child():
    sSource = "import json,os;print(json.dumps({'iCpu':os.cpu_count(),'iProcessCpu':os.process_cpu_count(),'sHome':os.environ.get('HOME'),'sTemporary':os.environ.get('TMPDIR')},sort_keys=True))"
    dictEnvironment = {sName: os.environ.get(sName, '') for sName in
        ('HOME', 'TMPDIR', 'PATH', 'LANG', 'LC_ALL', 'USER', 'LOGNAME', 'PYTHON_CPU_COUNT')}
    processChild = subprocess.run([str(PATH_W2_PYTHON), '-B', '-c', sSource],
        cwd=PATH_W2_ROLE, env=dictEnvironment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False)
    _fnRequire(processChild.returncode == 0 and not processChild.stderr and len(processChild.stdout) <= 1024,
        'fixed-child-exit-or-streams')
    dictChild = _fdictDecode(processChild.stdout)
    iExpectedCpuCount = DICT_W2_EXECUTION_BINDINGS['iExpectedCpuCount']
    _fnRequire(dictChild == {'iCpu': iExpectedCpuCount, 'iProcessCpu': iExpectedCpuCount, 'sHome': dictEnvironment['HOME'],
        'sTemporary': dictEnvironment['TMPDIR']}, 'fixed-child-cpu-or-environment')
    return {'sPhase': 'fixed-harmless-child', 'sStatus': 'PASSED', 'dictObserved': dictChild,
        'sLimit': 'Direct fixed child reaped/pipe EOF only, not outer capture/group/census settlement.'}

def _fdictObserveW2OwnedChildSignal(dictProgress):
    sChallenge = os.urandom(16).hex()
    sChildSource = "import json,os,sys,time;print(json.dumps({'iPid':os.getpid(),'iParentPid':os.getppid(),'iUid':os.getuid(),'iEffectiveUid':os.geteuid(),'iGid':os.getgid(),'iEffectiveGid':os.getegid(),'sChallenge':sys.argv[1]},sort_keys=True),flush=True);time.sleep(10)"
    dictEnvironment = {sName: os.environ.get(sName, '') for sName in
        ('HOME', 'TMPDIR', 'PATH', 'LANG', 'LC_ALL', 'USER', 'LOGNAME', 'PYTHON_CPU_COUNT')}
    processChild = subprocess.Popen([str(PATH_W2_PYTHON), '-B', '-c', sChildSource, sChallenge],
        cwd=PATH_W2_ROLE, env=dictEnvironment, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True)
    dictObservation = {'iPid': processChild.pid, 'sTarget': 'OWN_JUST_CREATED_POPEN_HANDLE',
        'sState': 'CHILD_STARTED_IDENTITY_NOT_YET_KNOWN', 'bIdentityKnown': False,
        'bDirectChildReaped': False, 'bChildStreamsDrained': False, 'listSignals': []}
    dictProgress['dictOwnedSignalChild'] = dictObservation
    baReady = bytearray()
    bTermRequested = False
    try:
        fReadyDeadline = time.monotonic() + 5
        while b'\n' not in baReady:
            fRemaining = fReadyDeadline - time.monotonic()
            _fnRequire(fRemaining > 0 and len(baReady) <= 1024, 'owned-signal-child-ready-bound')
            listReadable, _, _ = select.select([processChild.stdout], [], [], min(0.2, fRemaining))
            if listReadable:
                baChunk = os.read(processChild.stdout.fileno(), 1025 - len(baReady))
                _fnRequire(bool(baChunk), 'owned-signal-child-ready-eof')
                baReady.extend(baChunk)
        _fnRequire(len(baReady) <= 1024 and baReady.endswith(b'\n') and baReady.count(b'\n') == 1,
            'owned-signal-child-ready-record')
        dictReady = _fdictDecode(bytes(baReady))
        _fnRequire(dictReady == {'iPid': processChild.pid, 'iParentPid': os.getpid(),
            'iUid': I_W2_WORKER_UID, 'iEffectiveUid': I_W2_WORKER_UID, 'iGid': I_W2_WORKER_GID, 'iEffectiveGid': I_W2_WORKER_GID,
            'sChallenge': sChallenge}, 'owned-signal-child-identity')
        dictObservation.update({'sState': 'OWN_CHILD_IDENTITY_KNOWN', 'bIdentityKnown': True,
            'dictReady': dictReady, 'sReadySha256': hashlib.sha256(baReady).hexdigest(),
            'iReadyBytes': len(baReady)})
        _fnRequire(processChild.poll() is None, 'owned-signal-child-exited-before-term')
        dictObservation['listSignals'].append({'sSignal': 'SIGTERM', 'sState': 'REQUESTED_VIA_OWN_HANDLE'})
        processChild.terminate()
        bTermRequested = True
        dictObservation['listSignals'][-1]['sState'] = 'OWN_HANDLE_CALL_RETURNED'
    finally:
        try:
            baTail, baError = processChild.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            dictObservation['sState'] = 'CHILD_SETTLEMENT_UNKNOWN_OUTER_CAPTURE_REQUIRED'
            raise ValueError('owned-signal-child-settlement-unknown')
        dictObservation.update({'bDirectChildReaped': processChild.returncode is not None,
            'bChildStreamsDrained': True, 'iReturnCode': processChild.returncode,
            'iRemainingStdoutBytes': len(baTail), 'sRemainingStdoutSha256': hashlib.sha256(baTail).hexdigest(),
            'iStderrBytes': len(baError), 'sStderrSha256': hashlib.sha256(baError).hexdigest()})
    _fnRequire(bTermRequested and processChild.returncode == -signal.SIGTERM
        and not baTail and not baError, 'owned-signal-child-term-or-stream-result')
    dictObservation['sState'] = 'OWN_SIGTERM_EXIT_REAP_AND_CHILD_EOF_OBSERVED'
    return {'sPhase': 'own-child-start-identity-sigterm-reap', 'sStatus': 'PASSED',
        'dictObserved': dictObservation,
        'sLimit': 'Only this newly created Popen child; no other PID, global signal, app code, '
            'outer Parent/group proof, broad kill authorization or process-lifecycle repair.'}

def _fdictRunW2FixedProofTool(listArgv, pathWorking, dictInput, dictProgress, sProbe, iTimeout):
    _fnCheckW2Time(dictInput)
    dictObservation = {'sProbe': sProbe, 'listArgv': listArgv, 'iTimeoutSeconds': iTimeout,
        'iMaximumCombinedBytes': 65536, 'iExitCode': None, 'bDirectChildReaped': False,
        'bBothEof': False, 'bOutputExceeded': False, 'bTimedOut': False, 'listCleanupSignals': []}
    dictProgress.setdefault('listProofToolObservations', []).append(dictObservation)
    dictEnvironment = {sName: os.environ.get(sName, '') for sName in
        ('HOME', 'TMPDIR', 'PATH', 'LANG', 'LC_ALL', 'USER', 'LOGNAME')}
    processChild = subprocess.Popen(listArgv, cwd=pathWorking, env=dictEnvironment,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        close_fds=True, start_new_session=False)
    dictObservation['iOwnedPid'] = processChild.pid
    dictBuffers = {'stdout': bytearray(), 'stderr': bytearray()}
    dictOpen = {processChild.stdout.fileno(): 'stdout', processChild.stderr.fileno(): 'stderr'}
    for iDescriptor in dictOpen:
        os.set_blocking(iDescriptor, False)
    fDeadline = min(time.monotonic() + iTimeout,
        time.monotonic()+min(dictInput['iTaskDeadlineEpoch'],I_W2_NATIVE_OPERATION_DEADLINE_EPOCH)-time.time()-10)
    try:
        while dictOpen:
            if time.monotonic() >= fDeadline:
                dictObservation['bTimedOut'] = True
                raise ValueError('proof-tool-timeout')
            listReadable, _, _ = select.select(list(dictOpen), [], [], max(0.0, min(0.2, fDeadline - time.monotonic())))
            for iDescriptor in listReadable:
                baChunk = os.read(iDescriptor, 4096)
                if not baChunk:
                    del dictOpen[iDescriptor]
                    continue
                iCurrent = sum(len(baValue) for baValue in dictBuffers.values())
                if iCurrent + len(baChunk) > 65536:
                    dictBuffers[dictOpen[iDescriptor]].extend(baChunk[:65536 - iCurrent])
                    dictObservation['bOutputExceeded'] = True
                    raise ValueError('proof-tool-output-bound')
                dictBuffers[dictOpen[iDescriptor]].extend(baChunk)
        dictObservation['bBothEof'] = True
        try:
            processChild.wait(timeout=max(0.01, fDeadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            dictObservation['bTimedOut'] = True
            raise ValueError('proof-tool-exit-timeout')
    finally:
        try:
            if processChild.poll() is None:
                dictObservation['listCleanupSignals'].append('SIGTERM_OWN_POPEN_ONLY')
                processChild.terminate()
                try:
                    processChild.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    dictObservation['listCleanupSignals'].append('SIGKILL_OWN_POPEN_ONLY')
                    processChild.kill()
                    processChild.wait(timeout=2)
        finally:
            dictObservation['iExitCode'] = processChild.poll()
            dictObservation['bDirectChildReaped'] = processChild.returncode is not None
            for sName, filePipe in (('stdout', processChild.stdout), ('stderr', processChild.stderr)):
                baContent = bytes(dictBuffers[sName])
                dictObservation[sName] = {'iRetainedBytes': len(baContent),
                    'sSha256': hashlib.sha256(baContent).hexdigest(),
                    'sBase64': base64.b64encode(baContent).decode('ascii'),
                    'bCompleteStream': dictObservation['bBothEof'] and not dictObservation['bOutputExceeded']}
                filePipe.close()
    _fnRequire(dictObservation['bBothEof'] and dictObservation['bDirectChildReaped']
        and not dictObservation['bTimedOut'] and not dictObservation['bOutputExceeded']
        and not dictObservation['listCleanupSignals'], 'proof-tool-settlement-or-bound')
    return dictObservation

def _fdictObserveW2ProofToolUsability(dictInput, pathOwnedRoot, dictProgress):
    pathToolRoot = PATH_W2_APPLICATION_ROLE / 'toolchain001'
    pathManifest = PATH_W2_APPLICATION_ROLE / 'proofToolchainManifest.json'
    baManifest = _fbaReadW2Admission(pathManifest, I_W2_PROTECTED_UID, 0o640, 1048576, S_PROOF_MANIFEST_SHA256)
    _fnRequire(len(baManifest) == DICT_W2_EXECUTION_BINDINGS['dictProofManifestPin']['iBytes'], 'proof-manifest-size')
    dictManifest = _fdictDecode(baManifest)
    _fnRequire(dictManifest.get('sState') == 'FROZEN_EXPECTED_PROOF_TOOLCHAIN_DATA_NOT_RUNTIME_ADMITTED'
        and dictManifest.get('sRuntimeRoot') == str(pathToolRoot)
        and dictManifest.get('sJavaRelative') == 'jdk/Contents/Home/bin/java'
        and dictManifest.get('sTlcRelative') == 'tlc/tla2tools.jar'
        and dictManifest.get('saRequiredAbsentRuntimePaths') == ['tlc/CommunityModules.jar'], 'fixed-proof-tool-manifest')
    for sRelative in ('jdk/Contents/Home/bin/java', 'tlc/tla2tools.jar'):
        dictPin = dictManifest['dictFiles'][sRelative]
        iMode = 0o550 if sRelative.endswith('/java') else 0o440
        _fnRequire(dictPin['iExpectedOwner'] == I_W2_PROTECTED_UID and dictPin['iExpectedGroup'] == I_W2_PROTECTED_GID
            and dictPin['iExpectedLinks'] == 1 and dictPin['iExpectedRuntimeMode'] == iMode,
            'proof-tool-entry-metadata-contract')
        baTool = _fbaReadW2Admission(pathToolRoot / sRelative, I_W2_PROTECTED_UID, iMode, 16777216, dictPin['sSha256'])
        _fnRequire(len(baTool) == dictPin['iBytes'], 'proof-tool-exact-entry-size')
    _fnRequire(not os.path.lexists(pathToolRoot / 'tlc/CommunityModules.jar'), 'undeclared-tlc-community-modules')
    pathWorking = pathOwnedRoot / 'proof-usability'
    _fnMakeW2OwnedDirectory(pathWorking)
    pathModel = pathWorking / 'AdmissionCanary.tla'
    baModel = (b'---- MODULE AdmissionCanary ----\nEXTENDS Naturals\nVARIABLE x\n'
        b"Init == x = 0\nNext == x' = 1 - x\nTypeOK == x \\in {0, 1}\n"
        b'AlwaysZero == x = 0\n====\n')
    _fnWriteW2New(pathModel, baModel)
    pathStatistics = pathWorking / '.tlaplus'
    _fnMakeW2OwnedDirectory(pathStatistics)
    _fnWriteW2New(pathStatistics / 'esc.txt', b'NO_STATISTICS\n')
    listBase = [str(pathToolRoot / 'jdk/Contents/Home/bin/java'), '-Xmx256m', '-XX:+UseParallelGC', '-XX:ActiveProcessorCount=2',
        '-Djava.awt.headless=true', '-Duser.home=' + str(pathWorking), '-Djava.io.tmpdir=' + str(pathWorking)]
    dictVersion = _fdictRunW2FixedProofTool(listBase + ['-version'], pathWorking, dictInput,
        dictProgress, 'java-version', 10)
    _fnRequire(dictVersion['iExitCode'] == 0 and sum(dictVersion[sName]['iRetainedBytes']
        for sName in ('stdout', 'stderr')) > 0, 'java-version-probe-not-passed')
    listCanaries = []
    for sName, sInvariant in (('positive', 'TypeOK'), ('negative', 'AlwaysZero')):
        _fnCheckW2Time(dictInput)
        pathPhase = pathWorking / sName
        _fnMakeW2OwnedDirectory(pathPhase)
        pathConfig = pathPhase / 'AdmissionCanary.cfg'
        _fnWriteW2New(pathConfig, ('INIT Init\nNEXT Next\nINVARIANT ' + sInvariant + '\n').encode('ascii'))
        listArgv = listBase + ['-cp', str(pathToolRoot / 'tlc/tla2tools.jar'), 'tlc2.TLC',
            '-workers', '1', '-dfid', '1000', '-config', str(pathConfig), '-metadir', str(pathPhase / 'states'), str(pathModel)]
        dictTool = _fdictRunW2FixedProofTool(listArgv, pathPhase, dictInput, dictProgress, 'tlc-' + sName, 30)
        baOutput = base64.b64decode(dictTool['stdout']['sBase64']) + b'\n' + base64.b64decode(dictTool['stderr']['sBase64'])
        if sName == 'positive':
            _fnRequire(dictTool['iExitCode'] == 0 and b'Model checking completed. No error has been found.' in baOutput
                and b'2 distinct states found' in baOutput, 'tlc-positive-canary-not-passed')
        else:
            _fnRequire(dictTool['iExitCode'] == 12
                and b'Invariant AlwaysZero is violated.' in baOutput
                and b'The behavior up to this point is:' in baOutput
                and re.search(rb'(?m)^State 1:', baOutput) and re.search(rb'(?m)^State 2:', baOutput)
                and re.search(rb'(?m)^[ ]*(?:/\\[ ]*)?x = 0[ ]*\r?$', baOutput)
                and re.search(rb'(?m)^[ ]*(?:/\\[ ]*)?x = 1[ ]*\r?$', baOutput),
                'tlc-negative-not-a-real-counterexample')
        listCanaries.append({'sName': sName, 'sInvariant': sInvariant, 'sStatus': 'PASSED',
            'iObservedExitCode': dictTool['iExitCode'], 'sModelSha256': hashlib.sha256(baModel).hexdigest(),
            'sExplorationMode': 'DFID_FINITE_SAFETY_ONLY', 'iMaximumDepth': 1000,
            'bPositiveRequiresExhaustionBanner': True, 'bLivenessChecked': False})
    return {'sPhase': 'java-tlc-native-usability', 'sStatus': 'PASSED', 'sProofToolManifestSha256': S_PROOF_MANIFEST_SHA256,
        'listCanaries': listCanaries, 'bW2CoordinatorModelProven': False, 'bRuntimeAdmitted': False,
        'sLimit': 'Fixed two-state usability canary only, not W2 coordinator/code-correspondence proof. Trusted outer full-toolchain pre/post verification and post-exit group/EOF evidence remain external; heap/processor flags are not OS quotas.'}

def _fnCheckW2Time(dictInput):
    _fnRequire(type(dictInput['iTaskDeadlineEpoch']) is int
        and dictInput['iTaskDeadlineEpoch'] <= I_W2_ROOT_DEADLINE
        and type(globals().get('I_W2_NATIVE_OPERATION_DEADLINE_EPOCH'))is int
        and time.time()+30<min(dictInput['iTaskDeadlineEpoch'],I_W2_NATIVE_OPERATION_DEADLINE_EPOCH), 'control-deadline-or-cleanup-margin')

def _fdictReadExecutionBindingSnapshot(pathRole, dictBindings):
    listPaths = [pathRole / sName for sName in
        ("operationPlan.json", "candidateInputs.json", "w1bFacilityManifest.json")]
    listPaths.append(Path(dictBindings["dictProofManifestPin"]["sPath"]))
    dictSnapshot = {}
    for pathInput in listPaths:
        baContent = _fbaRead(pathInput, 4194304)
        recordInput = pathInput.lstat()
        dictSnapshot[str(pathInput)] = {"iBytes": len(baContent), "sSha256": _fsHash(baContent),
            "dictIdentity": {sField: getattr(recordInput, sField) for sField in
                ("st_dev", "st_ino", "st_uid", "st_gid", "st_mode", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")}}
    return dictSnapshot


def _fnObserveExecutionBindingRefusals(pathRole, dictOperation, dictProgress):
    dictPlan = _fdictDecode(_fbaRead(pathRole / "operationPlan.json"))
    dictPayload = _fdictDecode(_fbaRead(pathRole / "candidateInputs.json"))
    dictFacilityPin = dictPayload["dictFiles"]["w1bFacilityManifest.json"]
    dictBindings = DICT_W2_EXECUTION_BINDINGS
    _fnRequireExecutionBindings(dictBindings, pathRole, dictOperation, dictFacilityPin, dictPlan)
    baOriginalBindings = _fbaJson(dictBindings)
    baOriginalContext = _fbaJson({"dictPlan": dictPlan, "dictFacilityPin": dictFacilityPin, "dictOperation": dictOperation})
    dictPhysicalBefore = _fdictReadExecutionBindingSnapshot(pathRole, dictBindings)
    dictObserved = {"sState": "ACTUAL_CANDIDATE_BINDING_VALIDATION_SENSITIVITY", "sStatus": "INCOMPLETE",
        "listChecks": [], "bSource047TrustedRefusalControlsReplaced": False,
        "sLimit": "Finite in-memory malformed deployment records against the same actual protected files, process identity and plan. These do not replace external Native controls or prove malicious same-UID confinement."}
    dictProgress["dictExecutionBindingRefusals"] = dictObserved
    listMutations = [
        ("missing-worker-uid", ("iWorkerUid",), None, True, "closed deployment binding missing"),
        ("extra-binding-field", ("bUnexpected",), True, False, "closed deployment binding missing"),
        ("boolean-worker-uid", ("iWorkerUid",), True, False, "invalid expected identity or bound"),
        ("same-worker-protected-owner", ("iWorkerUid",), dictBindings["iProtectedInputUid"], False, "expected native identity vector differs"),
        ("wrong-worker-uid", ("iWorkerUid",), dictBindings["iWorkerUid"] + 1, False, "actual admitted execution identity differs"),
        ("wrong-worker-gid", ("iWorkerGid",), dictBindings["iWorkerGid"] + 1, False, "actual admitted execution identity differs"),
        ("duplicate-groups", ("iaWorkerSupplementaryGroups",), dictBindings["iaWorkerSupplementaryGroups"] * 2, False, "expected native identity vector differs"),
        ("wrong-platform", ("sExpectedPlatform",), "linux" if sys.platform == "darwin" else "darwin", False, "actual admitted execution identity differs"),
        ("traversal-root", ("sWorkRoot",), dictBindings["sWorkRoot"] + "/../worktree", False, "deployment path must be absolute without traversal"),
        ("alias-spelling-root", ("sWorkRoot",), dictBindings["sWorkRoot"] + "/", False, "deployment path must be absolute without traversal"),
        ("wrong-work-root", ("sWorkRoot",), str(Path(dictBindings["sWorkRoot"]) / "tmp"), False, "fixed admitted deployment roots differ"),
        ("wrong-validation-root", ("sValidationRoleRoot",), str(pathRole), False, "fixed proof manifest pin differs"),
        ("wrong-interpreter", ("sPythonExecutable",), str(Path(dictBindings["sPythonExecutable"]).with_name("python-unselected")), False, "actual admitted execution identity differs"),
        ("wrong-protected-owner", ("iProtectedInputUid",), dictBindings["iProtectedInputUid"] + 1, False, "protected execution binding posture differs"),
        ("wrong-proof-digest", ("dictProofManifestPin", "sSha256"), ("1" if dictBindings["dictProofManifestPin"]["sSha256"][0] == "0" else "0") + dictBindings["dictProofManifestPin"]["sSha256"][1:], False, "actual protected proof manifest differs"),
        ("wrong-proof-size", ("dictProofManifestPin", "iBytes"), dictBindings["dictProofManifestPin"]["iBytes"] + 1, False, "actual protected proof manifest differs"),
        ("wrong-reference-manifest", ("dictReferenceIdentity", "sReferenceManifestSha256"), "0" * 64, False, "fixed reference binding differs"),
        ("wrong-reference-commit", ("dictReferenceIdentity", "sCommit"), "0" * 40, False, "fixed reference binding differs"),
        ("expired-root-bound", ("iRootDeadlineEpoch",), dictOperation["iTaskDeadlineEpoch"] - 1, False, "protected execution deadline expired"),
        ("wrong-cpu-observation", ("iExpectedCpuCount",), dictBindings["iExpectedCpuCount"] + 1, False, "actual admitted execution identity differs"),
    ]
    for sVariant, tPath, jsonValue, bRemove, sExpectedReason in listMutations:
        _fnCheckW2Time(dictOperation)
        dictCandidate = _fdictDecode(_fbaJson(dictBindings))
        dictTarget = dictCandidate
        for sKey in tPath[:-1]:
            dictTarget = dictTarget[sKey]
        if bRemove:
            del dictTarget[tPath[-1]]
        else:
            dictTarget[tPath[-1]] = jsonValue
        sObservedReason = None
        try:
            _fnRequireExecutionBindings(dictCandidate, pathRole, dictOperation, dictFacilityPin, dictPlan)
        except ValueError as errorRefusal:
            sObservedReason = str(errorRefusal)
        bOriginalUnchanged = (baOriginalBindings == _fbaJson(dictBindings) == _fbaJson(DICT_W2_EXECUTION_BINDINGS)
            and baOriginalContext == _fbaJson({"dictPlan": dictPlan, "dictFacilityPin": dictFacilityPin, "dictOperation": dictOperation}))
        bPhysicalUnchanged = _fdictReadExecutionBindingSnapshot(pathRole, dictBindings) == dictPhysicalBefore
        bPassed = sObservedReason == sExpectedReason and bOriginalUnchanged and bPhysicalUnchanged
        dictObserved["listChecks"].append({"sVariant": sVariant,
            "sMutatedBindingSha256": _fsHash(_fbaJson(dictCandidate)), "sExpectedRefusal": sExpectedReason,
            "sObservedRefusal": sObservedReason, "bOriginalBindingsAndContextUnchanged": bOriginalUnchanged,
            "bProtectedInputBytesAndFullIdentityUnchanged": bPhysicalUnchanged,
            "sStatus": "PASS" if bPassed else "FAIL"})
        _fnRequire(bPassed, "named malformed deployment record refusal or original input preservation failed")
    _fnRequireExecutionBindings(dictBindings, pathRole, dictOperation, dictFacilityPin, dictPlan)
    _fnRequire(_fdictReadExecutionBindingSnapshot(pathRole, dictBindings) == dictPhysicalBefore,
        "original protected deployment inputs changed")
    dictObserved.update({"sStatus": "PASS", "bUnchangedActualBindingRechecked": True,
        "sOriginalBindingSha256": _fsHash(baOriginalBindings), "dictProtectedInputSnapshot": dictPhysicalBefore})


def _fdictRunAdmissionControls(pathRole, pathOutput, pathOwned, dictOperation):
    dictProgress = {"listPhases": [], "sStatus": "INCOMPLETE"}
    try:
        _fnObserveExecutionBindingRefusals(pathRole, dictOperation, dictProgress)
        dictProgress["listPhases"].append(_fdictObserveW2Identity(dictOperation))
        pathControls = pathOwned / "admission-controls"
        _fnMakeW2OwnedDirectory(pathControls)
        dictProgress["listPhases"].append(_fdictObserveW2OwnedWrites(pathControls))
        dictProgress["listPhases"].append(_fdictObserveW2Child())
        dictProgress["listPhases"].append(_fdictObserveW2OwnedChildSignal(dictProgress))
        dictProgress["listPhases"].append(_fdictObserveW2ProofToolUsability(dictOperation, pathControls, dictProgress))
        dictProgress.update({"sStatus": "PASS", "bAllSevenRuntimeAdmissionControlsPassed": False,
            "bCoordinatorModelProven": False, "bApplicationWorkRouteExercised": False,
            "bTrustedPromotionClaimed": False,
            "sLimit": "Finite assigned identity/owned-file/owned-child/proof-usability observations only. Parent, context, other-target signal refusals, exact-source admission and outer group settlement are separate actual evidence."})
        return dictProgress

    except (ValueError, OSError, ImportError) as errorFailure:
        dictProgress.update({"sStatus": "REFUSED" if isinstance(errorFailure, ValueError) else "UNAVAILABLE",
            "sReason": str(errorFailure), "sExceptionType": type(errorFailure).__name__})
        raise
    finally:
        _fnSaveNew(pathOutput / "admission-controls.json", _fbaJson(dictProgress))

if __name__ == "__main__":
    raise SystemExit(fiMain())
