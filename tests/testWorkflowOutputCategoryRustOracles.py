"""Fixed original-Python output categories against shared independent literals.

This compares normalized metadata values and ordered path text only. It
does not create an archive, open a projected path or grant file access.
"""

import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import workflowManager


_PATH_CORPUS = Path(__file__).parent / "fixtures/workflowOutputCategories/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sCase"] for dictCase in _DICT_CORPUS["listCases"]])
def testTheOriginalPythonOutputCategoriesMatchIndependentLiterals(dictCase):
    assert _DICT_CORPUS["iSchemaVersion"] == 1
    assert hashlib.sha256(Path(workflowManager.__file__).read_bytes()).hexdigest() == (
        _DICT_CORPUS["dictPythonSourceSha256"]["workflowManager"])
    sOperation = dictCase["sOperation"]
    if sOperation == "fileCategory":
        jsonActual = workflowManager.fsGetFileCategory(
            dictCase["jsonStep"], dictCase["sFilePath"])
    elif sOperation == "plotCategory":
        jsonActual = workflowManager.fsGetPlotCategory(
            dictCase["jsonStep"], dictCase["sFilePath"])
    elif sOperation == "archiveFiles":
        jsonActual = workflowManager.flistCollectArchiveFiles(
            dictCase["jsonWorkflow"], dictCase["sArrayKey"])
    elif sOperation == "supportingFiles":
        jsonActual = workflowManager.flistCollectSupportingFiles(
            dictCase["jsonWorkflow"], dictCase["sArrayKey"])
    elif sOperation == "archivePlots":
        jsonActual = workflowManager.flistCollectArchivePlots(dictCase["jsonWorkflow"])
    elif sOperation == "archiveData":
        jsonActual = workflowManager.flistCollectArchiveDataFiles(dictCase["jsonWorkflow"])
    elif sOperation == "supportingPlots":
        jsonActual = workflowManager.flistCollectSupportingPlots(dictCase["jsonWorkflow"])
    else:
        assert sOperation == "supportingData"
        jsonActual = workflowManager.flistCollectSupportingDataFiles(dictCase["jsonWorkflow"])
    assert jsonActual == dictCase["jsonExpected"]
