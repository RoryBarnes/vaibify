"""Prepare native dependency DATA with Cargo; never build candidate code."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import signal
import stat
import subprocess


DICT_BASELINE = {
    "vaibify-domain": {},
    "vaibify-runtime": {
        "vaibify-domain": {"path": "../vaibify-domain"},
        "serde_json": {"version": "=1.0.149", "default-features": False, "features": ["std", "float_roundtrip"]},
        "sha2": {"version": "=0.10.9", "default-features": False, "features": ["std"]},
    },
    "vaibify-app": {"vaibify-domain": {"path": "../vaibify-domain"}, "vaibify-runtime": {"path": "../vaibify-runtime"}},
}
SET_NATIVE_NAMES = {"tokio", "axum", "clap", "bollard", "serde", "serde_json", "futures-util", "libc"}
S_REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"


def _fnWriteJson(pathFile, dictData):
    with pathFile.open("x", encoding="utf-8") as fileOutput:
        os.fchmod(fileOutput.fileno(), 0o600)
        json.dump(dictData, fileOutput, indent=2, sort_keys=True, allow_nan=False)
        fileOutput.write("\n")
        fileOutput.flush()
        os.fsync(fileOutput.fileno())


def _fdictRequireUniqueFields(listPairs):
    dictFields = {}
    for sKey, jsonValue in listPairs:
        if sKey in dictFields:
            raise ValueError("Dependency source request contains duplicate JSON fields.")
        dictFields[sKey] = jsonValue
    return dictFields


def _fdictReadRequest(pathRequest, pathEvidence):
    with pathRequest.open("rb") as fileRequest:
        baRequest = fileRequest.read(65537)
    (pathEvidence / "request.original.json").write_bytes(baRequest)
    if len(baRequest) > 65536:
        raise ValueError("Native dependency source request exceeds 65536 bytes.")
    dictRequest = json.loads(baRequest, object_pairs_hook=_fdictRequireUniqueFields)
    if (type(dictRequest) is not dict or set(dictRequest) != {
            "iSchemaVersion", "sRustToolchain", "sWorkspaceVersion", "sWorkspaceRustVersion",
            "dictBaselineEdges", "dictAppDependencies"}
            or type(dictRequest["iSchemaVersion"]) is not int or dictRequest["iSchemaVersion"] != 1
            or dictRequest["sRustToolchain"] != "1.92.0" or dictRequest["sWorkspaceVersion"] != "0.1.0"
            or dictRequest["sWorkspaceRustVersion"] != "1.92"
            or json.dumps(dictRequest["dictBaselineEdges"], sort_keys=True)
                != json.dumps(DICT_BASELINE, sort_keys=True)
            or type(dictRequest["dictAppDependencies"]) is not dict
            or set(dictRequest["dictAppDependencies"]) != SET_NATIVE_NAMES):
        raise ValueError("Native source request differs from the fixed three-package scope.")
    for sName, dictDependency in dictRequest["dictAppDependencies"].items():
        if (type(dictDependency) is not dict or set(dictDependency) != {
                "sVersion", "bDefaultFeatures", "saFeatures"}
                or type(dictDependency["sVersion"]) is not str
                or re.fullmatch(r"=\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?", dictDependency["sVersion"]) is None
                or type(dictDependency["bDefaultFeatures"]) is not bool
                or type(dictDependency["saFeatures"]) is not list
                or any(type(sFeature) is not str or re.fullmatch(r"[A-Za-z0-9_+-]{1,80}", sFeature) is None
                       for sFeature in dictDependency["saFeatures"])
                or len(dictDependency["saFeatures"]) > 64
                or len(set(dictDependency["saFeatures"])) != len(dictDependency["saFeatures"])):
            raise ValueError("Select an exact registry version and explicit feature set for " + sName + ".")
    return dictRequest


def _fnWriteWorkspace(pathWorkspace, dictRequest):
    pathWorkspace.mkdir(mode=0o700)
    (pathWorkspace / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["rust/vaibify-domain", "rust/vaibify-runtime", "rust/vaibify-app"]\nresolver = "2"\n',
        encoding="utf-8")
    for sName, dictBaseline in DICT_BASELINE.items():
        pathPackage = pathWorkspace / "rust" / sName
        (pathPackage / "src").mkdir(parents=True, mode=0o700)
        dictDependencies = dict(dictBaseline)
        if sName == "vaibify-app":
            for sDependency, dictSelected in dictRequest["dictAppDependencies"].items():
                dictDependencies[sDependency] = {"version": dictSelected["sVersion"],
                    "default-features": dictSelected["bDefaultFeatures"], "features": dictSelected["saFeatures"]}
        listLines = ["[package]", "name = " + json.dumps(sName), 'version = "0.1.0"',
                     'edition = "2021"', 'rust-version = "1.92"', "publish = false", "build = false", "autobins = false",
                     "autotests = false", "autoexamples = false", "autobenches = false",
                     "[lib]", 'path = "src/lib.rs"', "[dependencies]"]
        for sDependency, dictOptions in dictDependencies.items():
            listOptions = [sKey + " = " + json.dumps(jsonValue) for sKey, jsonValue in dictOptions.items()]
            listLines.append(sDependency + " = { " + ", ".join(listOptions) + " }")
        (pathPackage / "Cargo.toml").write_text("\n".join(listLines) + "\n", encoding="utf-8")
        (pathPackage / "src/lib.rs").write_text(
            'compile_error!("Metadata-only dependency workspace: never build or test these stubs.");\n',
            encoding="utf-8")


def _fnLimitSourceFileSizes():
    resource.setrlimit(resource.RLIMIT_FSIZE, (16777216, 16777216))


def _fnCapture(pathEvidence, sName, listCommand, pathWorkspace, dictEnvironment):
    if listCommand[1] not in {"--version", "generate-lockfile", "vendor", "metadata"}:
        raise ValueError("Only fixed source/metadata/tool-identity commands are admitted.")
    _fnWriteJson(pathEvidence / (sName + ".intent.json"), {
        "listCommand": listCommand, "sCwd": str(pathWorkspace),
        "iTimeoutSeconds": 600, "iMaximumBytesPerFile": 16777216})
    dictStatus = {"iExitCode": None, "bTimedOut": False, "bStreamLimitReached": False}
    with (pathEvidence / (sName + ".stdout.bin")).open("xb") as fileOutput, \
            (pathEvidence / (sName + ".stderr.bin")).open("xb") as fileError:
        processCargo = subprocess.Popen(listCommand, cwd=str(pathWorkspace), env=dictEnvironment,
            stdin=subprocess.DEVNULL, stdout=fileOutput, stderr=fileError,
            start_new_session=True, preexec_fn=_fnLimitSourceFileSizes)
        try:
            try:
                processCargo.wait(timeout=600)
            except subprocess.TimeoutExpired:
                dictStatus["bTimedOut"] = True
        finally:
            try:
                try:
                    if processCargo.poll() is None:
                        os.killpg(processCargo.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            finally:
                try:
                    dictStatus["iExitCode"] = processCargo.wait(timeout=5)
                finally:
                    try:
                        fileOutput.flush()
                        os.fsync(fileOutput.fileno())
                    finally:
                        fileError.flush()
                        os.fsync(fileError.fileno())
        dictStatus["bStreamLimitReached"] = any(
            os.fstat(fileStream.fileno()).st_size >= 16777216 for fileStream in (fileOutput, fileError))
    _fnWriteJson(pathEvidence / (sName + ".status.json"), dictStatus)
    if dictStatus["iExitCode"] != 0 or dictStatus["bTimedOut"] or dictStatus["bStreamLimitReached"]:
        raise RuntimeError("Source command failed; preserve partial evidence: " + sName)


def _fnRequireRegistryLock(pathLock):
    if pathLock.stat().st_size > 8388608:
        raise ValueError("Cargo.lock exceeds the 8 MiB source-evidence cap.")
    listSources = [sLine.strip() for sLine in pathLock.read_text(encoding="utf-8").splitlines()
                   if sLine.lstrip().startswith("source =")]
    if not listSources or any(sLine != "source = " + json.dumps(S_REGISTRY) for sLine in listSources):
        raise ValueError("Cargo lock contains a non-crates.io registry or Git source.")


def _flistReadSourceInventory(pathWorkspace):
    listFiles = []
    iTotal = 0
    for pathFile in sorted(pathWorkspace.rglob("*")):
        if pathFile.is_symlink():
            raise ValueError("Source artifact has a symlink.")
        if pathFile.is_dir():
            continue
        if not stat.S_ISREG(pathFile.stat().st_mode):
            raise ValueError("Source artifact is not a regular file.")
        iTotal += pathFile.stat().st_size
        if len(listFiles) >= 30000 or iTotal > 536870912:
            raise ValueError("Native source artifact exceeds 30000 files or 512 MiB.")
        baData = pathFile.read_bytes()
        listFiles.append({"sPath": str(pathFile.relative_to(pathWorkspace)), "iBytes": len(baData),
                          "sSha256": hashlib.sha256(baData).hexdigest()})
    return listFiles


def fnMain():
    genericParser = argparse.ArgumentParser(description=__doc__)
    for sName in ("request", "cargo", "rustc", "output", "checkout-commit"):
        genericParser.add_argument("--" + sName, required=True)
    dictArguments = vars(genericParser.parse_args())
    pathOutput = Path(dictArguments["output"]).absolute()
    pathTemporary = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    if pathOutput.parent != pathTemporary or pathOutput.exists():
        raise ValueError("Source preparation requires a fresh direct runner-temp child.")
    os.umask(0o077)
    pathOutput.mkdir(mode=0o700)
    pathEvidence = pathOutput / "evidence"
    pathEvidence.mkdir(mode=0o700)
    try:
        dictRequest = _fdictReadRequest(Path(dictArguments["request"]), pathEvidence)
        _fnWriteJson(pathEvidence / "request.json", dictRequest)
        pathCargo = Path(dictArguments["cargo"]).resolve(strict=True)
        pathRustc = Path(dictArguments["rustc"]).resolve(strict=True)
        if pathCargo.name != "cargo" or pathRustc.name != "rustc" or pathCargo.parent != pathRustc.parent:
            raise ValueError("Use the two actual pinned toolchain executables, not rustup proxies.")
        pathHome = pathOutput / "empty-home"
        pathCargoHome = pathOutput / "cargo-home"
        pathEmptyPath = pathOutput / "empty-path"
        for pathDirectory in (pathHome, pathCargoHome, pathEmptyPath):
            pathDirectory.mkdir(mode=0o700)
        (pathCargoHome / "config.toml").write_text(
            '[net]\nretry = 0\ngit-fetch-with-cli = true\n[http]\ntimeout = 30\n'
            '[resolver]\nincompatible-rust-versions = "fallback"\n'
            '[registries.crates-io]\nindex = "sparse+https://index.crates.io/"\nprotocol = "sparse"\n',
            encoding="utf-8")
        dictEnvironment = {"HOME": str(pathHome), "CARGO_HOME": str(pathCargoHome),
            "PATH": str(pathEmptyPath), "RUSTC": str(pathRustc), "RUSTUP_AUTO_INSTALL": "0",
            "CARGO_NET_GIT_FETCH_WITH_CLI": "true", "CARGO_REGISTRIES_CRATES_IO_PROTOCOL": "sparse",
            "CARGO_REGISTRIES_CRATES_IO_INDEX": "sparse+https://index.crates.io/",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C", "TZ": "UTC"}
        pathWorkspace = pathOutput / "metadata-workspace"
        _fnWriteWorkspace(pathWorkspace, dictRequest)
        for pathAncestor in (pathWorkspace,) + tuple(pathWorkspace.parents):
            if any((pathAncestor / ".cargo" / sName).exists() for sName in ("config", "config.toml")):
                raise ValueError("The metadata workspace inherited an ancestor Cargo configuration.")
        if re.fullmatch(r"[0-9a-f]{40}", dictArguments["checkout_commit"]) is None:
            raise ValueError("Source provenance needs the actual checkout commit.")
        _fnCapture(pathEvidence, "01-cargo-version", [str(pathCargo), "--version", "--verbose"], pathWorkspace, dictEnvironment)
        _fnCapture(pathEvidence, "02-rustc-version", [str(pathRustc), "--version", "--verbose"], pathWorkspace, dictEnvironment)
        if not (pathEvidence / "02-rustc-version.stdout.bin").read_bytes().startswith(b"rustc 1.92.0 "):
            raise ValueError("Source preparation did not use Rust 1.92.0.")
        listManifest = ["--manifest-path", str(pathWorkspace / "Cargo.toml")]
        _fnCapture(pathEvidence, "03-lock", [str(pathCargo), "generate-lockfile"] + listManifest, pathWorkspace, dictEnvironment)
        _fnRequireRegistryLock(pathWorkspace / "Cargo.lock")
        (pathEvidence / "Cargo.lock").write_bytes((pathWorkspace / "Cargo.lock").read_bytes())
        _fnCapture(pathEvidence, "04-vendor", [str(pathCargo), "vendor", "--locked", "--versioned-dirs"]
            + listManifest + [str(pathWorkspace / "vendor")], pathWorkspace, dictEnvironment)
        _fnCapture(pathEvidence, "05-metadata", [str(pathCargo), "metadata", "--locked", "--offline", "--format-version", "1"]
            + listManifest, pathWorkspace, dictEnvironment)
        dictMetadata = json.loads((pathEvidence / "05-metadata.stdout.bin").read_bytes())
        if any(dictPackage.get("source") not in (None, S_REGISTRY) for dictPackage in dictMetadata["packages"]):
            raise ValueError("Metadata contains another registry or Git source.")
        _fnWriteJson(pathEvidence / "source-provenance.json", {
            "sState": "AUTHENTIC_CARGO_SOURCE_CLOSURE_PREPARED_NOT_COMPILED",
            "sCheckoutCommit": dictArguments["checkout_commit"],
            "sRequestSha256": hashlib.sha256((pathEvidence / "request.original.json").read_bytes()).hexdigest(),
            "sHelperSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "listSourceFiles": _flistReadSourceInventory(pathWorkspace),
            "dictToolPins": {sName: hashlib.sha256(pathTool.read_bytes()).hexdigest()
                             for sName, pathTool in (("cargo", pathCargo), ("rustc", pathRustc))},
            "bMetadataStubsAreImplementation": False, "bCandidateBuiltOrTested": False,
            "bBuildScriptsExecuted": False, "bActualProjectLockedOfflineValidationPerformed": False})
    except Exception as errorFailure:
        _fnWriteJson(pathEvidence / "failure.json", {"sState": "NATIVE_SOURCE_PREPARATION_FAILED",
            "sErrorType": type(errorFailure).__name__, "sError": str(errorFailure)[:2000]})
        raise


if __name__ == "__main__":
    fnMain()
