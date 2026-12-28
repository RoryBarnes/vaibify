"""Derive wheel metadata from the exact two native executables.

Both configured native thin executables are inspected here;
adding native libraries requires an architecture check. The method names
get_tag, run, and _create_wheel_file are setuptools command overrides.

Editable command sequencing is adapted from setuptools 82.0.1:
https://github.com/pypa/setuptools/blob/v82.0.1/setuptools/command/editable_wheel.py
The upstream permission notice below applies to that adaptation:
https://github.com/pypa/setuptools/blob/v82.0.1/LICENSE

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to
deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or
sell copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
IN THE SOFTWARE.
"""

import os
from pathlib import Path
import shutil
import stat
import runpy
from tempfile import TemporaryDirectory

from setuptools.command.bdist_wheel import bdist_wheel as WheelCommand
from setuptools.command.editable_wheel import editable_wheel as EditableWheelCommand
from setuptools.compat import py310 as modulePythonCompatibility
from wheel.wheelfile import WheelFile

_DICT_NATIVE_METADATA = runpy.run_path(str(Path(__file__).with_name("nativeExecutableMetadata.py")))


def _ftReadMacExecutablePlatform(pathExecutable):
    with pathExecutable.open("rb") as fileExecutable:
        return _DICT_NATIVE_METADATA["ftReadMacExecutablePlatform"](fileExecutable, os.fstat(fileExecutable.fileno()).st_size)


class NativeWheel(WheelCommand):
    """Keep setuptools' interpreter/ABI tags and inspect the staged RustBin."""

    def get_tag(self):
        tBaseTag = super().get_tag()
        if not tBaseTag[2].startswith("macosx_"):
            return tBaseTag
        pathScripts = Path(self.bdist_dir) / self.data_dir / "scripts"
        saExpected = ("vaibify-journal", "vaibify-native-candidate")
        if sorted(pathFile.name for pathFile in pathScripts.iterdir()) != sorted(saExpected):
            raise ValueError("The staged wheel must contain exactly the two native executables.")
        listPlatforms = []
        for sName in saExpected:
            pathExecutable = pathScripts / sName
            tMetadata = pathExecutable.lstat()
            if not stat.S_ISREG(tMetadata.st_mode) or not stat.S_IMODE(tMetadata.st_mode) & 0o111:
                raise ValueError("Each staged native executable must be a regular executable file.")
            listPlatforms.append(_ftReadMacExecutablePlatform(pathExecutable))
        if len({tPlatform[0] for tPlatform in listPlatforms}) != 1:
            raise ValueError("The staged native executable CPUs must agree.")
        sArchitecture = listPlatforms[0][0]
        tMinimum = max(tPlatform[1] for tPlatform in listPlatforms)
        listPlatform = tBaseTag[2].split("_")
        tMinimum = max(tMinimum, (int(listPlatform[1]), int(listPlatform[2])))
        if tMinimum[0] > 10:
            tMinimum = (tMinimum[0], 0)
        # This normalized command option also prevents setuptools-rust from
        # re-expanding the payload tag from the interpreter's ARCHFLAGS.
        self.plat_name = "macosx_{}_{}_{}".format(*tMinimum, sArchitecture)
        return tBaseTag[0], tBaseTag[1], self.plat_name


class NativeEditableWheel(EditableWheelCommand):
    """Stage the RustBin before the pinned backend requests its wheel tag."""

    def run(self):
        try:
            self.dist_dir.mkdir(exist_ok=True)
            self._ensure_dist_info()
            self.reinitialize_command("bdist_wheel")
            genericWheel = self.get_finalized_command("bdist_wheel")
            self._create_wheel_file(genericWheel)
        except Exception as error:
            sProject = self.distribution.name or self.distribution.get_name()
            modulePythonCompatibility.add_note(
                error,
                f"An error occurred when building editable wheel for {sProject}.\n"
                "See debugging tips in: "
                "https://setuptools.pypa.io/en/latest/userguide/development_mode.html#debugging-tips",
            )
            raise

    def _create_wheel_file(self, genericWheel):
        genericDistributionInfo = self.get_finalized_command("dist_info")
        sDistributionName = genericDistributionInfo.name
        with TemporaryDirectory(suffix=".editable-wheel") as sUnpacked, \
                TemporaryDirectory(suffix=".build-lib") as sLibrary, \
                TemporaryDirectory(suffix=".build-temp") as sTemporary:
            pathDistributionInfo = Path(sUnpacked, Path(self.dist_info_dir).name)
            shutil.copytree(self.dist_info_dir, pathDistributionInfo)
            self._install_namespaces(sUnpacked, sDistributionName)
            listFiles, dictMapping = self._run_build_commands(
                sDistributionName, sUnpacked, sLibrary, sTemporary,
            )
            genericWheel.bdist_dir = sUnpacked
            sTag = "-".join(genericWheel.get_tag())
            genericWheel.write_wheelfile(str(pathDistributionInfo))
            pathWheel = Path(self.dist_dir, f"{sDistributionName}-0.editable-{sTag}.whl")
            if pathWheel.exists():
                pathWheel.unlink()
            genericStrategy = self._select_strategy(sDistributionName, sTag, sLibrary)
            with genericStrategy, WheelFile(pathWheel, "w") as genericArchive:
                genericStrategy(genericArchive, listFiles, dictMapping)
                genericArchive.write_files(sUnpacked)
        return pathWheel
