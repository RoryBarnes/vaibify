"""Derive wheel metadata from the native journal executable.

Only the configured native thin journal executable is inspected here;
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
import struct
from tempfile import TemporaryDirectory

from setuptools.command.bdist_wheel import bdist_wheel as WheelCommand
from setuptools.command.editable_wheel import editable_wheel as EditableWheelCommand
from setuptools.compat import py310 as modulePythonCompatibility
from wheel.wheelfile import WheelFile


def _ftReadMacExecutablePlatform(pathExecutable):
    with pathExecutable.open("rb") as fileExecutable:
        baHeader = fileExecutable.read(32)
        if len(baHeader) != 32:
            raise ValueError("The staged journal executable has a truncated Mach-O header.")
        tHeader = struct.unpack("<8I", baHeader)
        dictArchitectures = {0x0100000C: "arm64", 0x01000007: "x86_64"}
        if tHeader[0] != 0xFEEDFACF or tHeader[1] not in dictArchitectures or tHeader[3] != 2:
            raise ValueError("The staged journal must be a native thin ARM64 or x86_64 Mach-O executable.")
        iCommandEnd = 32 + tHeader[5]
        if iCommandEnd > os.fstat(fileExecutable.fileno()).st_size or tHeader[4] > tHeader[5] // 8:
            raise ValueError("The staged journal has truncated Mach-O load commands.")
        listVersions = []
        for _ in range(tHeader[4]):
            iPosition = fileExecutable.tell()
            baCommand = fileExecutable.read(8)
            if len(baCommand) != 8 or iPosition + 8 > iCommandEnd:
                raise ValueError("The staged journal has a truncated Mach-O load command.")
            iCommand, iSize = struct.unpack("<2I", baCommand)
            if iSize < 8 or iPosition + iSize > iCommandEnd:
                raise ValueError("The staged journal has an invalid Mach-O load-command size.")
            if iCommand == 0x32:
                if iSize < 24:
                    raise ValueError("The staged journal has a truncated build-version command.")
                iPlatform, iVersion = struct.unpack("<2I", fileExecutable.read(8))
                if iPlatform != 1:
                    raise ValueError("The staged journal targets a platform other than macOS.")
                listVersions.append((iVersion >> 16, (iVersion >> 8) & 255))
            elif iCommand == 0x24:
                if iSize < 16:
                    raise ValueError("The staged journal has a truncated macOS-version command.")
                iVersion = struct.unpack("<I", fileExecutable.read(4))[0]
                listVersions.append((iVersion >> 16, (iVersion >> 8) & 255))
            fileExecutable.seek(iPosition + iSize)
        if fileExecutable.tell() != iCommandEnd or len(listVersions) != 1:
            raise ValueError("The staged journal must declare one unambiguous macOS minimum version.")
        tMinimum = listVersions[0]
        if tMinimum[0] < 10 or (tHeader[1] == 0x0100000C and tMinimum[0] < 11):
            raise ValueError("The staged journal declares an unsupported macOS minimum version.")
        return dictArchitectures[tHeader[1]], tMinimum


class NativeWheel(WheelCommand):
    """Keep setuptools' interpreter/ABI tags and inspect the staged RustBin."""

    def get_tag(self):
        tBaseTag = super().get_tag()
        if not tBaseTag[2].startswith("macosx_"):
            return tBaseTag
        pathExecutable = Path(self.bdist_dir) / self.data_dir / "scripts" / "vaibify-journal"
        sArchitecture, tMinimum = _ftReadMacExecutablePlatform(pathExecutable)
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
