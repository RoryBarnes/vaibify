"""Every bundled third-party file is named, by version, in the shipped notices.

The dashboard serves xterm.js (MIT) and PDF.js (Apache-2.0) from
``vaibify/gui/static/vendor``. Both licenses require their text to
travel with the software, and for months neither did: the MIT notice
appeared nowhere in the repository and the Apache text was not shipped.
These tests keep the notices honest as the bundle changes: a new file,
or an upgrade whose version the notices do not name, fails here rather
than shipping without its license.
"""

import re
from pathlib import Path

PATH_REPOSITORY = Path(__file__).resolve().parent.parent
PATH_VENDOR = PATH_REPOSITORY / "vaibify" / "gui" / "static" / "vendor"
S_NOTICES_NAME = "thirdPartyNotices.txt"

# The package and version each bundled file claims, from the file's own
# header or body; the notices must name the same pair.
DICT_PACKAGE_BY_VENDORED_FILE = {
    "xterm.min.js": ("@xterm/xterm", "5.5.0"),
    "xterm.min.css": ("@xterm/xterm", "5.5.0"),
    "addon-fit.min.js": ("@xterm/addon-fit", "0.10.0"),
    "addon-unicode11.min.js": ("@xterm/addon-unicode11", "0.8.0"),
    "pdf.min.js": ("pdfjs-dist", "3.11.174"),
    "pdf.worker.min.js": ("pdfjs-dist", "3.11.174"),
}


def _fsReadNotices():
    return (PATH_VENDOR / S_NOTICES_NAME).read_text(encoding="utf-8")


def testEveryVendoredFileHasANoticeEntry():
    listVendored = sorted(
        pathFile.name for pathFile in PATH_VENDOR.iterdir()
        if pathFile.is_file() and pathFile.name != S_NOTICES_NAME)
    assert listVendored == sorted(DICT_PACKAGE_BY_VENDORED_FILE), (
        "a bundled file was added or removed without updating the "
        "third-party notices and this table")


def testEachNoticeNamesTheVersionTheFileCarries():
    sNotices = _fsReadNotices()
    for sFile, (sPackage, sVersion) in DICT_PACKAGE_BY_VENDORED_FILE.items():
        sContent = (PATH_VENDOR / sFile).read_text(
            encoding="utf-8", errors="replace")
        assert sVersion in sContent, (
            f"{sFile} no longer says it is version {sVersion}: the bundle "
            "was upgraded, so its notice must be updated too")
        assert re.search(
            re.escape(sFile) + r"\s+" + re.escape(f"{sPackage} {sVersion}"),
            sNotices), f"the notices do not list {sFile} as {sPackage} {sVersion}"


def testTheNoticesCarryEachLicenseInFull():
    sNotices = _fsReadNotices()
    assert sNotices.count(
        "Permission is hereby granted, free of charge") == 2
    assert "Copyright (c) 2012-2013, Christopher Jeffrey" in sNotices
    assert "Apache License\n                           Version 2.0" in sNotices
    assert "END OF TERMS AND CONDITIONS" in sNotices
    assert "Copyright 2023 Mozilla Foundation" in sNotices


def testTheNoticesShipWithTheBundle():
    """The wheel's package data takes every file in the vendor directory."""
    sPyproject = (PATH_REPOSITORY / "pyproject.toml").read_text(
        encoding="utf-8")
    assert '"vaibify.gui" = ["static/*", "static/vendor/*"]' in sPyproject
