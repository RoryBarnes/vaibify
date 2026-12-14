"""Original Python SAVE value comparison; no file save, clock or byte oracle."""

import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from vaibify.gui import stateManager, workflowManager
from vaibify.reproducibility import syncBookkeeping

PATH_ROOT = Path(__file__).resolve().parents[1]
PATH_CASES = PATH_ROOT / "tests/fixtures/workflowSaveProjection/sharedExpectedOracles.json"
LIST_CASES = json.loads(PATH_CASES.read_text(encoding="utf-8"))["listAccepted"]
DICT_SOURCE_DIGESTS = {
    "vaibify/gui/workflowManager.py": "0f0307d970af2a1d636e4bbbdfdf1b05e3aa578adf3e25bd055f75b0fa7afa22",
    "vaibify/gui/stateManager.py": "e6398324fa889e06eb58dd862388a8a2df4732c3d31b46aee08389d97b5af8f2",
    "vaibify/reproducibility/syncBookkeeping.py": "8ab7bde967bf465df6d50e165f1fb8fdcb3332a9d651d68c6213e1c0a9d18437",
}


def fsCompareDecodedValues(jsonValue):
    """Keep bool/int and int/float distinctions; this is not project serialization."""
    return json.dumps(jsonValue, sort_keys=True, ensure_ascii=True,
        allow_nan=False, separators=(",", ":"))


def test_original_save_value_reference_sources_remain_fixed():
    for sRelative, sDigest in DICT_SOURCE_DIGESTS.items():
        assert hashlib.sha256((PATH_ROOT / sRelative).read_bytes()).hexdigest() == sDigest


@pytest.mark.parametrize("dictCase", LIST_CASES, ids=[dictCase["sName"] for dictCase in LIST_CASES])
def test_original_python_projects_the_three_presealed_save_values(dictCase):
    jsonWorkflow = copy.deepcopy(dictCase["jsonWorkflow"])
    sOriginal = fsCompareDecodedValues(jsonWorkflow)
    with patch.object(stateManager, "_fsCurrentUtcIso", lambda: dictCase["sTimestamp"]):
        dictClean = workflowManager._fdictStripComputedFields(jsonWorkflow)
        dictDefinition, dictState = stateManager.ftSplitMergedDict(dictClean)
        dictBookkeeping = syncBookkeeping.fdictExtractSyncBookkeeping(dictDefinition)
    dictActual = {"dictDeclarative": dictDefinition, "dictState": dictState,
        "dictBookkeeping": dictBookkeeping}
    assert fsCompareDecodedValues(dictActual) == fsCompareDecodedValues(dictCase["dictExpected"])
    assert fsCompareDecodedValues(jsonWorkflow) == sOriginal
