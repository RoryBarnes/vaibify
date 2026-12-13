"""Literal ordinary-value classifier contracts; no public Python replacement."""

import json
from pathlib import Path
import struct

import pytest

from vaibify.gui.pipelineUtils import fbStepIsInteractive, flistComputeAllStepLabels

PATH_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "stepInteractive"
DICT_CASES = json.loads((PATH_FIXTURE / "inputCases.json").read_text(encoding="utf-8"))
DICT_ORACLES = {dictCase["sCase"]: dictCase["bExpectedInteractive"] for dictCase in
                json.loads((PATH_FIXTURE / "sharedExpectedOracles.json").read_text(encoding="utf-8"))["listCases"]}


assert DICT_CASES["iSchemaVersion"] == 1 and len(DICT_CASES["listCases"]) == 89
assert len(DICT_ORACLES) == 101


@pytest.mark.parametrize("dictCase", DICT_CASES["listCases"], ids=lambda dictCase: dictCase["sCase"])
def testTheOrdinaryDecodedFlagMatchesItsLiteralOracle(dictCase):
    assert fbStepIsInteractive(dictCase["jsonStep"]) is DICT_ORACLES[dictCase["sCase"]]


@pytest.mark.parametrize("dictCase", DICT_CASES["listDecodedFloatCases"], ids=lambda dictCase: dictCase["sCase"])
def testTheDecodedFloatFlagUsesPythonTruthiness(dictCase):
    dFlag = struct.unpack(">d", bytes.fromhex(dictCase["sFloat64Bits"]))[0]
    assert fbStepIsInteractive({"bInteractive": dFlag}) is DICT_ORACLES[dictCase["sCase"]]


@pytest.mark.parametrize("iCase,dictCase", enumerate(DICT_CASES["listCanonicalIntegerCases"]))
def testTheCanonicalIntegerFlagDoesNotHaveAMachineWidthLimit(iCase, dictCase):
    iFlag = int(dictCase["sCanonicalDecimal"])
    assert fbStepIsInteractive({"bInteractive": iFlag}) is DICT_ORACLES["canonical-integer-" + str(iCase)]


def testTheRawFlagKindsFeedTheExistingPerKindLabels():
    dictCase = DICT_CASES["dictCompositionCase"]
    assert [fbStepIsInteractive(jsonStep) for jsonStep in dictCase["listSteps"]] == dictCase["listExpectedInteractive"]
    assert flistComputeAllStepLabels(dictCase["listSteps"]) == dictCase["saExpectedLabels"]


def testThePythonStripSetMatchesTheLiteralCodepoints():
    assert [iCodepoint for iCodepoint in range(0x110000) if chr(iCodepoint).isspace()] == DICT_CASES["listStripCodepoints"]


def testNoNonAsciiLowercaseCanSpellAFalseTokenCharacter():
    # Defend the finite token decision, not a general Unicode lower implementation.
    for iCodepoint in range(128, 0x110000):
        assert not any(sCharacter in "0aeflnosu" for sCharacter in chr(iCodepoint).lower()), iCodepoint
