"""Committed editor exports keep backend tests independent of Node and sibling repos."""

import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path


@lru_cache
def _export():
    return json.loads((Path(__file__).parent / "fixtures/frontend_api_inputs.json").read_text(encoding="utf-8"))


def frontend_payload(identifier, *, customized=False):
    key = identifier + (":customized" if customized else "")
    return deepcopy(_export()["payloads"][key])


def frontend_contract(name):
    return deepcopy(_export()["contracts"][name])
