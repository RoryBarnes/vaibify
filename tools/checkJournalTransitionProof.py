"""Check twenty fixed typed Kani harnesses and one exact guard mutant.

The reader follows tagged Kani 0.68 frontend/schema_utils.rs. Printed concrete
playback associates each failing harness with its constrained finite-case byte.
Setup, unknown settlement and insufficient bounds never earn proof or kill credit.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tarfile
import time

SA_HARNESSES = tuple("operationJournal::journalProof::fnCancelBaselineCase" + str(iCase).zfill(2)
    for iCase in range(20))
S_MUTANT_HARNESS = "operationJournal::journalProof::fnCancelCase00"
S_COMPARISON_COVER = "cancel-comparison-index-12-entered"
SA_FIELD_COVERS = tuple("cancel-field-index-" + str(iField) + "-entered" for iField in range(7))
S_COMPARISON_ASSERTION = "cancel-comparison-rejects-wrong-final-codepoint"
S_PROOF = "rust/vaibify-domain/src/operationJournal/journalProof.rs"
S_TRANSITIONS = "rust/vaibify-domain/src/operationJournal/journalTransitions.rs"
S_BUNDLE_SHA256 = "32e2b484d73ede0bbf64a2cf0879c4259422497d8aec4ee67d448de9ae7843d3"
S_GUARD = "        if recordOperation.recordState != RecordState::InFlight { return Err(JournalMutationRefusal::NotInFlight); }"
S_MUTANT = "        if false { return Err(JournalMutationRefusal::NotInFlight); }"
DICT_FIXED_SOURCE = {
    S_PROOF: "611b10faa22945022735edd4548f8fbe6a0b3e37732bca48ba94f93e62ad9bd7",
    S_TRANSITIONS: "0193ba3ef10c0f5ba4cf952434a5bfcf4a7bc2d8f2f1c737d3123421d4a0ae8e",
    "rust/vaibify-domain/src/operationJournal/journalDecisions.rs": "ccf767792a8e1e74bedbce35f8dce081561ea8260660b56a45f424989788b14c",
}
SA_REQUIRED_ASSERTIONS = (
    "cancel-preserves-operation-identity", "cancel-preserves-record-state",
    "cancel-preserves-required-metadata", "cancel-preserves-optional-metadata",
    "cancel-preserves-holder-identity", "cancel-preserves-absent-holder-fields",
    "cancel-preserves-whole-field-set", "cancel-preserves-field-order",
    "cancel-preserves-record-count", "cancel-preserves-write-intent",
    "cancel-requires-in-flight",
)
TA_CASE_CONTEXTS = (
    (0, None), (1, None), (2, None), (3, None),
    (0, 0), (0, 1), (0, 2), (0, 3),
    (1, 0), (1, 1), (1, 2), (1, 3),
    (2, 0), (2, 1), (2, 2), (2, 3),
    (3, 0), (3, 1), (3, 2), (3, 3),
)
SA_CASE_COVERS = tuple("cancel-case-" + str(iCase).zfill(2) + "-entered:selected=" + str(tCase[0])
    + ";sibling=" + ("none" if tCase[1] is None else str(tCase[1]))
    + ";records=" + ("1" if tCase[1] is None else "2") for iCase, tCase in enumerate(TA_CASE_CONTEXTS))
SA_CASE_ASSERTIONS = tuple("cancel-case-" + str(iCase).zfill(2) + "-preserved" for iCase in range(20))
DICT_STATUS_COUNTS = {
    "Success": "passed", "Failure": "failed", "Unreachable": "unreachable",
    "Undetermined": "undetermined", "Unknown": "undetermined", "Error": "solver_error",
    "Satisfied": "satisfied", "Unsatisfiable": "unsatisfiable",
    "Covered": "covered", "Uncovered": "uncovered",
}
I_MAXIMUM_FILE_BYTES = 67108864
I_MAXIMUM_SOURCE_BYTES = 134217728
I_MAXIMUM_FILES = 10000
TA_BASELINE_LOOP_BOUNDS = (
    ("_RINvXs2J_NtNtCs8xvirJzNMvV_4core5slice4iterINtB7_4IterNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordENtNtNtNtBb_4iter6traits8iterator8Iterator4findNCNvMs5_NtBS_18journalTransitionsNtBS_9JournalV126frecordApplyPureTransition0EBU_.0", 3, "<core::slice::Iter<'_, operationJournal::JournalRecord> as core::iter::Iterator>::find::<{closure@rust/vaibify-domain/src/operationJournal/journalTransitions.rs:253:67: 253:84}>", "/core/src/slice/iter/macros.rs", 343, "OBSERVED_REFERENCE_LOOP"),
    ("_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0", 3, "<operationJournal::JournalRecord as alloc::slice::<impl [T]>::to_vec_in::ConvertVec>::to_vec::<alloc::alloc::Global>", "/alloc/src/slice.rs", 430, "OBSERVED_REFERENCE_LOOP"),
    ("_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal12PythonStringNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0", 8, "<operationJournal::PythonString as alloc::slice::<impl [T]>::to_vec_in::ConvertVec>::to_vec::<alloc::alloc::Global>", "/alloc/src/slice.rs", 430, "OBSERVED_REFERENCE_LOOP"),
    ("_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordEBG_.0", 3, "core::ptr::drop_glue::<[operationJournal::JournalRecord]>", "/core/src/ptr/mod.rs", 848, "CANDIDATE_REFERENCE_LOOP"),
    ("_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal12PythonStringEBG_.0", 8, "core::ptr::drop_glue::<[operationJournal::PythonString]>", "/core/src/ptr/mod.rs", 848, "CANDIDATE_REFERENCE_LOOP"),
)
I_TIMEOUT_SECONDS = 300
I_CBMC_OBJECT_BITS = 12
I_PROOF_CHILD_ADDRESS_SPACE_BYTES = 12884901888
S_PROOF_CHILD_LAUNCH = r"""import json, os, resource, sys
if sys.platform != "linux":
    raise RuntimeError("The fixed proof child address-space limit requires Linux")
iConfiguredCapBytes = 12884901888
tInherited = resource.getrlimit(resource.RLIMIT_AS)
iHard = iConfiguredCapBytes if tInherited[1] == resource.RLIM_INFINITY else min(iConfiguredCapBytes, tInherited[1])
iSoft = iHard if tInherited[0] == resource.RLIM_INFINITY else min(iHard, tInherited[0])
resource.setrlimit(resource.RLIMIT_AS, (iSoft, iHard))
tApplied = resource.getrlimit(resource.RLIMIT_AS)
if tApplied != (iSoft, iHard):
    raise RuntimeError("The proof child address-space limits did not match their requested clamp")
dictLimits = {"sResource": "RLIMIT_AS", "iConfiguredCapBytes": iConfiguredCapBytes,
    "listInheritedLimits": list(tInherited), "listAppliedLimits": list(tApplied),
    "bMemoryUsageMeasured": False, "sScope": "Per-process virtual address space inherited by descendants; not aggregate job memory or RSS"}
iDescriptor = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(iDescriptor, "wb") as fileReceipt:
    fileReceipt.write((json.dumps(dictLimits, sort_keys=True) + "\n").encode("utf-8"))
    fileReceipt.flush()
    os.fsync(fileReceipt.fileno())
os.execv(sys.argv[2], sys.argv[2:])
"""


class JournalProofError(RuntimeError):
    """Proof evidence is missing, incompatible, or not known settled."""


def fnRequire(bCondition, sReason):
    if not bCondition:
        raise JournalProofError(sReason)


def fnReportPhase(sPhase, sEvent):
    print(json.dumps({"sJournalProofPhase": sPhase, "sEvent": sEvent}, sort_keys=True), flush=True)
    print(f"::notice title=Journal proof phase::{sPhase}/{sEvent}", flush=True)


def fbaRead(pathFile, iMaximum=I_MAXIMUM_FILE_BYTES):
    fnRequire(not pathFile.is_symlink(), "Symlink input is outside this fixed proof copy")
    with os.fdopen(os.open(pathFile, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fileInput:
        tBefore = os.fstat(fileInput.fileno())
        fnRequire(stat.S_ISREG(tBefore.st_mode) and tBefore.st_nlink == 1
                  and tBefore.st_size <= iMaximum, "Proof input must be bounded regular bytes")
        baContent = fileInput.read(iMaximum + 1)
        tAfter = os.fstat(fileInput.fileno())
    fnRequire(len(baContent) <= iMaximum and all(getattr(tBefore, sField) == getattr(tAfter, sField)
              for sField in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")), "Proof input changed")
    return baContent


def fnWrite(pathFile, baContent):
    with os.fdopen(os.open(pathFile, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as fileOutput:
        fileOutput.write(baContent)
        fileOutput.flush()
        os.fsync(fileOutput.fileno())


def fnWriteJson(pathFile, dictContent):
    fnWrite(pathFile, (json.dumps(dictContent, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def fdictPin(pathFile):
    fnRequire(not pathFile.is_symlink(), "Pinned tool/source is not a symlink")
    genericDigest = hashlib.sha256()
    iBytes = 0
    with os.fdopen(os.open(pathFile, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fileInput:
        tBefore = os.fstat(fileInput.fileno())
        fnRequire(stat.S_ISREG(tBefore.st_mode) and tBefore.st_nlink == 1
                  and tBefore.st_size <= 536870912, "Bounded regular tool/source required")
        while True:
            baBlock = fileInput.read(65536)
            if not baBlock:
                break
            iBytes += len(baBlock)
            fnRequire(iBytes <= 536870912, "Tool/source grew past fixed bound")
            genericDigest.update(baBlock)
        tAfter = os.fstat(fileInput.fileno())
    fnRequire(iBytes == tBefore.st_size and all(getattr(tBefore, sField) == getattr(tAfter, sField)
              for sField in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")), "Pinned bytes changed")
    return {"sPath": str(pathFile), "iBytes": iBytes, "sSha256": genericDigest.hexdigest()}


def fdictSnapshot(pathRoot):
    listFiles = [pathRoot / sName for sName in ("Cargo.toml", "Cargo.lock", "rust-toolchain.toml", ".cargo/config.toml")]
    for sDirectory in ("rust", "vendor"):
        pathDirectory = pathRoot / sDirectory
        fnRequire(pathDirectory.is_dir() and not pathDirectory.is_symlink(), "Missing real proof source/vendor directory")
        for pathEntry in sorted(pathDirectory.rglob("*")):
            fnRequire(not pathEntry.is_symlink(), "No symlink traversal in proof source")
            if pathEntry.is_dir():
                continue
            fnRequire(pathEntry.is_file(), "No special file in proof source")
            listFiles.append(pathEntry)
    fnRequire(len(listFiles) <= I_MAXIMUM_FILES, "Proof source file count exceeds fixed bound")
    dictFiles = {str(pathFile.relative_to(pathRoot)): fdictPin(pathFile) for pathFile in listFiles}
    fnRequire(sum(dictPin["iBytes"] for dictPin in dictFiles.values()) <= I_MAXIMUM_SOURCE_BYTES, "Proof source bytes exceed fixed bound")
    return dictFiles


def fnCopySource(pathRoot, pathCopy, dictFiles):
    pathCopy.mkdir(mode=0o700)
    for sName, dictPin in dictFiles.items():
        pathTarget = pathCopy / sName
        pathTarget.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        baContent = fbaRead(pathRoot / sName)
        fnRequire(hashlib.sha256(baContent).hexdigest() == dictPin["sSha256"], "Source changed before exclusive copy")
        fnWrite(pathTarget, baContent)


def fsMutateCancelGuard(sSource):
    iStart = sSource.index("    fn fnRequireCancelInFlight(")
    iEnd = sSource.index("\n    pub fn ", iStart + 1)
    sFunction = sSource[iStart:iEnd]
    fnRequire(sFunction.count(S_GUARD) == 1, "Exact cancel guard must occur once in its shipped function")
    return sSource[:iStart] + sFunction.replace(S_GUARD, S_MUTANT) + sSource[iEnd:]


def fbGroupAbsent(iProcessGroup):
    try:
        os.killpg(iProcessGroup, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def flistBuildProofChildArguments(listKaniArguments, pathLimitReceipt):
    return [sys.executable, "-I", "-S", "-B", "-c", S_PROOF_CHILD_LAUNCH,
            str(pathLimitReceipt), *listKaniArguments]


def fnRequireChildLimitReceipt(dictLimits):
    fnRequire(set(dictLimits) == {"sResource", "iConfiguredCapBytes", "listInheritedLimits",
              "listAppliedLimits", "bMemoryUsageMeasured", "sScope"}
              and dictLimits["sResource"] == "RLIMIT_AS"
              and dictLimits["iConfiguredCapBytes"] == I_PROOF_CHILD_ADDRESS_SPACE_BYTES
              and dictLimits["bMemoryUsageMeasured"] is False, "Incomplete proof child limit receipt")
    listApplied = dictLimits["listAppliedLimits"]
    listInherited = dictLimits["listInheritedLimits"]
    fnRequire(type(listApplied) is list and type(listInherited) is list
              and len(listApplied) == len(listInherited) == 2
              and all(type(iValue) is int for iValue in listApplied + listInherited)
              and 0 <= listApplied[0] <= listApplied[1] <= I_PROOF_CHILD_ADDRESS_SPACE_BYTES
              and all(iBefore == -1 or iAfter <= iBefore for iBefore, iAfter in zip(listInherited, listApplied)),
              "Proof child limit receipt exceeds the configured or inherited bounds")


def fdictCapture(listArguments, pathCwd, dictEnvironment, pathEvidence, sLabel, listRequestedKaniArguments=None):
    pathStdout = pathEvidence / (sLabel + ".stdout.bin")
    pathStderr = pathEvidence / (sLabel + ".stderr.bin")
    dictResult = {"listArguments": listArguments, "sCwd": str(pathCwd), "iTimeoutSeconds": I_TIMEOUT_SECONDS,
                  "iExitCode": None, "bTimedOut": False, "bDirectChildReaped": False,
                  "bOwnedProcessGroupAbsent": False, "sCaptureError": "", "saCleanupErrors": []}
    if listRequestedKaniArguments is not None:
        dictResult["listRequestedKaniArguments"] = listRequestedKaniArguments
    fnWriteJson(pathEvidence / (sLabel + ".intent.json"), dictResult)
    fStarted = time.monotonic()
    processProof = None
    errorStop = None
    with os.fdopen(os.open(pathStdout, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fileStdout, \
            os.fdopen(os.open(pathStderr, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fileStderr:
        try:
            processProof = subprocess.Popen(listArguments, cwd=pathCwd, env=dictEnvironment,
                stdin=subprocess.DEVNULL, stdout=fileStdout, stderr=fileStderr, start_new_session=True)
            dictResult["iPid"] = processProof.pid
            dictResult["iExitCode"] = processProof.wait(timeout=I_TIMEOUT_SECONDS)
        except BaseException as errorCapture:
            dictResult["bTimedOut"] = isinstance(errorCapture, subprocess.TimeoutExpired)
            dictResult["sCaptureError"] = type(errorCapture).__name__ + ": " + str(errorCapture)
            if processProof is not None:
                for iSignal in (signal.SIGTERM, signal.SIGKILL):
                    fCleanupDeadline = time.monotonic() + 3
                    try:
                        if not fbGroupAbsent(processProof.pid):
                            os.killpg(processProof.pid, iSignal)
                        processProof.wait(timeout=max(0.001, fCleanupDeadline - time.monotonic()))
                    except (OSError, subprocess.TimeoutExpired) as errorCleanup:
                        dictResult["saCleanupErrors"].append(type(errorCleanup).__name__ + ": " + str(errorCleanup))
                    while not fbGroupAbsent(processProof.pid) and time.monotonic() < fCleanupDeadline:
                        time.sleep(max(0.0, min(0.05, fCleanupDeadline - time.monotonic())))
                dictResult["iExitCode"] = processProof.poll()
            if isinstance(errorCapture, (KeyboardInterrupt, SystemExit, GeneratorExit)):
                dictResult["sStopType"] = type(errorCapture).__name__
                errorStop = errorCapture
        if processProof is not None:
            dictResult["bDirectChildReaped"] = processProof.poll() is not None
            dictResult["bOwnedProcessGroupAbsent"] = fbGroupAbsent(processProof.pid)
    dictResult["fElapsedSeconds"] = time.monotonic() - fStarted
    fnWriteJson(pathEvidence / (sLabel + ".process-settlement.json"), {
        **dictResult, "sStdoutPath": str(pathStdout), "sStderrPath": str(pathStderr),
        "bRawHashesRecorded": False})
    dictResult["dictStdoutPin"] = fdictPin(pathStdout)
    dictResult["dictStderrPin"] = fdictPin(pathStderr)
    fnWriteJson(pathEvidence / (sLabel + ".capture.json"), dictResult)
    fnRequire(dictResult["bDirectChildReaped"] and dictResult["bOwnedProcessGroupAbsent"],
              "Unknown proof-process settlement; preserve all source and stop")
    if errorStop is not None:
        raise errorStop
    return dictResult


def fdictCheckTools(pathTool, pathEvidence):
    pathBundle = pathTool / "kani-0.68.0-x86_64-unknown-linux-gnu.tar.gz"
    fnRequire(fdictPin(pathBundle)["sSha256"] == S_BUNDLE_SHA256, "Exact published Kani release bundle checksum required")
    pathRelease = pathTool / "data/kani-0.68.0"
    dictTools = {"dictSetupExitPins": {}}
    pathSetupEvidence = pathEvidence.parent
    fnRequire(fbaRead(pathSetupEvidence / "setup-status.txt", 128) == b"SETUP_FINISHED_NOT_A_PROOF_RESULT\n",
              "Incomplete setup cannot earn proof or mutation credit")
    dictTools["dictSetupStatusPin"] = fdictPin(pathSetupEvidence / "setup-status.txt")
    for sName in ("runtime-tool-install", "kani-install", "bundle-download", "kani-setup", "tool-versions"):
        pathExit = pathSetupEvidence / (sName + ".exit.txt")
        fnRequire(fbaRead(pathExit, 16) == b"0\n", "A failed setup/provenance command is inconclusive")
        dictTools["dictSetupExitPins"][sName] = fdictPin(pathExit)
    with tarfile.open(pathBundle, "r:gz") as fileArchive:
        listMembers = fileArchive.getmembers()
        for sName in ("kani-driver", "kani-compiler", "cbmc", "goto-cc", "goto-instrument"):
            listMatches = [genericMember for genericMember in listMembers if genericMember.isfile() and genericMember.name.endswith("/bin/" + sName)]
            fnRequire(len(listMatches) == 1 and listMatches[0].size <= 536870912, "One bounded release tool member required")
            genericExpectedDigest = hashlib.sha256()
            iExpectedBytes = 0
            with fileArchive.extractfile(listMatches[0]) as fileTool:
                while True:
                    baBlock = fileTool.read(65536)
                    if not baBlock:
                        break
                    genericExpectedDigest.update(baBlock)
                    iExpectedBytes += len(baBlock)
            dictActual = fdictPin(pathRelease / "bin" / sName)
            fnRequire(iExpectedBytes == dictActual["iBytes"] and genericExpectedDigest.hexdigest() == dictActual["sSha256"], "Installed Kani/CBMC binary differs from verified release")
            dictTools[sName] = dictActual
    sToolchain = fbaRead(pathRelease / "rust-toolchain-version", 4096).decode("ascii").strip()
    fnRequire(sToolchain in ("nightly-2026-08-21", "nightly-2026-08-21-x86_64-unknown-linux-gnu"), "Exact Kani-specific compiler profile required")
    dictTools["sExpectedRustcVersion"] = fbaRead(pathRelease / "rustc-version", 4096).decode("utf-8").strip()
    dictTools["dictProxyPin"] = fdictPin(pathTool / "bin/cargo-kani")
    dictTools["dictToolchainVersionPin"] = fdictPin(pathRelease / "rust-toolchain-version")
    dictTools["dictProofRustcPin"] = fdictPin((pathRelease / "toolchain/bin/rustc").resolve(strict=True))
    dictTools["dictProofCargoPin"] = fdictPin((pathRelease / "toolchain/bin/cargo").resolve(strict=True))
    dictTools["dictBundlePin"] = fdictPin(pathBundle)
    return dictTools


def fdictReadLoopBoundEvidence(baStdout, baStderr, bBaseline=True):
    dictObserved = {sIdentifier: {"sLoopId": sIdentifier, "iConfiguredBound": iBound,
        "sExpectedFunction": sFunction, "sSourceSuffix": sSuffix, "iSourceLine": iLine,
        "sPreparationProvenance": sOrigin, "iObservedStatusRows": 0,
        "iMaximumObservedIteration": None, "optionaliReportedMaximum": None, "bEffectiveCutObserved": False}
        for sIdentifier, iBound, sFunction, sSuffix, iLine, sOrigin in TA_BASELINE_LOOP_BOUNDS}
    dictFunctions = {sFunction: sIdentifier for sIdentifier, _, sFunction, _, _, _ in TA_BASELINE_LOOP_BOUNDS}
    for sLine in (baStdout + b"\n" + baStderr).decode("utf-8").splitlines():
        fnRequire(not ("loop identifier " in sLine and any(sWarning in sLine for sWarning in (
            "for non-existent function provided with unwindset", "provided with unwindset does not match any loop",
            "provided with unwindset is ambiguous"))), "Unknown or ambiguous per-loop unwind selector is inconclusive")
        if not bBaseline:
            continue
        matchStatus = re.fullmatch(r"(Unwinding|Not unwinding) loop (\S+) iteration (\d+)(?: \((\d+) max\))? file (.+) line (\d+) column \d+ function (.+) thread \d+", sLine)
        if matchStatus is None:
            fnRequire(not (sLine.startswith(("Unwinding loop ", "Not unwinding loop "))
                and any(sIdentifier in sLine or sFunction in sLine for sIdentifier, _, sFunction, _, _, _ in TA_BASELINE_LOOP_BOUNDS)),
                "Unrecognized targeted loop status format")
            continue
        sIdentifier = matchStatus[2]
        sFunction = matchStatus[7]
        if sIdentifier not in dictObserved and sFunction not in dictFunctions:
            continue
        fnRequire(sIdentifier in dictObserved and dictFunctions.get(sFunction) == sIdentifier,
                  "Targeted loop ID/type differs from the reviewed fixed profile")
        dictLoop = dictObserved[sIdentifier]
        fnRequire(matchStatus[5].endswith(dictLoop["sSourceSuffix"]) and int(matchStatus[6]) == dictLoop["iSourceLine"],
                  "Targeted loop source differs from the reviewed fixed profile")
        if matchStatus[4] is not None:
            iReportedMaximum = int(matchStatus[4])
            fnRequire(iReportedMaximum == dictLoop["iConfiguredBound"], "Reported targeted loop maximum contradicts its configured override")
            dictLoop["optionaliReportedMaximum"] = iReportedMaximum
        iIteration = int(matchStatus[3])
        bCut = matchStatus[1] == "Not unwinding"
        fnRequire(iIteration >= 1 and (iIteration == dictLoop["iConfiguredBound"] if bCut
                  else iIteration < dictLoop["iConfiguredBound"]), "Targeted loop status disagrees with its configured override")
        dictLoop["iObservedStatusRows"] += 1
        dictLoop["iMaximumObservedIteration"] = max(iIteration, dictLoop["iMaximumObservedIteration"] or 0)
        dictLoop["bEffectiveCutObserved"] |= bCut
    if not bBaseline:
        return {"iConfiguredDefaultUnwind": 16, "listLoops": [],
            "sLimit": "Case00 mutant has no per-loop overrides or target-cut observation claim; unknown-selector warnings still refuse."}
    fnRequire(all(dictLoop["iObservedStatusRows"] > 0 for dictLoop in dictObserved.values()),
              "All five targeted loops require actual same-run ID/type/status observations")
    for dictLoop in dictObserved.values():
        dictLoop["sObservation"] = "EFFECTIVE_CUT_AT_CONFIGURED_BOUND" if dictLoop["bEffectiveCutObserved"] else "TARGET_OBSERVED_NO_CUT"
    return {"iConfiguredDefaultUnwind": 16, "listLoops": list(dictObserved.values()),
        "sLimit": "Observed no-cut iterations can reflect natural early exit or simplification. No configured bound or argv alone is claimed as measured cutoff. Unknown or absent selectors refuse."}


def flistReadPlaybackInputs(baStdout):
    sStdout = baStdout.decode("utf-8")
    listBlocks = []
    for sHarness, sCode in re.findall(r"Concrete playback unit test for `([^`]+)`:\s*```(?:rust)?\n(.*?)```", sStdout, re.DOTALL):
        listDescriptions = re.findall(r'^/// Check for `assertion`: "([^"\n]+)"\s*$', sCode, re.MULTILINE)
        if len(listDescriptions) != 1 or fsReadAssertionName(listDescriptions[0]) != "cancel-requires-in-flight":
            continue
        fnRequire(sHarness == S_MUTANT_HARNESS, "Counterexample names an unselected harness")
        listRows = re.findall(r"^\s*vec!\[(\d+)\],\s*$", sCode, re.MULTILINE)
        sFunction = sHarness.rsplit("::", 1)[1]
        fnRequire(len(listRows) == 1 and ("kani::concrete_playback_run(concrete_vals, " + sFunction + ");") in sCode,
                  "Counterexample must contain exactly one finite-case byte")
        iCase = int(listRows[0])
        fnRequire(iCase == 0, "Counterexample must name the already-proved Prepared case00")
        listBlocks.append([iCase])
    fnRequire(bool(listBlocks), "Missing attributable concrete non-IN_FLIGHT counterexample")
    return listBlocks


def fdictReadCaseContext(iCase):
    fnRequire(type(iCase) is int and 0 <= iCase < 20, "Case byte is outside the exact20-case contract")
    tCase = TA_CASE_CONTEXTS[iCase]
    return {"iCase": iCase, "iSelectedState": tCase[0], "iSiblingState": tCase[1],
            "bIncludeSibling": tCase[1] is not None, "iRecords": 1 if tCase[1] is None else 2}


def fnRequireCompleteCaseEvidence(listChecks, bCompleted, iaCases, bBaseline):
    listCovers = [dictCheck for dictCheck in listChecks if dictCheck["category"] == "cover"]
    setExpectedCovers = {SA_CASE_COVERS[iCase] for iCase in iaCases}
    if bBaseline:
        setExpectedCovers.add(S_COMPARISON_COVER)
        setExpectedCovers.update(SA_FIELD_COVERS)
    fnRequire(len(listCovers) == len(setExpectedCovers)
              and {dictCheck["description"] for dictCheck in listCovers} == setExpectedCovers
              and all(dictCheck["status"] == "Satisfied"
                      and dictCheck["location"]["file"].endswith("src/operationJournal/journalProof.rs")
                      for dictCheck in listCovers), "Every exact selected/sibling/presence context must be actually reachable")
    listCaseChecks = [dictCheck for dictCheck in listChecks
                     if fsReadAssertionName(dictCheck["description"]).startswith("cancel-case-")
                     and dictCheck["category"] == "assertion"]
    fnRequire(len(listCaseChecks) == len(iaCases)
              and {fsReadAssertionName(dictCheck["description"]) for dictCheck in listCaseChecks}
                  == {SA_CASE_ASSERTIONS[iCase] for iCase in iaCases}
              and all(dictCheck["status"] == ("Success" if bCompleted else "Unreachable")
                      and dictCheck["location"]["file"].endswith("src/operationJournal/journalProof.rs")
                      for dictCheck in listCaseChecks), "Every actual result-preservation case must complete nonvacuously or follow the named mutant panic")


    if bBaseline:
        listComparisonChecks = [dictCheck for dictCheck in listChecks
            if dictCheck["category"] == "assertion"
            and fsReadAssertionName(dictCheck["description"]) == S_COMPARISON_ASSERTION]
        fnRequire(len(listComparisonChecks) == 1 and listComparisonChecks[0]["status"] == "Success"
                  and listComparisonChecks[0]["location"]["file"].endswith("src/operationJournal/journalProof.rs"),
                  "The independent wrong-final-codepoint oracle control must complete successfully")


def fsReadAssertionName(sDescription):
    return sDescription.removeprefix("assertion failed: ")


def fdictIndexHarnessRows(listRows, sIdentity, saExpected):
    fnRequire(type(listRows) is list and len(listRows) == len(saExpected), "All selected harness rows are required")
    dictRows = {}
    for dictRow in listRows:
        fnRequire(type(dictRow) is dict and dictRow.get(sIdentity) in saExpected
                  and dictRow[sIdentity] not in dictRows, "Missing, duplicate or unrelated harness row")
        dictRows[dictRow[sIdentity]] = dictRow
    return dictRows


def fdictReadHarness(dictResult, dictProperties, dictError, dictCbmc, sHarness, bBaseline):
    fnRequire(type(dictResult["duration_ms"]) is int and dictResult["duration_ms"] >= 0
              and bool(dictResult["checks"]), "Missing measured per-harness results")
    listChecks = dictResult["checks"]
    dictCounts = {sName: 0 for sName in set(DICT_STATUS_COUNTS.values())}
    setIdentifiers = set()
    for dictCheck in listChecks:
        fnRequire(type(dictCheck["id"]) is int and dictCheck["id"] not in setIdentifiers
                  and dictCheck["status"] in DICT_STATUS_COUNTS, "Duplicate or unknown property status")
        setIdentifiers.add(dictCheck["id"])
        dictCounts[DICT_STATUS_COUNTS[dictCheck["status"]]] += 1
    fnRequire(all(type(iCount) is int and iCount >= 0 for iCount in dictProperties["property_details"].values()),
              "Typed measured property counts required")
    fnRequire(dictProperties["property_details"] == {"total_properties": len(listChecks), **dictCounts},
              "Property counts disagree with complete actual checks")
    fnRequire(not any(dictCounts[sName] for sName in ("undetermined", "solver_error", "unsatisfiable", "uncovered")),
              "Unknown, unsupported or incomplete checks are inconclusive")
    fnRequire(dictCbmc["cbmc_metadata"]["version"] == "6.11.0"
              and type(dictCbmc["configuration"]["object_bits"]) is int
              and dictCbmc["configuration"] == {"object_bits": I_CBMC_OBJECT_BITS, "solver": "cadical"},
              "Unexpected CBMC version/configuration")
    listFailed = [dictCheck for dictCheck in listChecks if dictCheck["status"] == "Failure"]
    bFailed = bool(listFailed)
    iCase = SA_HARNESSES.index(sHarness) if bBaseline else 0
    iaCases = [iCase]
    fnRequireCompleteCaseEvidence(listChecks, not bFailed, iaCases, bBaseline)
    setReached = {fsReadAssertionName(dictCheck["description"]) for dictCheck in listChecks
                  if dictCheck["category"] == "assertion" and dictCheck["status"] == "Success"
                  and dictCheck["location"]["file"].endswith("src/operationJournal/journalProof.rs")}
    setRequired = set(SA_REQUIRED_ASSERTIONS[:9])
    if bBaseline:
        setRequired.add("cancel-preserves-write-intent" if TA_CASE_CONTEXTS[iCase][0] == 1
                        else "cancel-requires-in-flight")
    elif not bFailed:
        setRequired.add("cancel-requires-in-flight")
    fnRequire(setRequired <= setReached, "Required independent common and state-specific preservation predicates are missing or unreachable")
    if not bFailed:
        fnRequire(dictResult["status"] == "Success" and dictError == {"harness_id": sHarness, "has_errors": False},
                  "Harness did not complete a successful proof")
    else:
        fnRequire(not bBaseline and sHarness == S_MUTANT_HARNESS
                  and dictResult["status"] == "Failure" and dictError.get("has_errors") is True
                  and dictError.get("exit_status") == "properties_failed"
                  and dictError.get("failed_properties_type") == "PanicsOnly",
                  "Harness failure is not a completed non-IN_FLIGHT mutant assertion")
        fnRequire(all(dictCheck["category"] == "assertion"
                      and fsReadAssertionName(dictCheck["description"]) == "cancel-requires-in-flight"
                      and dictCheck["location"]["file"].endswith("src/operationJournal/journalProof.rs")
                      for dictCheck in listFailed),
                  "Unrelated panic, memory, arithmetic or unwind failure is not the guard counterexample")
    return {"sHarness": sHarness, "dictCaseContext": fdictReadCaseContext(iCase),
            "bFailed": bFailed, "iProperties": len(listChecks),
            "iMeasuredDurationMilliseconds": dictResult["duration_ms"]}


def fdictReadEncodingEvidence(baStdout, baStderr, saExpected):
    dictObserved = {}
    for sStream, baStream in (("stdout", baStdout), ("stderr", baStderr)):
        sCurrentHarness = None
        for sLine in baStream.decode("utf-8").splitlines():
            matchHarness = re.fullmatch(r"Checking harness (.+)\.\.\.", sLine)
            if matchHarness is not None:
                sCurrentHarness = matchHarness[1]
                fnRequire(sCurrentHarness in saExpected and sCurrentHarness not in dictObserved,
                          "Missing, duplicate or unrelated actual CBMC harness section")
                dictObserved[sCurrentHarness] = {"sHarness": sCurrentHarness,
                    "sStream": sStream, "sObservedHeader": None}
            if sLine.startswith("Running with ") and ("object bits" in sLine or "offset bits" in sLine):
                fnRequire(sCurrentHarness in dictObserved
                          and dictObserved[sCurrentHarness]["sObservedHeader"] is None
                          and sLine == "Running with 12 object bits, 52 offset bits (user-specified)",
                          "Missing, duplicate, contradictory or unattributed actual CBMC object/offset encoding header")
                dictObserved[sCurrentHarness]["sObservedHeader"] = sLine
    fnRequire(set(dictObserved) == set(saExpected)
              and all(dictObserved[sHarness]["sObservedHeader"] is not None for sHarness in saExpected),
              "Missing actual CBMC object/offset encoding header for a selected harness")
    return {"iObjectBits": 12, "iOffsetBits": 52,
            "listHarnesses": [dictObserved[sHarness] for sHarness in saExpected]}


def fdictReadProof(dictExport, dictCapture, sVariant, baStdout, sExpectedRustc, baStderr=b""):
    fnRequire(sVariant in ("baseline", "mutant"), "Only the fixed baseline/mutant pair is supported")
    fnRequire(type(dictCapture["iExitCode"]) is int and dictCapture["bTimedOut"] is False
              and dictCapture["sCaptureError"] == "" and dictCapture["bDirectChildReaped"] is True
              and dictCapture["bOwnedProcessGroupAbsent"] is True, "Incomplete capture is inconclusive")
    fnRequire(set(dictExport) == {"metadata", "project", "tools", "harness_metadata", "error_details",
              "property_details", "cbmc", "verification_results", "coverage"}, "Unrecognized tagged Kani export schema")
    fnRequire(dictExport["metadata"]["version"] == "1.0" and dictExport["metadata"]["kani_version"] == "0.68.0"
              and dictExport["metadata"]["target"] == "x86_64-unknown-linux-gnu", "Exact Kani release/target export required")
    dictTools = dictExport["tools"]
    fnRequire(dictTools["kani"] == "0.68.0" and dictTools["rustc"] == sExpectedRustc
              and dictTools["cbmc"].split()[0] == "6.11.0", "Actual proof compiler and CBMC versions differ")
    saExpected = SA_HARNESSES if sVariant == "baseline" else (S_MUTANT_HARNESS,)
    dictEncodingEvidence = fdictReadEncodingEvidence(baStdout, baStderr, saExpected)
    dictLoopEvidence = fdictReadLoopBoundEvidence(baStdout, baStderr, sVariant == "baseline")
    iExpected = len(saExpected)
    dictHarnesses = fdictIndexHarnessRows(dictExport["harness_metadata"], "pretty_name", saExpected)
    for dictHarness in dictHarnesses.values():
        fnRequire(dictHarness["crate_name"] == "vaibify_domain"
                  and dictHarness["attributes"]["kind"] == "Proof" and dictHarness["attributes"]["should_panic"] is False
                  and dictHarness["source"]["file"].endswith("src/operationJournal/journalProof.rs"),
                  "Wrong harness/source or should-panic shortcut")
    dictVerification = dictExport["verification_results"]
    dictSummary = dictVerification["summary"]
    fnRequire(all(type(dictSummary[sKey]) is int and dictSummary[sKey] >= 0
              for sKey in ("total_harnesses", "executed", "successful", "failed", "duration_ms")),
              "Typed measured summary counts required")
    fnRequire(dictExport["coverage"]["enabled"] is False, "Unexpected coverage proof mode")
    fnRequire(dictSummary["status"] == "completed"
              and dictSummary["total_harnesses"] == dictSummary["executed"] == iExpected,
              "Partial, empty or interrupted verification is inconclusive")
    dictResults = fdictIndexHarnessRows(dictVerification["results"], "harness_id", saExpected)
    dictProperties = fdictIndexHarnessRows(dictExport["property_details"], "harness_id", saExpected)
    dictErrors = fdictIndexHarnessRows(dictExport["error_details"], "harness_id", saExpected)
    dictCbmc = fdictIndexHarnessRows(dictExport["cbmc"], "harness_id", saExpected)
    listHarnesses = [fdictReadHarness(dictResults[sHarness], dictProperties[sHarness], dictErrors[sHarness],
                 dictCbmc[sHarness], sHarness, sVariant == "baseline") for sHarness in saExpected]
    iFailed = sum(dictHarness["bFailed"] for dictHarness in listHarnesses)
    fnRequire(dictSummary["successful"] == iExpected - iFailed and dictSummary["failed"] == iFailed
              and dictSummary["duration_ms"] == sum(dictResult["duration_ms"] for dictResult in dictResults.values()),
              "Summary disagrees with all selected harness results and durations")
    fnRequire(dictCapture["iExitCode"] == (1 if iFailed else 0), "Exit code disagrees with completed property results")
    iProperties = sum(dictHarness["iProperties"] for dictHarness in listHarnesses)
    listCases = [fdictReadCaseContext(iCase) for iCase in (range(20) if sVariant == "baseline" else (0,))]
    if sVariant == "baseline":
        fnRequire(iFailed == 0, "All20 baseline cases must prove")
        return {"sOutcome": "PASS", "bFiniteBaselineProved": True, "iProperties": iProperties,
                "listConcreteInputs": [], "listCases": listCases, "listHarnesses": listHarnesses, "dictLoopUnwindEvidence": dictLoopEvidence, "dictEncodingEvidence": dictEncodingEvidence}
    if not iFailed:
        return {"sOutcome": "FAIL", "sDisposition": "SURVIVED", "bNamedGuardMutationKilled": False,
                "iProperties": iProperties, "listConcreteInputs": [], "listCases": listCases, "listHarnesses": listHarnesses, "dictLoopUnwindEvidence": dictLoopEvidence, "dictEncodingEvidence": dictEncodingEvidence}
    fnRequire([dictHarness["sHarness"] for dictHarness in listHarnesses if dictHarness["bFailed"]]
              == [S_MUTANT_HARNESS], "Exact guard mutant must fail the already-proved concrete Prepared case00")
    listConcreteInputs = flistReadPlaybackInputs(baStdout)
    fnRequire({listInput[0] for listInput in listConcreteInputs} == {0},
              "Every failed harness requires its own attributable actual case-byte playback")
    return {"sOutcome": "PASS", "bNamedGuardMutationKilled": True, "iProperties": iProperties,
            "listConcreteInputs": listConcreteInputs, "listCases": listCases, "listHarnesses": listHarnesses, "dictLoopUnwindEvidence": dictLoopEvidence, "dictEncodingEvidence": dictEncodingEvidence,
            "listConcreteCases": [fdictReadCaseContext(listInput[0]) for listInput in listConcreteInputs]}


def flistProofArguments(pathTool, pathCopy, pathTarget, pathExport, sVariant="baseline"):
    fnRequire(sVariant in ("baseline", "mutant"), "Only fixed baseline/mutant selectors are allowed")
    saSelected = SA_HARNESSES if sVariant == "baseline" else (S_MUTANT_HARNESS,)
    saPlayback = ["--concrete-playback", "print"] if sVariant == "mutant" else []
    saNativeUnwind = ["--default-unwind", "16"] if sVariant == "mutant" else []
    saLoopBounds = ["--unwindset", ",".join(sIdentifier + ":" + str(iBound)
        for sIdentifier, iBound, _, _, _, _ in TA_BASELINE_LOOP_BOUNDS)] if sVariant == "baseline" else []
    return [str(pathTool / "bin/cargo-kani"), "--manifest-path", str(pathCopy / "rust/vaibify-domain/Cargo.toml"),
            "--package", "vaibify-domain", "--lib",
            *[sArgument for sHarness in saSelected for sArgument in ("--harness", sHarness)],
            "--exact", "--jobs", "1", *saNativeUnwind,
            "--target-dir", str(pathTarget), "-Z", "unstable-options", "-Z", "concrete-playback", "--export-json", str(pathExport),
            "--harness-timeout", "300s", "--output-format", "regular", *saPlayback,
            "--cbmc-args", "--symex-cache-dereferences", "--max-field-sensitivity-array-size", "52",
            *saLoopBounds, "--object-bits", str(I_CBMC_OBJECT_BITS)]


def fdictRequireUniqueJsonKeys(listPairs):
    dictValues = {}
    for sKey, jsonValue in listPairs:
        fnRequire(sKey not in dictValues, "Duplicate JSON evidence key")
        dictValues[sKey] = jsonValue
    return dictValues


def fdictRunVariant(pathTool, pathCopy, pathTarget, pathEvidence, sVariant, dictTools):
    pathExport = pathEvidence / (sVariant + ".kani.json")
    fnRequire(not pathExport.exists(), "Stale proof JSON cannot be reused")
    dictEnvironment = dict(os.environ)
    for sName in ("RUSTUP_TOOLCHAIN", "RUSTC", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTC", "CARGO_BUILD_RUSTC_WRAPPER"):
        dictEnvironment.pop(sName, None)
    dictEnvironment.update(CARGO_NET_OFFLINE="true", CARGO_TARGET_DIR=str(pathTarget), KANI_HOME=str(pathTool / "data"))
    pathLimitReceipt = pathEvidence / (sVariant + ".child-address-space.json")
    fnRequire(not pathLimitReceipt.exists(), "Stale child memory-limit receipt cannot be reused")
    listKaniArguments = flistProofArguments(pathTool, pathCopy, pathTarget, pathExport, sVariant)
    listLaunchArguments = flistBuildProofChildArguments(listKaniArguments, pathLimitReceipt)
    dictCapture = fdictCapture(listLaunchArguments, pathCopy, dictEnvironment, pathEvidence, sVariant,
                              listRequestedKaniArguments=listKaniArguments)
    try:
        dictLimits = json.loads(fbaRead(pathLimitReceipt, 4096), object_pairs_hook=fdictRequireUniqueJsonKeys)
        fnRequireChildLimitReceipt(dictLimits)
        dictExport = json.loads(fbaRead(pathExport, 16777216), object_pairs_hook=fdictRequireUniqueJsonKeys)
        dictAssessment = fdictReadProof(dictExport, dictCapture, sVariant,
            fbaRead(Path(dictCapture["dictStdoutPin"]["sPath"]), 16777216), dictTools["sExpectedRustcVersion"],
            baStderr=fbaRead(Path(dictCapture["dictStderrPin"]["sPath"]), 16777216))
    except (JournalProofError, OSError, ValueError, KeyError, TypeError, AttributeError) as errorEvidence:
        dictAssessment = {"sOutcome": "INCONCLUSIVE", "sReason": type(errorEvidence).__name__ + ": " + str(errorEvidence),
                          "bFiniteBaselineProved": False, "bNamedGuardMutationKilled": False}
    dictAssessment["dictCapture"] = dictCapture
    if pathLimitReceipt.is_file():
        dictAssessment["dictChildAddressSpaceLimitPin"] = fdictPin(pathLimitReceipt)
    if pathExport.is_file():
        dictAssessment["dictExportPin"] = fdictPin(pathExport)
    fnWriteJson(pathEvidence / (sVariant + ".assessment.json"), dictAssessment)
    return dictAssessment


def fnRequireReviewedVendorConfig(baConfig):
    fnRequire(len(baConfig) == 123 and hashlib.sha256(baConfig).hexdigest() ==
              "8b2e27d7d132cce27fe0ff11f7d827576f97cc3d3bbf976cde777122508d297d",
              "Exact reviewed offline/source-replacement config required; raw generated config is provenance only")


def fnMain():
    fnRequire(sys.argv[1:] == [], "This driver has one fixed proof contract and no arbitrary selectors")
    pathRoot = Path(__file__).resolve().parents[1]
    pathTemporary = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True) / "vaibify-journal-proof"
    pathEvidence = pathTemporary / "evidence/transition-proof"
    pathEvidence.mkdir(mode=0o700)
    dictFinal = {"sOutcome": "INCONCLUSIVE", "bFiniteBaselineProved": False, "bNamedGuardMutationKilled": False,
                 "saBaselineHarnesses": list(SA_HARNESSES), "saMutantHarnesses": [S_MUTANT_HARNESS], "iFiniteCaseObligations": 20,
                 "iUnwind": 16, "iConfiguredObjectBits": I_CBMC_OBJECT_BITS, "listBaselineLoopBounds": [{"sLoopId": sIdentifier, "iBound": iBound, "sFunction": sFunction,
                     "sPreparationProvenance": sOrigin, "sSourceSuffix": sSuffix, "iSourceLine": iLine}
                     for sIdentifier, iBound, sFunction, sSuffix, iLine, sOrigin in TA_BASELINE_LOOP_BOUNDS],
                 "listMutantLoopBounds": [], "iInvocationTimeoutSeconds": 300,
                 "iHarnessTimeoutSeconds": 300, "iSequentialJobs": 1,
                 "sScope": "Twenty measured fixed typed baseline harnesses (4singles+16doubles), each with its unrestricted byte-index field oracle, four states; one300-second total baseline invocation; no parser/wire/FS/concurrency/native-authority proof"}
    try:
        pathCheckout = pathTemporary.parent / "vaibify-coordinator-proof/checkout-commit.txt"
        sCheckout = fbaRead(pathCheckout, 128).decode("ascii").strip()
        fnRequire(re.fullmatch("[0-9a-f]{40}", sCheckout) is not None, "Missing actual checked-out Git identity")
        dictFinal["sActualCheckoutCommit"] = sCheckout
        dictFinal["dictCheckoutCapturePin"] = fdictPin(pathCheckout)
        dictSource = fdictSnapshot(pathRoot)
        for sName, sHash in DICT_FIXED_SOURCE.items():
            fnRequire(dictSource[sName]["sSha256"] == sHash, "Proof source differs from reviewed finite contract")
        fnRequireReviewedVendorConfig(fbaRead(pathRoot / ".cargo/config.toml"))
        fnReportPhase("tool-verification", "begin")
        dictTools = fdictCheckTools(pathTemporary / "tool", pathEvidence)
        fnWriteJson(pathEvidence / "actual-proof-tools.json", dictTools)
        fnReportPhase("tool-verification", "end")
        fnWriteJson(pathEvidence / "source-before.json", dictSource)
        pathWork = pathTemporary / "transition-work"
        pathWork.mkdir(mode=0o700)
        pathBaseline = pathWork / "baseline"
        pathMutant = pathWork / "mutant"
        fnReportPhase("source-copy", "begin")
        fnCopySource(pathRoot, pathBaseline, dictSource)
        fnCopySource(pathRoot, pathMutant, dictSource)
        pathMutation = pathMutant / S_TRANSITIONS
        sOriginal = fbaRead(pathMutation).decode("utf-8")
        sMutated = fsMutateCancelGuard(sOriginal)
        fnWrite(pathEvidence / "journalProof.rs", fbaRead(pathRoot / S_PROOF))
        fnWrite(pathEvidence / "journalTransitions.original.rs", sOriginal.encode("utf-8"))
        fnWrite(pathEvidence / "journalTransitions.mutant.rs", sMutated.encode("utf-8"))
        with pathMutation.open("wb") as fileMutation:
            fileMutation.write(sMutated.encode("utf-8"))
        fnWriteJson(pathEvidence / "exact-mutation.json", {"sSource": S_TRANSITIONS, "sFunction": "fnRequireCancelInFlight", "sOld": S_GUARD, "sNew": S_MUTANT,
            "sOriginalSha256": hashlib.sha256(sOriginal.encode()).hexdigest(), "sMutantSha256": hashlib.sha256(sMutated.encode()).hexdigest()})
        fnReportPhase("source-copy", "end")
        fnReportPhase("baseline", "begin")
        dictFinal["dictBaseline"] = fdictRunVariant(pathTemporary / "tool", pathBaseline, pathWork / "baseline-target", pathEvidence, "baseline", dictTools)
        fnReportPhase("baseline", "end")
        if dictFinal["dictBaseline"]["sOutcome"] == "PASS":
            fnReportPhase("mutant", "begin")
            dictFinal["dictMutant"] = fdictRunVariant(pathTemporary / "tool", pathMutant, pathWork / "mutant-target", pathEvidence, "mutant", dictTools)
            fnReportPhase("mutant", "end")
        else:
            fnReportPhase("mutant", "not-run")
        fnReportPhase("final-reverification", "begin")
        fnRequire(fdictCheckTools(pathTemporary / "tool", pathEvidence) == dictTools, "Proof tools changed during baseline/mutant pair")
        dictAfter = fdictSnapshot(pathRoot)
        fnWriteJson(pathEvidence / "source-after.json", dictAfter)
        fnRequire(dictAfter == dictSource, "Original source/lock/vendor changed during proof")
        for pathCopy, bMutated in ((pathBaseline, False), (pathMutant, True)):
            dictCopy = fdictSnapshot(pathCopy)
            fnRequire(set(dictCopy) == set(dictSource), "Copied proof source roster changed")
            for sName, dictPin in dictCopy.items():
                sExpectedHash = hashlib.sha256(sMutated.encode()).hexdigest() if bMutated and sName == S_TRANSITIONS else dictSource[sName]["sSha256"]
                fnRequire(dictPin["sSha256"] == sExpectedHash, "Copied source/lock/vendor changed beyond exact mutant")
        fnReportPhase("final-reverification", "end")
        dictFinal["bFiniteBaselineProved"] = dictFinal["dictBaseline"]["sOutcome"] == "PASS"
        dictFinal["bNamedGuardMutationKilled"] = dictFinal.get("dictMutant", {}).get("sOutcome") == "PASS"
        if dictFinal["bFiniteBaselineProved"] and dictFinal["bNamedGuardMutationKilled"]:
            dictFinal["sOutcome"] = "PASS"
        elif dictFinal.get("dictMutant", {}).get("sOutcome") == "FAIL":
            dictFinal["sOutcome"] = "FAIL"
    except (JournalProofError, OSError, ValueError, KeyError, TypeError) as errorProof:
        dictFinal["sReason"] = type(errorProof).__name__ + ": " + str(errorProof)
    finally:
        fnWriteJson(pathEvidence / "assessment.json", dictFinal)
    print(json.dumps(dictFinal, sort_keys=True))
    if dictFinal["sOutcome"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    fnMain()
