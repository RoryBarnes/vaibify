"""Native-header unit oracles; these do not build or load a Rust executable.

The base wheel command is an explicit model so these tests need no retained
build dependencies after PEP517 isolation. The real pinned backend, final
wheel tags/RECORD and installed helper still require the distribution lane.
"""

import importlib.util
from pathlib import Path
import sys
import types
import unittest.mock

import pytest


# Mach-O64 ARM64/MH_EXECUTE with one 24-byte LC_BUILD_VERSION. Its SDK is
# 15.5 while its minimum is 11.0: reading the SDK as the minimum is wrong.
BA_ARM_HEADER = bytes.fromhex(
    "cffaedfe0c000001000000000200000001000000180000000000000000000000"
)
BA_BUILD_VERSION = bytes.fromhex(
    "32000000180000000100000000000b0000050f0000000000"
)


class WheelCommandModel:
    def get_tag(self):
        return self.tBaseTag

    def write_wheelfile(self, sDirectory):
        self.listEvents.append("metadata-tag")
        Path(sDirectory, "WHEEL").write_text("Tag: " + "-".join(self.get_tag()))


class EditableCommandModel:
    def _ensure_dist_info(self):
        self.listEvents.append("ensure-metadata")

    def reinitialize_command(self, sName):
        self.listEvents.append("reinitialize-" + sName)

    def get_finalized_command(self, sName):
        if sName == "bdist_wheel":
            return self.genericWheel
        return types.SimpleNamespace(name="vaibify-test")

    def _install_namespaces(self, sUnpacked, sName):
        self.listEvents.append("namespaces")

    def _run_build_commands(self, sName, sUnpacked, sLibrary, sTemporary):
        self.listEvents.append("build")
        pathScripts = Path(sUnpacked, sName + ".data", "scripts")
        pathScripts.mkdir(parents=True)
        for sName in ("vaibify-journal", "vaibify-native-candidate"):
            pathExecutable = pathScripts / sName
            pathExecutable.write_bytes(BA_ARM_HEADER + BA_BUILD_VERSION)
            pathExecutable.chmod(0o755)
        return ["one-build-output"], {"one-output": "one-source"}

    def _select_strategy(self, sName, sTag, sLibrary):
        self.listEvents.append("strategy")
        self.sActualTag = sTag
        return EditableStrategyModel(self.listEvents)


class EditableStrategyModel:
    def __init__(self, listEvents):
        self.listEvents = listEvents

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __call__(self, genericArchive, listFiles, dictMapping):
        assert listFiles == ["one-build-output"]
        assert dictMapping == {"one-output": "one-source"}
        self.listEvents.append("strategy-write")


class WheelFileModel:
    def __init__(self, pathWheel, sMode):
        self.pathWheel = pathWheel

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def write_files(self, sDirectory):
        sMetadata = Path(sDirectory, "vaibify-test.dist-info", "WHEEL").read_text()
        self.pathWheel.write_text(sMetadata)


@pytest.fixture(name="moduleNativeWheel")
def fmoduleLoadNativeWheel():
    moduleBackend = types.ModuleType("setuptools.command.bdist_wheel")
    moduleBackend.bdist_wheel = WheelCommandModel
    moduleEditableBackend = types.ModuleType("setuptools.command.editable_wheel")
    moduleEditableBackend.editable_wheel = EditableCommandModel
    moduleCompatibility = types.ModuleType("setuptools.compat")
    moduleCompatibility.py310 = types.SimpleNamespace(add_note=lambda *args: None)
    moduleWheelFile = types.ModuleType("wheel.wheelfile")
    moduleWheelFile.WheelFile = WheelFileModel
    dictModules = {
        "setuptools": types.ModuleType("setuptools"),
        "setuptools.command": types.ModuleType("setuptools.command"),
        "setuptools.command.bdist_wheel": moduleBackend,
        "setuptools.command.editable_wheel": moduleEditableBackend,
        "setuptools.compat": moduleCompatibility,
        "wheel": types.ModuleType("wheel"),
        "wheel.wheelfile": moduleWheelFile,
    }
    pathSource = Path(__file__).resolve().parents[1] / "buildWheel.py"
    genericSpecification = importlib.util.spec_from_file_location(
        "vaibifyNativeWheelUnitModel", pathSource,
    )
    moduleNativeWheel = importlib.util.module_from_spec(genericSpecification)
    with unittest.mock.patch.dict(sys.modules, dictModules):
        genericSpecification.loader.exec_module(moduleNativeWheel)
    return moduleNativeWheel


@pytest.fixture(name="pathTemporary")
def fpathCreateTemporaryRoot(request):
    return request.getfixturevalue("tmp_path")


def _fpathStageExecutable(pathTemporary, baExecutable):
    pathScripts = pathTemporary / "wheel" / "vaibify-test.data" / "scripts"
    pathScripts.mkdir(parents=True)
    for sName in ("vaibify-journal", "vaibify-native-candidate"):
        pathExecutable = pathScripts / sName
        pathExecutable.write_bytes(baExecutable)
        pathExecutable.chmod(0o755)
    return pathScripts / "vaibify-journal"


@pytest.mark.parametrize("sParentPlatform, sExpectedPlatform", [
    ("macosx_10_9_universal2", "macosx_11_0_arm64"),
    ("macosx_15_0_universal2", "macosx_15_0_arm64"),
])
def testMacTagUsesPayloadAndRetainsHigherParentMinimum(
    moduleNativeWheel, pathTemporary, sParentPlatform, sExpectedPlatform,
):
    _fpathStageExecutable(pathTemporary, BA_ARM_HEADER + BA_BUILD_VERSION)
    genericCommand = moduleNativeWheel.NativeWheel()
    genericCommand.tBaseTag = ("cp39", "cp39", sParentPlatform)
    genericCommand.bdist_dir = str(pathTemporary / "wheel")
    genericCommand.data_dir = "vaibify-test.data"
    genericCommand.plat_name = "macosx-10.9-universal2"
    assert genericCommand.get_tag() == ("cp39", "cp39", sExpectedPlatform)
    assert genericCommand.plat_name == sExpectedPlatform
    # The actual setuptools-rust wrapper only re-expands hyphenated options.
    assert not genericCommand.plat_name.startswith("macosx-")
    assert genericCommand.get_tag() == ("cp39", "cp39", sExpectedPlatform)


def testMacTagReadsHigherNativeMinimumRatherThanSdk(moduleNativeWheel, pathTemporary):
    baCommand = bytes.fromhex("32000000180000000100000000000e0000050f0000000000")
    _fpathStageExecutable(pathTemporary, BA_ARM_HEADER + baCommand)
    genericCommand = moduleNativeWheel.NativeWheel()
    genericCommand.tBaseTag = ("cp314", "cp314", "macosx_10_15_universal2")
    genericCommand.bdist_dir = str(pathTemporary / "wheel")
    genericCommand.data_dir = "vaibify-test.data"
    assert genericCommand.get_tag() == ("cp314", "cp314", "macosx_14_0_arm64")


def testIntelExecutableUsesItsOwnCpuAndLegacyMinimum(moduleNativeWheel, pathTemporary):
    baHeader = bytes.fromhex(
        "cffaedfe07000001030000000200000001000000100000000000000000000000"
    )
    baCommand = bytes.fromhex("2400000010000000000d0a0000050f00")
    pathExecutable = _fpathStageExecutable(pathTemporary, baHeader + baCommand)
    assert moduleNativeWheel._ftReadMacExecutablePlatform(pathExecutable) == (
        "x86_64", (10, 13),
    )


def testLinuxDelegatesWithoutRequiringAMacPayload(moduleNativeWheel):
    genericCommand = moduleNativeWheel.NativeWheel()
    genericCommand.tBaseTag = ("cp311", "cp311", "linux_x86_64")
    assert genericCommand.get_tag() == genericCommand.tBaseTag


@pytest.mark.parametrize("baExecutable, sMessage", [
    (b"", "truncated Mach-O header"),
    (bytes.fromhex("cafebabe") + BA_ARM_HEADER[4:] + BA_BUILD_VERSION, "native thin"),
    (BA_ARM_HEADER[:4] + bytes.fromhex("12000000") + BA_ARM_HEADER[8:]
     + BA_BUILD_VERSION, "native thin"),
    (BA_ARM_HEADER[:12] + bytes.fromhex("06000000") + BA_ARM_HEADER[16:]
     + BA_BUILD_VERSION, "native thin"),
    (BA_ARM_HEADER, "truncated Mach-O load commands"),
    (BA_ARM_HEADER[:16] + bytes.fromhex("04000000") + BA_ARM_HEADER[20:]
     + BA_BUILD_VERSION, "truncated Mach-O load commands"),
    (BA_ARM_HEADER + BA_BUILD_VERSION[:4] + bytes.fromhex("04000000")
     + BA_BUILD_VERSION[8:], "load-command size"),
    (BA_ARM_HEADER + BA_BUILD_VERSION[:8] + bytes.fromhex("02000000")
     + BA_BUILD_VERSION[12:], "other than macOS"),
    (BA_ARM_HEADER + bytes.fromhex("01000000") + BA_BUILD_VERSION[4:],
     "one unambiguous"),
])
def testInvalidNativeMetadataIsRefused(
    moduleNativeWheel, pathTemporary, baExecutable, sMessage,
):
    pathExecutable = _fpathStageExecutable(pathTemporary, baExecutable)
    with pytest.raises(ValueError, match=sMessage):
        moduleNativeWheel._ftReadMacExecutablePlatform(pathExecutable)


def testEditableStagesOnceBeforeTagAndMetadata(moduleNativeWheel, pathTemporary):
    pathMetadata = pathTemporary / "vaibify-test.dist-info"
    pathMetadata.mkdir()
    (pathMetadata / "METADATA").write_text("Name: vaibify-test\n")
    (pathMetadata / "WHEEL").write_text("Tag: stale-interpreter-tag\n")
    listEvents = []
    genericWheel = moduleNativeWheel.NativeWheel()
    genericWheel.tBaseTag = ("cp39", "cp39", "macosx_10_9_universal2")
    genericWheel.data_dir = "vaibify-test.data"
    genericWheel.bdist_dir = str(pathTemporary / "not-yet-built")
    genericWheel.listEvents = listEvents
    genericEditable = moduleNativeWheel.NativeEditableWheel()
    genericEditable.listEvents = listEvents
    genericEditable.genericWheel = genericWheel
    genericEditable.dist_dir = pathTemporary / "dist"
    genericEditable.dist_info_dir = pathMetadata
    genericEditable.distribution = types.SimpleNamespace(name="vaibify-test")
    genericEditable.run()
    assert listEvents == [
        "ensure-metadata", "reinitialize-bdist_wheel", "namespaces", "build",
        "metadata-tag", "strategy", "strategy-write",
    ]
    sExpected = "cp39-cp39-macosx_11_0_arm64"
    assert genericEditable.sActualTag == sExpected
    pathWheel = genericEditable.dist_dir / ("vaibify-test-0.editable-" + sExpected + ".whl")
    assert pathWheel.read_text() == "Tag: " + sExpected
    assert not Path(genericWheel.bdist_dir).exists()



def testCandidateHigherMinimumControlsThePairFloor(moduleNativeWheel, pathTemporary):
    pathJournal = _fpathStageExecutable(pathTemporary, BA_ARM_HEADER + BA_BUILD_VERSION)
    baHigher = bytes.fromhex("32000000180000000100000000000e0000050f0000000000")
    pathJournal.with_name("vaibify-native-candidate").write_bytes(BA_ARM_HEADER + baHigher)
    genericCommand = moduleNativeWheel.NativeWheel()
    genericCommand.tBaseTag = ("cp314", "cp314", "macosx_10_15_universal2")
    genericCommand.bdist_dir = str(pathTemporary / "wheel")
    genericCommand.data_dir = "vaibify-test.data"
    assert genericCommand.get_tag() == ("cp314", "cp314", "macosx_14_0_arm64")


@pytest.mark.parametrize("sChange", ["missing", "third", "symlink", "mode", "cpu", "malformed"])
def testTheMacPairCannotHideAnInvalidCandidate(moduleNativeWheel, pathTemporary, sChange):
    pathJournal = _fpathStageExecutable(pathTemporary, BA_ARM_HEADER + BA_BUILD_VERSION)
    pathCandidate = pathJournal.with_name("vaibify-native-candidate")
    if sChange == "missing":
        pathCandidate.unlink()
    elif sChange == "third":
        pathJournal.with_name("foreign-native").write_bytes(b"unexpected")
    elif sChange == "symlink":
        pathCandidate.unlink()
        pathCandidate.symlink_to(pathJournal)
    elif sChange == "mode":
        pathCandidate.chmod(0o600)
    elif sChange == "cpu":
        pathCandidate.write_bytes(BA_ARM_HEADER[:4] + bytes.fromhex("07000001") + BA_ARM_HEADER[8:] + BA_BUILD_VERSION)
    else:
        pathCandidate.write_bytes(b"truncated")
    genericCommand = moduleNativeWheel.NativeWheel()
    genericCommand.tBaseTag = ("cp39", "cp39", "macosx_10_9_universal2")
    genericCommand.bdist_dir = str(pathTemporary / "wheel")
    genericCommand.data_dir = "vaibify-test.data"
    with pytest.raises((ValueError, FileNotFoundError)):
        genericCommand.get_tag()


@pytest.fixture(name="moduleInstalledNativeHeader")
def fmoduleLoadInstalledNativeHeader():
    pathSource = Path(__file__).resolve().parents[1] / "tools" / "checkInstalledNativeCandidate.py"
    genericSpecification = importlib.util.spec_from_file_location(
        "vaibifyInstalledNativeHeaderFloorModel", pathSource,
    )
    moduleInstalledNativeHeader = importlib.util.module_from_spec(genericSpecification)
    genericSpecification.loader.exec_module(moduleInstalledNativeHeader)
    return moduleInstalledNativeHeader


@pytest.mark.parametrize("sExecutable", ["vaibify-journal", "vaibify-native-candidate"])
@pytest.mark.parametrize("baExecutable", [
    BA_ARM_HEADER + bytes.fromhex("32000000180000000100000000020e0000050f0000000000"),
    BA_ARM_HEADER + bytes.fromhex("32000000180000000100000001000e0000050f0000000000"),
    bytes.fromhex("cffaedfe07000001030000000200000001000000100000000000000000000000")
    + bytes.fromhex("2400000010000000010d0a0000050f00"),
])
def testUnrepresentableMacMinimumIsRefusedByBuildAndInstalledReaders(
    moduleNativeWheel, moduleInstalledNativeHeader, pathTemporary, sExecutable, baExecutable,
):
    pathJournal = _fpathStageExecutable(pathTemporary, BA_ARM_HEADER + BA_BUILD_VERSION)
    pathExecutable = pathJournal.with_name(sExecutable)
    pathExecutable.write_bytes(baExecutable)
    genericCommand = moduleNativeWheel.NativeWheel()
    genericCommand.tBaseTag = ("cp39", "cp39", "macosx_10_9_universal2")
    genericCommand.bdist_dir = str(pathTemporary / "wheel")
    genericCommand.data_dir = "vaibify-test.data"
    with pytest.raises(ValueError, match="cannot be represented exactly"):
        genericCommand.get_tag()
    with pytest.raises(ValueError, match="cannot be represented exactly"):
        moduleInstalledNativeHeader._fdictReadExecutable(pathExecutable)


def testInstalledMetadataReadsRepresentableMinimumInsteadOfSdk(
    moduleInstalledNativeHeader, pathTemporary,
):
    baCommand = bytes.fromhex("32000000180000000100000000000e0000050f0000000000")
    pathExecutable = _fpathStageExecutable(pathTemporary, BA_ARM_HEADER + baCommand)
    with pathExecutable.open("rb") as fileExecutable:
        assert moduleInstalledNativeHeader._DICT_NATIVE_METADATA["ftReadMacExecutablePlatform"](
            fileExecutable, pathExecutable.stat().st_size,
        ) == ("arm64", (14, 0))
