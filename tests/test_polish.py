import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.polish import polish_fields

class _Block:
    type = "tool_use"
    def __init__(self, d): self.input = d
class _Resp:
    def __init__(self, d): self.content = [_Block(d)]
class Stub:
    def __init__(self, d): self._d = d
    def create_message(self, **k): return _Resp(self._d)
class Boom:
    def create_message(self, **k): raise RuntimeError("down")

GOOD = {"weather":"Clear, mild.","site_conditions":"Dry.","narrative":"Walked level 3.","recommendations":"Follow up."}

def test_cleans_fields():
    out = polish_fields("clear n mild","bone dry","walked lvl3","follow up pls", Stub(GOOD))
    assert out == ("Clear, mild.","Dry.","Walked level 3.","Follow up.")

def test_failure_falls_back():
    orig = ("a","b","c","d")
    assert polish_fields(*orig, Boom()) == orig

def test_all_empty_skips():
    assert polish_fields("","","","", Boom()) == ("","","","")  # no call made, no raise

def test_empty_input_stays_empty_even_if_model_fills():
    # model wrongly returns text for an empty field; we keep it empty
    out = polish_fields("weather here","","","", Stub({"weather":"Clean.","site_conditions":"X","narrative":"Y","recommendations":"Z"}))
    assert out[1] == "" and out[2] == "" and out[3] == ""
