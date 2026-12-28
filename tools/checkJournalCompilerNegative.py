"""Require a real JournalV1 move diagnostic after a successful Rust baseline.

This checks one compiler ownership rule. It runs cargo check, never the produced
program, and makes no journal-state, filesystem or execution-authority claim.
"""
from pathlib import Path
import json
import os
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkJournalTransitionProof

S_PACKAGE = "vaibify-journal-ownership-compile-witness"
S_TARGET = "journal-ownership-compile-witness"
S_BASELINE = "tests/fixtures/journalCompilerOwnership/baseline.rs"
S_INVALID = "tests/fixtures/journalCompilerOwnership/movedJournal.rs"
S_DOMAIN_MANIFEST_SHA256 = "b6f2072e793f1a6023587db0234f66de1299016e1bb1aceace2f5d801c916e6e"
S_VALID_READ = "    journalMoved.flistBorrowOperations().len()"
S_INVALID_READ = "    journalOriginal.flistBorrowOperations().len()"
DICT_FIXTURE_SHA256 = {
    S_BASELINE: '69e4d0599ea8d9bf22fd21c91c5d82f6617dc1f5248d8ff634984233e4e3ca1b',
    S_INVALID: '2e782da62114f1f9c9ed9880c8ba20bf55217c5147f65d91ebcd855b1becf990',
}


def fnRequire(bCondition, sReason):
    if not bCondition:
        raise checkJournalTransitionProof.JournalProofError(sReason)


def fdictReadRuntimeTools(pathEvidence):
    dictPins = {}
    for sName in ("runtime-tool-install.exit.txt", "runtime-rustc-path.txt", "runtime-cargo-path.txt",
                  "runtime-rustc-version.txt", "runtime-cargo-version.txt", "runtime-tool-sha256.txt"):
        dictPins[sName] = checkJournalTransitionProof.fdictPin(pathEvidence / sName)
    fnRequire(checkJournalTransitionProof.fbaRead(pathEvidence / "runtime-tool-install.exit.txt", 16) == b"0\n",
              "Selected runtime-tool installation did not complete")
    sRustcVersion = checkJournalTransitionProof.fbaRead(pathEvidence / "runtime-rustc-version.txt", 8192).decode("utf-8")
    sCargoVersion = checkJournalTransitionProof.fbaRead(pathEvidence / "runtime-cargo-version.txt", 8192).decode("utf-8")
    fnRequire("release: 1.92.0" in sRustcVersion.splitlines()
              and "host: x86_64-unknown-linux-gnu" in sRustcVersion.splitlines()
              and sCargoVersion.startswith("cargo 1.92.0 "), "Exact prepared Rust/Cargo 1.92 Linux x64 profile required")
    dictRecorded = {}
    for sLine in checkJournalTransitionProof.fbaRead(pathEvidence / "runtime-tool-sha256.txt", 8192).decode("utf-8").splitlines():
        sHash, sPath = sLine.split(None, 1)
        fnRequire(re.fullmatch("[0-9a-f]{64}", sHash) is not None and sPath.strip() not in dictRecorded,
                  "Unambiguous prepared runtime-tool hashes required")
        dictRecorded[sPath.strip()] = sHash
    dictTools = {"dictPreparedEvidencePins": dictPins}
    for sName in ("rustc", "cargo"):
        sPath = checkJournalTransitionProof.fbaRead(pathEvidence / ("runtime-" + sName + "-path.txt"), 8192).decode("utf-8").strip()
        pathTool = Path(sPath)
        fnRequire(pathTool.is_absolute(), "Prepared compiler path must be absolute")
        dictPin = checkJournalTransitionProof.fdictPin(pathTool.resolve(strict=True))
        fnRequire(dictRecorded.get(sPath) == dictPin["sSha256"], "Actual runtime tool differs from prepared hash")
        dictTools[sName] = dictPin
    return dictTools


def fdictBuildConsumerEnvironment(dictTools, pathWork):
    dictEnvironment = dict(os.environ)
    for sName in list(dictEnvironment):
        if sName in {"RUSTC", "CARGO", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTC_BOOTSTRAP",
                     "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS", "CARGO_BUILD_TARGET",
                     "CARGO_BUILD_RUSTC", "CARGO_BUILD_RUSTC_WRAPPER", "CARGO_BUILD_RUSTC_WORKSPACE_WRAPPER"} \
                or re.fullmatch(r"CARGO_TARGET_.+_(LINKER|RUSTFLAGS|RUNNER)", sName):
            dictEnvironment.pop(sName)
    pathCargoHome = pathWork / "cargo-home"
    pathCargoHome.mkdir(mode=0o700)
    dictEnvironment.update(CARGO_HOME=str(pathCargoHome), CARGO_NET_OFFLINE="true", RUSTUP_TOOLCHAIN="1.92.0",
        RUSTC=dictTools["rustc"]["sPath"], CARGO=dictTools["cargo"]["sPath"])
    return dictEnvironment


def flistBuildCompilerArguments(pathCargo, pathManifest, pathTarget, bLocked):
    return [str(pathCargo), "check", *(["--locked"] if bLocked else []), "--offline",
            "--manifest-path", str(pathManifest), "--target-dir", str(pathTarget), "--message-format=json"]


def fdictReadCompilerResult(baOutput, dictCapture, pathConsumer, bInvalid, baSource, sExpectedPackageId=None):
    fnRequire(dictCapture["bTimedOut"] is False and dictCapture["sCaptureError"] == ""
              and dictCapture["bDirectChildReaped"] is True and dictCapture["bOwnedProcessGroupAbsent"] is True,
              "Incomplete compiler capture is inconclusive")
    listEvents = [json.loads(baLine, object_pairs_hook=checkJournalTransitionProof.fdictRequireUniqueJsonKeys)
                  for baLine in baOutput.splitlines() if baLine.strip()]
    fnRequire(bool(listEvents) and all(type(dictEvent) is dict for dictEvent in listEvents), "Missing Cargo JSON events")
    listFinished = [dictEvent for dictEvent in listEvents if dictEvent.get("reason") == "build-finished"]
    fnRequire(len(listFinished) == 1 and type(listFinished[0].get("success")) is bool,
              "Exactly one completed Cargo build event required")
    listMessages = [dictEvent for dictEvent in listEvents if dictEvent.get("reason") == "compiler-message"]
    fnRequire(all(dictEvent["message"]["level"] in {"error", "warning", "note", "help", "failure-note"}
                  for dictEvent in listMessages), "Unknown fatal compiler diagnostic is inconclusive")
    listErrors = [dictEvent for dictEvent in listMessages if dictEvent["message"]["level"] == "error"]
    if not bInvalid:
        fnRequire(dictCapture["iExitCode"] == 0 and listFinished[0]["success"] is True and not listErrors,
                  "The actual valid JournalV1 consumer did not compile")
        listConsumer = [dictEvent for dictEvent in listEvents if dictEvent.get("reason") == "compiler-artifact"
            and dictEvent.get("target", {}).get("name") == S_TARGET
            and dictEvent.get("target", {}).get("kind") == ["bin"]
            and Path(dictEvent["manifest_path"]).resolve(strict=True) == pathConsumer / "Cargo.toml"
            and Path(dictEvent["target"]["src_path"]).resolve(strict=True) == pathConsumer / "src/main.rs"]
        fnRequire(len(listConsumer) == 1 and listConsumer[0]["fresh"] is False
                  and type(listConsumer[0]["package_id"]) is str and bool(listConsumer[0]["package_id"]),
                  "The fixed baseline must actually compile the consumer, not borrow another target or cached result")
        return {"sOutcome": "PASS", "sDisposition": "VALID_CONSUMER_COMPILED", "iErrorDiagnostics": 0,
                "sActualConsumerPackageId": listConsumer[0]["package_id"]}
    if dictCapture["iExitCode"] == 0 and listFinished[0]["success"] is True and not listErrors:
        return {"sOutcome": "FAIL", "sDisposition": "INVALID_CONSUMER_SURVIVED", "iErrorDiagnostics": 0}
    listIntended = [dictEvent for dictEvent in listErrors if type(dictEvent["message"].get("code")) is dict
                    and dictEvent["message"]["code"].get("code") == "E0382"]
    listSummary = [dictEvent for dictEvent in listErrors if dictEvent["message"].get("code") is None
                   and dictEvent["message"].get("spans") == [] and dictEvent["message"].get("children") == []
                   and dictEvent["message"].get("message") in {"aborting due to 1 previous error",
                       "aborting due to 1 previous error; 1 warning emitted"}]
    fnRequire(dictCapture["iExitCode"] == 101 and listFinished[0]["success"] is False
              and len(listIntended) == 1 and len(listSummary) <= 1
              and len(listErrors) == 1 + len(listSummary),
              "Any exit or unrelated compiler error is not intended-refusal evidence")
    dictEvent = listIntended[0]
    pathManifest = pathConsumer / "Cargo.toml"
    pathSource = pathConsumer / "src/main.rs"
    fnRequire(type(sExpectedPackageId) is str and dictEvent["package_id"] == sExpectedPackageId
              and Path(dictEvent["manifest_path"]).resolve(strict=True) == pathManifest
              and dictEvent["target"]["name"] == S_TARGET and dictEvent["target"]["kind"] == ["bin"]
              and Path(dictEvent["target"]["src_path"]).resolve(strict=True) == pathSource,
              "Diagnostic belongs to another package, target or source")
    fnRequire(all(all(dictSummary[sField] == dictEvent[sField]
                      for sField in ("package_id", "manifest_path", "target")) for dictSummary in listSummary),
              "Compiler error summary belongs to another consumer")
    dictDiagnostic = dictEvent["message"]
    fnRequire(dictDiagnostic["code"]["code"] == "E0382", "Wrong compiler diagnostic, not JournalV1 use after move")
    listPrimary = [dictSpan for dictSpan in dictDiagnostic["spans"] if dictSpan["is_primary"] is True]
    fnRequire(len(listPrimary) == 1, "One attributable primary diagnostic span required")
    dictSpan = listPrimary[0]
    pathSpan = Path(dictSpan["file_name"])
    if not pathSpan.is_absolute():
        pathSpan = pathConsumer / pathSpan
    fnRequire(pathSpan.resolve(strict=True) == pathSource and dictSpan["line_start"] == dictSpan["line_end"] == 6
              and dictSpan["column_start"] == 5 and dictSpan["column_end"] == 20
              and type(dictSpan["byte_start"]) is int and type(dictSpan["byte_end"]) is int
              and baSource[dictSpan["byte_start"]:dictSpan["byte_end"]] == b"journalOriginal",
              "The intended original-value token is not the actual E0382 primary span")
    return {"sOutcome": "PASS", "sDisposition": "INTENDED_E0382_REFUSAL_OBSERVED",
            "sDiagnosticCode": "E0382", "dictPrimarySpan": dictSpan, "iErrorDiagnostics": len(listErrors), "iCodedErrorDiagnostics": 1}


def fdictRunCompiler(pathCargo, pathConsumer, pathTarget, dictEnvironment, pathEvidence, sPhase, baSource, sExpectedPackageId=None):
    dictCapture = checkJournalTransitionProof.fdictCapture(
        flistBuildCompilerArguments(pathCargo, pathConsumer / "Cargo.toml", pathTarget, sPhase == "invalid"),
        pathConsumer, dictEnvironment, pathEvidence, sPhase)
    try:
        dictAssessment = fdictReadCompilerResult(
            checkJournalTransitionProof.fbaRead(Path(dictCapture["dictStdoutPin"]["sPath"]), 16777216),
            dictCapture, pathConsumer, sPhase == "invalid", baSource, sExpectedPackageId)
    except (checkJournalTransitionProof.JournalProofError, OSError, ValueError, KeyError, TypeError, AttributeError) as errorEvidence:
        dictAssessment = {"sOutcome": "INCONCLUSIVE", "sReason": type(errorEvidence).__name__ + ": " + str(errorEvidence)}
    dictAssessment["dictCapture"] = dictCapture
    checkJournalTransitionProof.fnWriteJson(pathEvidence / (sPhase + ".assessment.json"), dictAssessment)
    return dictAssessment


def fnMain():
    fnRequire(sys.argv[1:] == [], "One fixed compiler witness; no arbitrary source or command selectors")
    pathRoot = Path(__file__).resolve().parents[1]
    pathTemporary = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True) / "vaibify-journal-proof"
    pathEvidence = pathTemporary / "evidence/compiler-negative"
    pathEvidence.mkdir(mode=0o700)
    dictFinal = {"sOutcome": "INCONCLUSIVE", "bValidConsumerCompiled": False, "bIntendedCompilerRefusalObserved": False,
                 "sClaimLimit": "Only this actual public JournalV1 type's move rule; no journal state, I/O, process, concurrency or security proof"}
    try:
        dictTools = fdictReadRuntimeTools(pathEvidence.parent)
        checkJournalTransitionProof.fnWriteJson(pathEvidence / "actual-runtime-tools.json", dictTools)
        dictSourceBefore = checkJournalTransitionProof.fdictSnapshot(pathRoot)
        fnRequire(dictSourceBefore["rust/vaibify-domain/Cargo.toml"]["sSha256"] == S_DOMAIN_MANIFEST_SHA256,
                  "Selected pure domain dependency/build-script contract changed")
        checkJournalTransitionProof.fnWriteJson(pathEvidence / "source-before.json", dictSourceBefore)
        dictWitnessSource = {sName: checkJournalTransitionProof.fdictPin(pathRoot / sName)
            for sName in ("tools/checkJournalCompilerNegative.py", "tools/checkJournalTransitionProof.py", S_BASELINE, S_INVALID)}
        checkJournalTransitionProof.fnWriteJson(pathEvidence / "witness-source-pins.json", dictWitnessSource)
        baBaseline = checkJournalTransitionProof.fbaRead(pathRoot / S_BASELINE, 8192)
        baInvalid = checkJournalTransitionProof.fbaRead(pathRoot / S_INVALID, 8192)
        for sName, sExpectedHash in DICT_FIXTURE_SHA256.items():
            fnRequire(checkJournalTransitionProof.fdictPin(pathRoot / sName)["sSha256"] == sExpectedHash,
                      "Immutable compiler fixture bytes changed")
        fnRequire(baBaseline.count(S_VALID_READ.encode()) == 1
                  and baBaseline.replace(S_VALID_READ.encode(), S_INVALID_READ.encode()) == baInvalid,
                  "Only the fixed moved-value token may distinguish the immutable fixtures")
        checkJournalTransitionProof.fnWrite(pathEvidence / "baseline.rs", baBaseline)
        checkJournalTransitionProof.fnWrite(pathEvidence / "movedJournal.rs", baInvalid)
        pathWork = pathTemporary / "compiler-negative-work"
        pathWork.mkdir(mode=0o700)
        pathConsumer = pathWork / "consumer"
        pathConsumer.mkdir(mode=0o700)
        (pathConsumer / "src").mkdir(mode=0o700)
        sManifest = ('[package]\nname = "' + S_PACKAGE + '"\nversion = "0.1.0"\nedition = "2021"\n'
            'publish = false\nbuild = false\nautobins = false\nautotests = false\nautoexamples = false\nautobenches = false\n'
            '\n[workspace]\n\n[[bin]]\nname = "' + S_TARGET + '"\npath = "src/main.rs"\n'
            '\n[dependencies]\nvaibify-domain = { path = ' + json.dumps(str(pathRoot / 'rust/vaibify-domain')) + ' }\n')
        checkJournalTransitionProof.fnWrite(pathConsumer / "Cargo.toml", sManifest.encode())
        checkJournalTransitionProof.fnWrite(pathEvidence / "consumer.Cargo.toml.txt", sManifest.encode())
        pathSource = pathConsumer / "src/main.rs"
        checkJournalTransitionProof.fnWrite(pathSource, baBaseline)
        dictEnvironment = fdictBuildConsumerEnvironment(dictTools, pathWork)
        pathCargo = Path(dictTools["cargo"]["sPath"])
        dictFinal["dictBaseline"] = fdictRunCompiler(pathCargo, pathConsumer, pathWork / "target", dictEnvironment, pathEvidence, "baseline", baBaseline)
        if dictFinal["dictBaseline"]["sOutcome"] == "PASS":
            baLock = checkJournalTransitionProof.fbaRead(pathConsumer / "Cargo.lock", 65536)
            checkJournalTransitionProof.fnWrite(pathEvidence / "actual-consumer.Cargo.lock", baLock)
            fnRequire(checkJournalTransitionProof.fbaRead(pathSource, 8192) == baBaseline, "Baseline source changed unexpectedly")
            with os.fdopen(os.open(pathSource, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC), "wb") as fileSource:
                fileSource.write(baInvalid)
                fileSource.flush()
                os.fsync(fileSource.fileno())
            dictFinal["dictInvalid"] = fdictRunCompiler(pathCargo, pathConsumer, pathWork / "target", dictEnvironment, pathEvidence, "invalid", baInvalid,
                dictFinal["dictBaseline"]["sActualConsumerPackageId"])
            fnRequire(checkJournalTransitionProof.fbaRead(pathConsumer / "Cargo.lock", 65536) == baLock
                      and checkJournalTransitionProof.fbaRead(pathSource, 8192) == baInvalid, "Invalid phase changed lock or fixed source")
        fnRequire(checkJournalTransitionProof.fbaRead(pathConsumer / "Cargo.toml", 8192) == sManifest.encode(),
                  "Consumer manifest changed during compilation")
        for sName, sExpectedHash in DICT_FIXTURE_SHA256.items():
            fnRequire(checkJournalTransitionProof.fdictPin(pathRoot / sName)["sSha256"] == sExpectedHash,
                      "Compiler fixture changed during compilation")
        fnRequire(checkJournalTransitionProof.fdictSnapshot(pathRoot) == dictSourceBefore, "Tested source/lock/vendor changed")
        fnRequire(all(checkJournalTransitionProof.fdictPin(pathRoot / sName) == dictPin
                      for sName, dictPin in dictWitnessSource.items()), "Compiler witness source changed")
        fnRequire(fdictReadRuntimeTools(pathEvidence.parent) == dictTools, "Prepared compiler/Cargo changed")
        checkJournalTransitionProof.fnWriteJson(pathEvidence / "source-after.json", checkJournalTransitionProof.fdictSnapshot(pathRoot))
        dictFinal["bValidConsumerCompiled"] = dictFinal["dictBaseline"]["sOutcome"] == "PASS"
        dictFinal["bIntendedCompilerRefusalObserved"] = dictFinal.get("dictInvalid", {}).get("sDisposition") == "INTENDED_E0382_REFUSAL_OBSERVED"
        if dictFinal["bValidConsumerCompiled"] and dictFinal["bIntendedCompilerRefusalObserved"]:
            dictFinal["sOutcome"] = "PASS"
        elif dictFinal.get("dictInvalid", {}).get("sOutcome") == "FAIL":
            dictFinal["sOutcome"] = "FAIL"
    except (checkJournalTransitionProof.JournalProofError, OSError, ValueError, KeyError, TypeError) as errorWitness:
        dictFinal["sReason"] = type(errorWitness).__name__ + ": " + str(errorWitness)
    finally:
        checkJournalTransitionProof.fnWriteJson(pathEvidence / "assessment.json", dictFinal)
    print(json.dumps(dictFinal, sort_keys=True))
    if dictFinal["sOutcome"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    fnMain()
