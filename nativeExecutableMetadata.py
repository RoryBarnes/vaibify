"""Pure Mach-O metadata shared by wheel construction and installed verification."""

import struct


def ftReadMacExecutablePlatform(fileExecutable, iExecutableBytes):
    baHeader = fileExecutable.read(32)
    if len(baHeader) != 32:
        raise ValueError("The staged native executable has a truncated Mach-O header.")
    tHeader = struct.unpack("<8I", baHeader)
    dictArchitectures = {0x0100000C: "arm64", 0x01000007: "x86_64"}
    if tHeader[0] != 0xFEEDFACF or tHeader[1] not in dictArchitectures or tHeader[3] != 2:
        raise ValueError("The staged native executable must be a native thin ARM64 or x86_64 Mach-O executable.")
    iCommandEnd = 32 + tHeader[5]
    if iCommandEnd > iExecutableBytes or tHeader[4] > tHeader[5] // 8:
        raise ValueError("The staged native executable has truncated Mach-O load commands.")
    listVersions = []
    for _ in range(tHeader[4]):
        iPosition = fileExecutable.tell()
        baCommand = fileExecutable.read(8)
        if len(baCommand) != 8 or iPosition + 8 > iCommandEnd:
            raise ValueError("The staged native executable has a truncated Mach-O load command.")
        iCommand, iSize = struct.unpack("<2I", baCommand)
        if iSize < 8 or iPosition + iSize > iCommandEnd:
            raise ValueError("The staged native executable has an invalid Mach-O load-command size.")
        if iCommand == 0x32:
            if iSize < 24:
                raise ValueError("The staged native executable has a truncated build-version command.")
            iPlatform, iVersion = struct.unpack("<2I", fileExecutable.read(8))
            if iPlatform != 1:
                raise ValueError("The staged native executable targets a platform other than macOS.")
            listVersions.append((iVersion >> 16, (iVersion >> 8) & 255, iVersion & 255))
        elif iCommand == 0x24:
            if iSize < 16:
                raise ValueError("The staged native executable has a truncated macOS-version command.")
            iVersion = struct.unpack("<I", fileExecutable.read(4))[0]
            listVersions.append((iVersion >> 16, (iVersion >> 8) & 255, iVersion & 255))
        fileExecutable.seek(iPosition + iSize)
    if fileExecutable.tell() != iCommandEnd or len(listVersions) != 1:
        raise ValueError("The staged native executable must declare one unambiguous macOS minimum version.")
    tMinimum = listVersions[0]
    if tMinimum[0] < 10 or (tHeader[1] == 0x0100000C and tMinimum[0] < 11):
        raise ValueError("The staged native executable declares an unsupported macOS minimum version.")
    if tMinimum[2] != 0 or (tMinimum[0] >= 11 and tMinimum[1] != 0):
        raise ValueError(
            "The native executable macOS minimum {}.{}.{} cannot be represented "
            "exactly by a wheel tag.".format(*tMinimum)
        )
    return dictArchitectures[tHeader[1]], tMinimum[:2]
