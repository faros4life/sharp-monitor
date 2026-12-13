"""Dec 13: the VOIDED line in the public run LOG must not carry dollar stakes."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import executor as ex  # noqa: E402


def test_void_log_redacts_dollars():
    ex.LOG.clear()
    ex.registry.enabled = lambda: False
    ex.send = lambda *a, **k: None
    ex._release_claim = lambda *a, **k: None
    why = ("shared ledger refused before submission (ReservationRefused: stake 162.18 exceeds the "
           "reserved 156.0 - not trimmed, refused)")
    ex.void_intent("abc123", "novig", why, key="NHL|A @ B|side|A")
    line = next(l for l in ex.LOG if "VOIDED" in l)
    assert "162.18" not in line and "156" not in line, line
    assert "stake <amt>" in line, line
    ex.LOG.clear()
    ex.void_intent("abc124", "prophetx", "ProphetX ladder can't cover $25+ at the alert number (have $12.40)", key="k")
    line = next(l for l in ex.LOG if "VOIDED" in l)
    assert "12.40" not in line and "$25" not in line, line
    assert "0.8719u" in ex.re.sub(r"(\$\s?|\bstake |\breserved )\d[\d,]*(\.\d+)?", r"\1<amt>",
                                  "0.0000u free, 0.8719u requested")


if __name__ == "__main__":
    test_void_log_redacts_dollars()
    print("ok")
