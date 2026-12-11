"""Check four partitioned universal finite20-context Kani harnesses and one exact guard mutant.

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

SA_DIAGNOSTIC_HARNESSES = tuple("operationJournal::journalProof::fnCancelBaselineCase" + str(iCase).zfill(2)
    for iCase in range(20))
S_UNIVERSAL_HARNESS = "operationJournal::journalProof::fnCancelBaselineUniversal"
SA_HARNESSES = (
    "operationJournal::journalProof::fnCancelBaselineGroupZero",
    "operationJournal::journalProof::fnCancelBaselineGroupOne",
    "operationJournal::journalProof::fnCancelBaselineGroupTwo",
    "operationJournal::journalProof::fnCancelBaselineGroupThree",
)
DICT_GROUP_CONTEXTS = {
    SA_HARNESSES[0]: (0, 4, 8, 12, 16),
    SA_HARNESSES[1]: (1, 5, 9, 13, 17),
    SA_HARNESSES[2]: (2, 6, 10, 14, 18),
    SA_HARNESSES[3]: (3, 7, 11, 15, 19),
}
DICT_GROUP_SOURCE_LINES = {
    'operationJournal::journalProof::fnCancelBaselineGroupZero': {
        'iDomainLine': 1124,
        'iaCoverFirstLines': (1045, 1059, 1073, 1087, 1101),
        'iaCaseEndLines': (1154, 1155, 1156, 1157, 1158),
    },
    'operationJournal::journalProof::fnCancelBaselineGroupOne': {
        'iDomainLine': 1244,
        'iaCoverFirstLines': (1165, 1179, 1193, 1207, 1221),
        'iaCaseEndLines': (1274, 1275, 1276, 1277, 1278),
    },
    'operationJournal::journalProof::fnCancelBaselineGroupTwo': {
        'iDomainLine': 1364,
        'iaCoverFirstLines': (1285, 1299, 1313, 1327, 1341),
        'iaCaseEndLines': (1394, 1395, 1396, 1397, 1398),
    },
    'operationJournal::journalProof::fnCancelBaselineGroupThree': {
        'iDomainLine': 1484,
        'iaCoverFirstLines': (1405, 1419, 1433, 1447, 1461),
        'iaCaseEndLines': (1514, 1515, 1516, 1517, 1518),
    },
}
DICT_COMMON_ASSERTION_LOCATIONS = {
    'cancel-preserves-operation-identity': ((105, 5),),
    'cancel-preserves-record-state': ((107, 5),),
    'cancel-preserves-required-metadata': ((108, 5),),
    'cancel-preserves-optional-metadata': ((112, 5),),
    'cancel-preserves-holder-identity': ((116, 5),),
    'cancel-preserves-absent-holder-fields': ((121, 5),),
    'cancel-preserves-whole-field-set': ((131, 5),),
    'cancel-preserves-field-order': ((151, 9), (154, 13)),
    'cancel-preserves-record-count': ((165, 5),),
    'cancel-comparison-rejects-wrong-final-codepoint': ((196, 9),),
    'cancel-preserves-write-intent': ((210, 9),),
    'cancel-requires-in-flight': ((216, 9),),
}
S_MUTANT_HARNESS = "operationJournal::journalProof::fnCancelCase00"
S_COMPARISON_COVER = "cancel-comparison-index-12-entered"
SA_CONTEXT_COMPARISON_COVERS = tuple("cancel-case-" + str(iCase).zfill(2)
    + "-comparison-index-12-entered" for iCase in range(20))
TA_CONTEXT_FIELD_COVERS = tuple(tuple("cancel-case-" + str(iCase).zfill(2)
    + "-field-index-" + str(iField) + "-entered" for iField in range(7)) for iCase in range(20))
S_COMPARISON_ASSERTION = "cancel-comparison-rejects-wrong-final-codepoint"
S_PROOF = "rust/vaibify-domain/src/operationJournal/journalProof.rs"
S_TRANSITIONS = "rust/vaibify-domain/src/operationJournal/journalTransitions.rs"
S_BUNDLE_SHA256 = "32e2b484d73ede0bbf64a2cf0879c4259422497d8aec4ee67d448de9ae7843d3"
S_GUARD = "        if recordOperation.recordState != RecordState::InFlight { return Err(JournalMutationRefusal::NotInFlight); }"
S_MUTANT = "        if false { return Err(JournalMutationRefusal::NotInFlight); }"
DICT_FIXED_SOURCE = {
    S_PROOF: "d72d9397430260e2de6d52258f1c0bca007071f0b48a5b05655e6c43dbcd34df",
    S_TRANSITIONS: "4e2dcdc36686caeaaa4d46fbb904ebfe4b2d9f08142c6de7b88bab753c7eb2b0",
    "rust/vaibify-domain/src/operationJournal/journalDecisions.rs": "74d0d61b67dd97106c9b833de2f79465ae75f50f7a7f8d8601f4b31fa16d92d8",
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
I_MAXIMUM_MODEL_FILE_BYTES = 67108864
I_MAXIMUM_MODEL_BUNDLE_BYTES = 67108864
I_MAXIMUM_MODEL_MANIFEST_BYTES = 262144
I_MAXIMUM_MODEL_DIRECTORY_ENTRIES = 4096
# These same-toolchain symbols are predictions for the field-tag source.
# Exact current-run rows remain mandatory; this provenance is not an observation.
TA_BASELINE_LOOP_BOUNDS = (
    ("_RINvXs2J_NtNtCs8xvirJzNMvV_4core5slice4iterINtB7_4IterNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordENtNtNtNtBb_4iter6traits8iterator8Iterator4findNCNvMs5_NtBS_18journalTransitionsNtBS_9JournalV126frecordApplyPureTransition0EBU_.0", 3, "<core::slice::Iter<'_, operationJournal::JournalRecord> as core::iter::Iterator>::find::<{closure@rust/vaibify-domain/src/operationJournal/journalTransitions.rs:260:67: 260:84}>", "/core/src/slice/iter/macros.rs", 343, "UNOBSERVED_PARTITIONED_SOURCE_CANDIDATE"),
    ("_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0", 3, "<operationJournal::JournalRecord as alloc::slice::<impl [T]>::to_vec_in::ConvertVec>::to_vec::<alloc::alloc::Global>", "/alloc/src/slice.rs", 430, "UNOBSERVED_PARTITIONED_SOURCE_CANDIDATE"),
    ("_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordEBG_.0", 3, "core::ptr::drop_glue::<[operationJournal::JournalRecord]>", "/core/src/ptr/mod.rs", 848, "UNOBSERVED_PARTITIONED_SOURCE_CANDIDATE"),
    ("memcmp.0", 5, "memcmp", "<builtin-library-memcmp>", 25, "UNOBSERVED_PARTITIONED_SOURCE_CANDIDATE"),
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
    fnRequire(not bBaseline or (len({tLoop[0] for tLoop in TA_BASELINE_LOOP_BOUNDS}) == len(TA_BASELINE_LOOP_BOUNDS)
              and len({tLoop[2] for tLoop in TA_BASELINE_LOOP_BOUNDS}) == len(TA_BASELINE_LOOP_BOUNDS)),
              "Fixed targeted loop IDs and functions must be unique")
    dictObserved = {sIdentifier: {"sLoopId": sIdentifier, "iConfiguredBound": iBound,
        "sExpectedFunction": sFunction, "sSourceSuffix": sSuffix, "iSourceLine": iLine,
        "sPreparationProvenance": sOrigin, "sColumnPolicy": "ABSENT" if sIdentifier == "memcmp.0" else "REQUIRED",
        "iObservedStatusRows": 0,
        "iMaximumObservedIteration": None, "optionaliReportedMaximum": None, "bEffectiveCutObserved": False}
        for sIdentifier, iBound, sFunction, sSuffix, iLine, sOrigin in TA_BASELINE_LOOP_BOUNDS}
    dictFunctions = {sFunction: sIdentifier for sIdentifier, _, sFunction, _, _, _ in TA_BASELINE_LOOP_BOUNDS}
    for sLine in (baStdout + b"\n" + baStderr).decode("utf-8").splitlines():
        fnRequire(not ("loop identifier " in sLine and any(sWarning in sLine for sWarning in (
            "for non-existent function provided with unwindset", "provided with unwindset does not match any loop",
            "provided with unwindset is ambiguous"))), "Unknown or ambiguous per-loop unwind selector is inconclusive")
        if not bBaseline:
            continue
        matchStatus = re.fullmatch(r"(Unwinding|Not unwinding) loop (\S+) iteration (\d+)(?: \((\d+) max\))? file (.+) line (\d+)(?: column (\d+))? function (.+) thread \d+", sLine)
        if matchStatus is None:
            fnRequire(not (sLine.startswith(("Unwinding loop ", "Not unwinding loop "))
                and any(sIdentifier in sLine or sFunction in sLine for sIdentifier, _, sFunction, _, _, _ in TA_BASELINE_LOOP_BOUNDS)),
                "Unrecognized targeted loop status format")
            continue
        sIdentifier = matchStatus[2]
        sFunction = matchStatus[8]
        if sIdentifier not in dictObserved and sFunction not in dictFunctions:
            continue
        fnRequire(sIdentifier in dictObserved and dictFunctions.get(sFunction) == sIdentifier,
                  "Targeted loop ID/type differs from the reviewed fixed profile")
        dictLoop = dictObserved[sIdentifier]
        bBuiltin = sIdentifier == "memcmp.0"
        fnRequire((matchStatus[7] is None if bBuiltin else matchStatus[7] is not None),
                  "Only the fixed builtin loop must omit its source column")
        fnRequire((matchStatus[5] == dictLoop["sSourceSuffix"] if bBuiltin
                   else matchStatus[5].endswith(dictLoop["sSourceSuffix"]))
                  and int(matchStatus[6]) == dictLoop["iSourceLine"],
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
              "All four targeted loops require actual same-run ID/type/status observations")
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


def fnRequireCompleteCaseEvidence(listChecks, bCompleted, iaCases, bBaseline, sHarness):
    listCovers = [dictCheck for dictCheck in listChecks if dictCheck["category"] == "cover"]
    if bBaseline:
        dictLines = DICT_GROUP_SOURCE_LINES[sHarness]
        listExpectedCovers = [sCover for iCase in iaCases for sCover in (
            SA_CASE_COVERS[iCase], SA_CONTEXT_COMPARISON_COVERS[iCase], *TA_CONTEXT_FIELD_COVERS[iCase])]
        dictCoverLines = {sCover: str(iFirstLine + iOffset) for iCaseIndex, iFirstLine in enumerate(dictLines["iaCoverFirstLines"])
            for iOffset, sCover in enumerate(listExpectedCovers[iCaseIndex * 9:(iCaseIndex + 1) * 9])}
    setExpectedCovers = {SA_CASE_COVERS[iCase] for iCase in iaCases}
    if bBaseline:
        fnRequire(sHarness in DICT_GROUP_CONTEXTS and iaCases == list(DICT_GROUP_CONTEXTS[sHarness]),
                  "Each partitioned baseline must cover exactly its five literal contexts")
        setExpectedCovers.update(SA_CONTEXT_COMPARISON_COVERS[iCase] for iCase in iaCases)
        setExpectedCovers.update(sCover for iCase in iaCases for sCover in TA_CONTEXT_FIELD_COVERS[iCase])
    fnRequire(len(listCovers) == len(setExpectedCovers)
              and {dictCheck["description"] for dictCheck in listCovers} == setExpectedCovers
              and all(dictCheck["status"] == "Satisfied"
                      and dictCheck["location"]["file"].endswith("src/operationJournal/journalProof.rs")
                      and (not bBaseline or dictCheck.get("function") == sHarness.rsplit("::", 1)[0]
                          + "::fnRequire" + sHarness.rsplit("::", 1)[1].removeprefix("fnCancelBaseline") + "ContextCovers"
                          and dictCheck["location"].get("line") == dictCoverLines.get(dictCheck["description"])
                          and dictCheck["location"].get("column") == "5")
                      for dictCheck in listCovers), "Every exact selected/sibling/presence context must be actually reachable")
    listCaseChecks = [dictCheck for dictCheck in listChecks
                     if fsReadAssertionName(dictCheck["description"]).startswith("cancel-case-")
                     and dictCheck["category"] == "assertion"]
    fnRequire(len(listCaseChecks) == len(iaCases)
              and {fsReadAssertionName(dictCheck["description"]) for dictCheck in listCaseChecks}
                  == {SA_CASE_ASSERTIONS[iCase] for iCase in iaCases}
              and all(dictCheck["status"] == ("Success" if bCompleted else "Unreachable")
                      and dictCheck["location"]["file"].endswith("src/operationJournal/journalProof.rs")
                      and (not bBaseline or dictCheck.get("function") == sHarness
                          and dictCheck["location"].get("line") == str(dictLines["iaCaseEndLines"][iaCases.index(
                              SA_CASE_ASSERTIONS.index(fsReadAssertionName(dictCheck["description"])))])
                          and dictCheck["location"].get("column") == "5")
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
    iaCases = list(DICT_GROUP_CONTEXTS[sHarness]) if bBaseline else [0]
    fnRequireCompleteCaseEvidence(listChecks, not bFailed, iaCases, bBaseline, sHarness)
    setReached = {fsReadAssertionName(dictCheck["description"]) for dictCheck in listChecks
                  if dictCheck["category"] == "assertion" and dictCheck["status"] == "Success"
                  and dictCheck["location"]["file"].endswith("src/operationJournal/journalProof.rs")}
    setRequired = set(SA_REQUIRED_ASSERTIONS[:9])
    if bBaseline:
        fnRequire(sHarness in DICT_GROUP_CONTEXTS, "Only the four actual partitioned baseline harnesses are selected")
        setRequired.update(("cancel-preserves-write-intent", "cancel-requires-in-flight",
                            "cancel-context-domain-complete"))
    elif not bFailed:
        setRequired.add("cancel-requires-in-flight")
    fnRequire(setRequired <= setReached, "Required independent common and state-specific preservation predicates are missing or unreachable")
    if bBaseline:
        for dictCheck in listChecks:
            sName = fsReadAssertionName(dictCheck["description"])
            if dictCheck["category"] == "assertion" and sName in setRequired | {S_COMPARISON_ASSERTION}:
                tLocation = (dictCheck["location"].get("line"), dictCheck["location"].get("column"))
                taExpected = ((DICT_GROUP_SOURCE_LINES[sHarness]["iDomainLine"], 5),) if sName == "cancel-context-domain-complete" else DICT_COMMON_ASSERTION_LOCATIONS[sName]
                fnRequire(tLocation in {(str(iLine), str(iColumn)) for iLine, iColumn in taExpected}
                          and (sName != "cancel-context-domain-complete" or dictCheck.get("function") == sHarness),
                          "Required assertion source location does not belong to this physical proof")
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
                      and (dictCheck["location"].get("line"), dictCheck["location"].get("column")) in {
                          (str(iLine), str(iColumn)) for iLine, iColumn in DICT_COMMON_ASSERTION_LOCATIONS["cancel-requires-in-flight"]}
                      for dictCheck in listFailed),
                  "Unrelated panic, memory, arithmetic or unwind failure is not the guard counterexample")
    dictHarness = {"sHarness": sHarness, "bFailed": bFailed, "iProperties": len(listChecks),
        "iMeasuredDurationMilliseconds": dictResult["duration_ms"]}
    if bBaseline:
        dictHarness["listCaseEvidence"] = [{"dictCaseContext": fdictReadCaseContext(iCase),
            "listCoverProperties": [{"iPropertyId": dictCheck["id"],
                "dictPropertyIdentity": {"sHarness": sHarness, "iPropertyId": dictCheck["id"]},
                "sDescription": dictCheck["description"], "sStatus": dictCheck["status"],
                "dictSourceLocation": dictCheck["location"]}
                for dictCheck in listChecks if dictCheck["category"] == "cover"
                and dictCheck["description"].startswith("cancel-case-" + str(iCase).zfill(2) + "-")]}
            for iCase in iaCases]
    else:
        dictHarness["dictCaseContext"] = fdictReadCaseContext(0)
    return dictHarness


def ftReadHarnessRawEvidence(baStdout, baStderr, saExpected, bBaseline):
    fdictReadLoopBoundEvidence(baStdout, baStderr, False)
    dictSections = {}
    for sStream, baStream in (("stdout", baStdout), ("stderr", baStderr)):
        sCurrentHarness = None
        for sLine in baStream.decode("utf-8").splitlines():
            matchHarness = re.fullmatch(r"Checking harness (.+)\.\.\.", sLine)
            if sLine.startswith("Checking harness "):
                fnRequire(matchHarness is not None, "Malformed actual CBMC harness section")
                sCurrentHarness = matchHarness[1]
                fnRequire(sCurrentHarness in saExpected and sCurrentHarness not in dictSections,
                          "Missing, duplicate or unrelated actual CBMC harness section")
                dictSections[sCurrentHarness] = {"sHarness": sCurrentHarness,
                    "sStream": sStream, "sObservedHeader": None, "listLines": []}
            bEncoding = sLine.startswith("Running with ") and ("object bits" in sLine or "offset bits" in sLine)
            bTargetStatus = sLine.startswith(("Unwinding loop ", "Not unwinding loop ")) and any(
                sIdentifier in sLine or sFunction in sLine for sIdentifier, _, sFunction, _, _, _ in TA_BASELINE_LOOP_BOUNDS)
            fnRequire(not (bEncoding or bTargetStatus) or sCurrentHarness in dictSections,
                      "Unattributed actual CBMC object/offset encoding header or targeted loop status")
            if bEncoding:
                fnRequire(dictSections[sCurrentHarness]["sObservedHeader"] is None
                          and sLine == "Running with 12 object bits, 52 offset bits (user-specified)",
                          "Missing, duplicate, contradictory or unattributed actual CBMC object/offset encoding header")
                dictSections[sCurrentHarness]["sObservedHeader"] = sLine
            if sCurrentHarness is not None:
                dictSections[sCurrentHarness]["listLines"].append(sLine)
    fnRequire(set(dictSections) == set(saExpected)
              and all(dictSections[sHarness]["sObservedHeader"] is not None for sHarness in saExpected),
              "Missing actual CBMC object/offset encoding header for a selected harness")
    dictEncoding = {"iObjectBits": 12, "iOffsetBits": 52, "listHarnesses": [
        {sKey: dictSections[sHarness][sKey] for sKey in ("sHarness", "sStream", "sObservedHeader")}
        for sHarness in saExpected]}
    if not bBaseline:
        return dictEncoding, fdictReadLoopBoundEvidence(b"", b"", False)
    listLoops = [{"sHarness": sHarness, "sStream": dictSections[sHarness]["sStream"],
        "dictLoopUnwindEvidence": fdictReadLoopBoundEvidence(
            ("\n".join(dictSections[sHarness]["listLines"]) + "\n").encode("utf-8"), b"")}
        for sHarness in saExpected]
    return dictEncoding, {"iConfiguredDefaultUnwind": 16, "listHarnesses": listLoops,
        "sLimit": "Each loop profile is derived only from its own same-stream Checking harness section and encoding header; no aggregate or cross-harness/cross-stream observations."}


def fdictReadEncodingEvidence(baStdout, baStderr, saExpected):
    return ftReadHarnessRawEvidence(baStdout, baStderr, saExpected, False)[0]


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
    fnRequire(tuple(DICT_GROUP_CONTEXTS) == SA_HARNESSES
              and all(len(iaCases) == len(set(iaCases)) == 5 for iaCases in DICT_GROUP_CONTEXTS.values())
              and sorted(iCase for iaCases in DICT_GROUP_CONTEXTS.values() for iCase in iaCases) == list(range(20)),
              "The four fixed groups must form a disjoint complete twenty-context partition")
    saExpected = SA_HARNESSES if sVariant == "baseline" else (S_MUTANT_HARNESS,)
    dictEncodingEvidence, dictLoopEvidence = ftReadHarnessRawEvidence(
        baStdout, baStderr, saExpected, sVariant == "baseline")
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
        fnRequire(iFailed == 0, "All four partitioned baselines must prove twenty disjoint contexts and180covers")
        return {"sOutcome": "PASS", "sEvidenceSchema": "PARTITIONED_UNIVERSAL_FINITE_CONTEXT_V1",
                "sCaseEvidenceScope": "TWENTY_CONTEXT_OBLIGATIONS_WITHIN_FOUR_ACTUAL_HARNESSES",
                "bFiniteBaselineProved": True, "iProperties": iProperties,
                "listConcreteInputs": [], "listCases": listCases, "listHarnesses": listHarnesses, "dictLoopUnwindEvidence": dictLoopEvidence, "dictEncodingEvidence": dictEncodingEvidence}
    if not iFailed:
        return {"sOutcome": "FAIL", "sEvidenceSchema": "NAMED_GUARD_CASE00_V1",
                "sDisposition": "SURVIVED", "bNamedGuardMutationKilled": False,
                "iProperties": iProperties, "listConcreteInputs": [], "listCases": listCases, "listHarnesses": listHarnesses, "dictLoopUnwindEvidence": dictLoopEvidence, "dictEncodingEvidence": dictEncodingEvidence}
    fnRequire([dictHarness["sHarness"] for dictHarness in listHarnesses if dictHarness["bFailed"]]
              == [S_MUTANT_HARNESS], "Exact guard mutant must fail the already-proved concrete Prepared case00")
    listConcreteInputs = flistReadPlaybackInputs(baStdout)
    fnRequire({listInput[0] for listInput in listConcreteInputs} == {0},
              "Every failed harness requires its own attributable actual case-byte playback")
    return {"sOutcome": "PASS", "sEvidenceSchema": "NAMED_GUARD_CASE00_V1",
            "bNamedGuardMutationKilled": True, "iProperties": iProperties,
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


def ftReadModelData(pathFile, pathRoot, iMaximum):
    fnRequire(pathFile.is_absolute() and pathRoot.is_absolute() and pathFile.is_relative_to(pathRoot)
              and ".." not in pathFile.parts and type(iMaximum) is int and 0 <= iMaximum <= I_MAXIMUM_MODEL_FILE_BYTES,
              "Model DATA must remain inside its fixed absolute root")
    tFields = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
    iDirectory = os.open(pathFile.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for sPart in pathFile.parts[1:-1]:
            iNext = os.open(sPart, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=iDirectory)
            os.close(iDirectory)
            iDirectory = iNext
        iInput = os.open(pathFile.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=iDirectory)
        with os.fdopen(iInput, "rb") as fileInput:
            tBefore = os.fstat(fileInput.fileno())
            fnRequire(stat.S_ISREG(tBefore.st_mode) and tBefore.st_nlink == 1, "Model DATA must be regular and have one link")
            if tBefore.st_size > iMaximum:
                raise OverflowError("Model DATA size " + str(tBefore.st_size) + " exceeds read allowance " + str(iMaximum))
            baContent = fileInput.read(iMaximum + 1)
            tAfter = os.fstat(fileInput.fileno())
            tNamed = os.stat(pathFile.name, dir_fd=iDirectory, follow_symlinks=False)
        fnRequire(len(baContent) == tBefore.st_size and len(baContent) <= iMaximum
                  and all(getattr(tBefore, sField) == getattr(tAfter, sField) == getattr(tNamed, sField)
                          for sField in tFields), "Model DATA changed during the read")
        return baContent, {"sPath": str(pathFile), "iBytes": len(baContent),
            "sSha256": hashlib.sha256(baContent).hexdigest(), "dictMetadata": {sField: getattr(tBefore, sField) for sField in tFields}}
    finally:
        os.close(iDirectory)


def fdictWriteModelData(pathDirectory, iDirectory, sName, baContent):
    fnRequire(re.fullmatch(r"(?:[0-9]{3}\.bin|manifest\.json)", sName) is not None,
              "Only fixed flat model DATA names")
    tOpened = os.fstat(iDirectory)
    tNamed = pathDirectory.lstat()
    fnRequire(stat.S_ISDIR(tOpened.st_mode) and stat.S_IMODE(tOpened.st_mode) == 0o700
              and all(getattr(tOpened, sField) == getattr(tNamed, sField)
                      for sField in ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid")), "Model destination identity changed")
    iOutput = os.open(sName, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=iDirectory)
    with os.fdopen(iOutput, "wb") as fileOutput:
        fileOutput.write(baContent)
        fileOutput.flush()
        os.fsync(fileOutput.fileno())
        tWritten = os.fstat(fileOutput.fileno())
        fnRequire(stat.S_ISREG(tWritten.st_mode) and tWritten.st_nlink == 1
                  and stat.S_IMODE(tWritten.st_mode) == 0o600 and tWritten.st_size == len(baContent), "Exact private model DATA output")
    baSaved, dictSaved = ftReadModelData(pathDirectory / sName, pathDirectory, len(baContent))
    fnRequire(baSaved == baContent and dictSaved["dictMetadata"]["st_dev"] == tWritten.st_dev
              and dictSaved["dictMetadata"]["st_ino"] == tWritten.st_ino, "Model DATA saved readback differs")
    return dictSaved


def fdictSelectStartedBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture):
    fnRequire(dictCapture.get("sCwd") == str(pathCopy), "Model metadata resolves against the actual capture working directory")
    pathStdout = pathEvidence / "baseline.stdout.bin"
    baStdout, dictStdout = ftReadModelData(pathStdout, pathEvidence, min(16777216, I_MAXIMUM_MODEL_FILE_BYTES))
    fnRequire(dictCapture.get("dictStdoutPin") == {sKey: dictStdout[sKey] for sKey in ("sPath", "iBytes", "sSha256")},
              "Model selection requires the exact captured stdout bytes")
    sStdout = baStdout.decode("utf-8", "strict")
    listHeaders = list(re.finditer(r"^Checking harness (\S+)\.\.\.$", sStdout, re.MULTILINE))
    fnRequire(bool(listHeaders) and listHeaders[0][1] in SA_HARNESSES, "First actual started harness must be a baseline identity")
    sHarness = listHeaders[0][1]
    sSection = sStdout[listHeaders[0].end():listHeaders[1].start() if len(listHeaders) > 1 else len(sStdout)]
    listModels = re.findall(r"^Reading GOTO program from file ([^\r\n]+)$", sSection, re.MULTILINE)
    fnRequire(len(listModels) == 1, "First started baseline must name exactly one actual CBMC input")
    pathModel = Path(listModels[0])
    fnRequire(pathModel.is_absolute() and pathModel.is_relative_to(pathTarget) and ".." not in pathModel.parts
              and pathTarget.resolve(strict=True) == pathTarget, "Actual model path must remain in the fixed real target")
    fnRequire(pathModel.parent.resolve(strict=True) == pathModel.parent, "No actual model directory symlinks")
    tModel = pathModel.lstat()
    fnRequire(stat.S_ISREG(tModel.st_mode) and tModel.st_nlink == 1, "Actual model must be a regular single-link file")
    return {"sHarness": sHarness, "sModelPath": str(pathModel)}


def fdictJoinBaselineModelMetadata(pathTarget, pathCopy, dictSelection):
    sHarness = dictSelection["sHarness"]
    pathModel = Path(dictSelection["sModelPath"])
    listMatches = []
    iEntries = 0
    iMetadataBytes = 0
    pathDirectory = pathModel.parent
    while pathDirectory.is_relative_to(pathTarget):
        fnRequire(pathDirectory.resolve(strict=True) == pathDirectory, "No model metadata directory symlinks")
        listMetadata = []
        for pathEntry in pathDirectory.iterdir():
            iEntries += 1
            fnRequire(iEntries <= I_MAXIMUM_MODEL_DIRECTORY_ENTRIES, "Model metadata discovery exceeds its finite entry bound")
            if pathEntry.name.endswith(".kani-metadata.json"):
                listMetadata.append(pathEntry)
        for pathMetadata in sorted(listMetadata):
            baMetadata, dictMetadataPin = ftReadModelData(pathMetadata, pathTarget,
                min(8388608, I_MAXIMUM_MODEL_FILE_BYTES, I_MAXIMUM_MODEL_BUNDLE_BYTES - iMetadataBytes))
            iMetadataBytes += len(baMetadata)
            dictMetadata = json.loads(baMetadata, object_pairs_hook=fdictRequireUniqueJsonKeys)
            fnRequire(type(dictMetadata) is dict, "Kani model metadata must be an object")
            if dictMetadata.get("crate_name") != "vaibify_domain":
                continue
            listHarnesses = dictMetadata.get("proof_harnesses")
            fnRequire(type(listHarnesses) is list and len(listHarnesses) <= 64, "Finite domain proof metadata required")
            for dictHarness in listHarnesses:
                fnRequire(type(dictHarness) is dict, "Typed model harness metadata required")
                if dictHarness.get("pretty_name") != sHarness:
                    continue
                fnRequire(type(dictHarness.get("goto_file")) is str and type(dictHarness.get("mangled_name")) is str
                          and 0 < len(dictHarness["mangled_name"]) <= 4096 and 0 < len(dictHarness["goto_file"]) <= 4096,
                          "Actual bounded metadata model path and mangled identity required")
                pathPrelink = Path(dictHarness["goto_file"])
                if not pathPrelink.is_absolute():
                    pathPrelink = pathCopy / pathPrelink
                fnRequire(pathPrelink.is_relative_to(pathTarget) and ".." not in pathPrelink.parts
                          and pathPrelink.name.endswith(".symtab.out")
                          and pathPrelink.with_suffix("").with_suffix(".out") == pathModel,
                          "Tagged SymTabGoto-to-Goto relationship must match the actual CBMC input")
                listMatches.append({"sHarness": sHarness, "dictHarnessMetadata": {sKey: dictHarness[sKey]
                    for sKey in ("pretty_name", "mangled_name", "goto_file")},
                    "sModelPath": str(pathModel), "sPrelinkPath": str(pathPrelink),
                    "sMetadataPath": str(pathMetadata), "dictMetadataPin": dictMetadataPin})
        if pathDirectory == pathTarget:
            break
        pathDirectory = pathDirectory.parent
    fnRequire(len(listMatches) == 1, "Exactly one actual metadata mapping must identify the started baseline model")
    return listMatches[0]


def fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, sOutcome):
    dictDiagnostic = {"sState": "MODEL_DATA_NOT_RETAINED", "bProofCredit": False, "bRuntimeSsaCaptured": False,
        "iMaximumFileBytes": I_MAXIMUM_MODEL_FILE_BYTES, "iMaximumBundleBytes": I_MAXIMUM_MODEL_BUNDLE_BYTES,
        "listFiles": [], "dictContextPins": {}, "bManifestWritten": False,
        "bMetadataIdentityVerified": False, "sMetadataState": "NOT_ATTEMPTED",
        "sScope": "Settled static model/type/allocation-expression DATA; not a historical byte snapshot or runtime SSA/alias evidence"}
    if sOutcome not in ("FAIL", "INCONCLUSIVE") or not (dictCapture.get("bDirectChildReaped") is True
            and dictCapture.get("bOwnedProcessGroupAbsent") is True and dictCapture.get("saCleanupErrors") == []):
        dictDiagnostic["sReason"] = "Only known-settled baseline NONPASS may retain diagnostic DATA"
        return dictDiagnostic
    pathData = pathEvidence / "baseline.model-data"
    iDirectory = None
    try:
        fnRequire(pathEvidence.resolve(strict=True) == pathEvidence, "Canonical real evidence destination required")
        pathData.mkdir(mode=0o700)
        iDirectory = os.open(pathData, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        for sName in ("baseline.capture.json", "source-before.json", "actual-proof-tools.json", "journalProof.rs"):
            baContext, dictPin = ftReadModelData(pathEvidence / sName, pathEvidence, I_MAXIMUM_MODEL_FILE_BYTES)
            if sName == "baseline.capture.json":
                fnRequire(json.loads(baContext, object_pairs_hook=fdictRequireUniqueJsonKeys) == dictCapture,
                          "Actual capture receipt and model-retention input differ")
            dictDiagnostic["dictContextPins"][sName] = dictPin
        dictSelection = fdictSelectStartedBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture)
        dictDiagnostic["dictSelection"] = dictSelection
        listFiles = [("instrumented-cbmc-input", Path(dictSelection["sModelPath"]), True)]
        try:
            dictSelection = fdictJoinBaselineModelMetadata(pathTarget, pathCopy, dictSelection)
            dictDiagnostic.update(dictSelection=dictSelection, bMetadataIdentityVerified=True, sMetadataState="VERIFIED_UNIQUE_JOIN")
            pathPrelink = Path(dictSelection["sPrelinkPath"])
            listFiles += [("prelink-symbol-table", pathPrelink, True),
                          ("harness-metadata", Path(dictSelection["sMetadataPath"]), True)]
            listFiles += [("optional-" + sSuffix, pathPrelink.with_suffix("").with_suffix("." + sSuffix), False)
                          for sSuffix in ("symtab.json", "type_map.json", "pretty_name_map.json", "restrictions.json")]
        except (JournalProofError, OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as errorMetadata:
            dictDiagnostic.update(sMetadataState="UNRESOLVED", sMetadataFailureReason=type(errorMetadata).__name__ + ": " + str(errorMetadata))
        iRetainedBytes = 0
        iReservedBytes = min(I_MAXIMUM_MODEL_MANIFEST_BYTES, I_MAXIMUM_MODEL_BUNDLE_BYTES)
        for iIndex, (sRole, pathInput, bRequired) in enumerate(listFiles):
            dictFile = {"sRole": sRole, "sSourcePath": str(pathInput), "bRequired": bRequired, "sState": "NOT_RETAINED",
                        "sSavedName": str(iIndex).zfill(3) + ".bin", "bWriteAttempted": False}
            dictDiagnostic["listFiles"].append(dictFile)
            try:
                baContent, dictOrigin = ftReadModelData(pathInput, pathTarget,
                    min(I_MAXIMUM_MODEL_FILE_BYTES, I_MAXIMUM_MODEL_BUNDLE_BYTES - iReservedBytes))
                if sRole == "harness-metadata":
                    fnRequire(dictOrigin == dictSelection["dictMetadataPin"], "Model metadata changed after its identity join")
                dictFile["dictSourcePin"] = dictOrigin
                iReservedBytes += len(baContent)
                dictFile["bWriteAttempted"] = True
                dictFile["dictSavedPin"] = fdictWriteModelData(pathData, iDirectory, dictFile["sSavedName"], baContent)
                dictFile["sState"] = "RETAINED"
                iRetainedBytes += len(baContent)
            except FileNotFoundError as errorMissing:
                dictFile.update(sState="MISSING", sReason=str(errorMissing))
            except OverflowError as errorLimit:
                dictFile.update(sState="OVERSIZE", sReason=str(errorLimit))
            except (JournalProofError, OSError, ValueError, TypeError) as errorCopy:
                dictFile.update(sState="REFUSED_OR_COPY_ERROR", sReason=type(errorCopy).__name__ + ": " + str(errorCopy))
        dictDiagnostic["iRetainedBytes"] = iRetainedBytes
        dictDiagnostic["iReservedBytesIncludingManifest"] = iReservedBytes
        bCoreRetained = dictDiagnostic["bMetadataIdentityVerified"] and all(
            dictFile["sState"] == "RETAINED" for dictFile in dictDiagnostic["listFiles"] if dictFile["bRequired"])
        bOptionalClean = all(dictFile["sState"] in ("RETAINED", "MISSING") for dictFile in dictDiagnostic["listFiles"] if not dictFile["bRequired"])
        dictDiagnostic["sState"] = "CORE_MODEL_DATA_RETAINED" if bCoreRetained and bOptionalClean else (
            "PARTIAL_MODEL_DATA" if any(dictFile["bWriteAttempted"] for dictFile in dictDiagnostic["listFiles"]) else "MODEL_DATA_NOT_RETAINED")
    except (JournalProofError, OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as errorRetention:
        dictDiagnostic["sReason"] = type(errorRetention).__name__ + ": " + str(errorRetention)
    finally:
        if iDirectory is not None:
            try:
                baManifest = (json.dumps({**dictDiagnostic, "bManifestWritten": True}, indent=2, sort_keys=True) + "\n").encode("utf-8")
                fnRequire(len(baManifest) <= min(I_MAXIMUM_MODEL_MANIFEST_BYTES, I_MAXIMUM_MODEL_BUNDLE_BYTES),
                          "Model manifest exceeds its reserved byte allowance")
                dictDiagnostic["dictManifestPin"] = fdictWriteModelData(pathData, iDirectory, "manifest.json", baManifest)
                dictDiagnostic["bManifestWritten"] = True
            except (JournalProofError, OSError, ValueError, TypeError) as errorManifest:
                dictDiagnostic["sManifestError"] = type(errorManifest).__name__ + ": " + str(errorManifest)
            finally:
                os.close(iDirectory)
    return dictDiagnostic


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
    if sVariant == "baseline" and dictAssessment["sOutcome"] != "PASS":
        dictAssessment["dictModelData"] = fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, dictAssessment["sOutcome"])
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
                 "sEvidenceSchema": "PARTITIONED_UNIVERSAL_FINITE_CONTEXT_V1",
                 "saBaselineHarnesses": list(SA_HARNESSES), "saMutantHarnesses": [S_MUTANT_HARNESS], "iFiniteCaseObligations": 20,
                 "iBaselineContextCovers": 180, "saRetainedDiagnosticHarnesses": list(SA_DIAGNOSTIC_HARNESSES) + [S_UNIVERSAL_HARNESS],
                 "iUnwind": 16, "iConfiguredObjectBits": I_CBMC_OBJECT_BITS, "listBaselineLoopBounds": [{"sLoopId": sIdentifier, "iBound": iBound, "sFunction": sFunction,
                     "sPreparationProvenance": sOrigin, "sSourceSuffix": sSuffix, "iSourceLine": iLine}
                     for sIdentifier, iBound, sFunction, sSuffix, iLine, sOrigin in TA_BASELINE_LOOP_BOUNDS],
                 "listMutantLoopBounds": [], "iInvocationTimeoutSeconds": 300,
                 "iHarnessTimeoutSeconds": 300, "iSequentialJobs": 1,
                 "sScope": "Four actual partitioned universal typed baseline harnesses for20disjoint literalcontexts (4singles+16doubles),45actual-initial-journal covers per group/180union and unrestricted independent field/codepoint bytes; old20fixed and oldsingle-universal diagnostics retained but unselected; one300-second total baseline invocation across all four; no parser/wire/FS/concurrency/native-authority proof"}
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
