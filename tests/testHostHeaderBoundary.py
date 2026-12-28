"""Independent Host literals against the fixed, actual Python predicate."""

import json
from pathlib import Path
import sys

import pytest

from vaibify.gui.serverMiddleware import fbIsAllowedHostHeader


PATH_CASES = Path(__file__).resolve().parent / "fixtures/hostHeaderBoundary/cases.json"
LIST_CASES = json.loads(PATH_CASES.read_text(encoding="utf-8"))["listCases"]


@pytest.mark.parametrize("dictCase", LIST_CASES, ids=lambda dictCase: dictCase["sId"])
def testNormalizedLatin1HostCasesMatchTheOriginalPythonPredicate(dictCase):
    fnSetPolicy = getattr(sys, "set_int_max_str_digits", None)
    iPriorPolicy = sys.get_int_max_str_digits() if fnSetPolicy is not None else 0
    bExpected = dictCase["bExpected"]
    if fnSetPolicy is None and dictCase["sId"] in {
        "digits-641-policy-640", "digits-4301-policy-4300",
    }:
        # These exact bytes also have independently expected unlimited-policy rows.
        dictUnlimited = next(dictOther for dictOther in LIST_CASES
                             if dictOther["iMaximumDigits"] == 0
                             and dictOther["sLatin1BytesHex"] == dictCase["sLatin1BytesHex"])
        bExpected = dictUnlimited["bExpected"]
    try:
        if fnSetPolicy is not None:
            fnSetPolicy(dictCase["iMaximumDigits"])
        sHost = bytes.fromhex(dictCase["sLatin1BytesHex"]).decode("latin1")
        assert fbIsAllowedHostHeader(sHost, dictCase["iExpectedPort"]) is bExpected
    finally:
        if fnSetPolicy is not None:
            fnSetPolicy(iPriorPolicy)
