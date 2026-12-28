"""What Python writes for a few projects, and the versions it accepts, shared with Rust.

``rust/vaibify-app/src/reproduceScript.rs`` keeps its own copy of the fixed text
of ``reproduce.sh`` and of the accepted versions. The Rust tests read the same
file, so changing the fixed text or a version in one language alone fails one of
the two suites. So does a changed rule, where one of these projects uses it.
After a deliberate change, update the file and the Rust copy together.
"""
import hashlib
import json
from pathlib import Path

import pytest

from vaibify.reproducibility.reproduceScriptGenerator import (
    DICT_GENERATOR_VERSIONS, fsRenderReproduceScript, ftRenderReproductionFiles)
from vaibify.reproducibility.rerunAssessment import DICT_RERUN_PROCEDURES

_DICT_CORPUS = json.loads((Path(__file__).parent
    / "fixtures/reproduceScript/sharedExpectedOracles.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sCase"] for dictCase in _DICT_CORPUS["listCases"]])
def testPythonWritesTheFilesThatRustIsHeldTo(dictCase):
    listTexts = [fsRenderReproduceScript(dictCase["dictWorkflow"], 0)] + [
        sText for _sPath, sText in ftRenderReproductionFiles(dictCase["dictWorkflow"])]
    listDigests = [hashlib.sha256(sText.encode("utf-8")).hexdigest()
                   for sText in listTexts]
    assert listDigests == [dictCase[sKey] for sKey in (
        "sEarlierScriptSha256", "sScriptSha256", "sCheckerSha256")]


def testPythonAcceptsTheVersionsThatRustIsHeldTo():
    assert {str(iVersion): list(tEntry) for iVersion, tEntry
            in DICT_GENERATOR_VERSIONS.items()} == _DICT_CORPUS["dictGeneratorVersions"]
    assert {sDigest: list(tEntry) for sDigest, tEntry
            in DICT_RERUN_PROCEDURES.items()} == _DICT_CORPUS["dictProcedures"]
