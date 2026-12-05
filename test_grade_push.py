"""Dec 4 (Peter): monitor Grade B is paper-only and silent - no ntfy, no Telegram. A still pushes.
HR1 and the Hard Rock mispricing ping are separate lanes and are NOT muted by grade."""
import sharp_monitor as sm
assert sm.PUSH_GRADES == {"A"} and sm.grade_pushes("A") and not sm.grade_pushes("B") and not sm.grade_pushes("C")
src = open("sharp_monitor.py").read()
i = src.index("_push = ((PUSH_SHARP or p1_ok) and grade_pushes(grade)) or hr_ev or hr1_ok")
# the mute reaches BOTH channels: it skips notify() itself, which is what mirrors to Telegram
assert "notify if _push else" in src[i:i + 600]
# eligibility, export and grading are untouched: grade still rides on the record
assert 'score=score, grade=grade' in src
for lane in ("hr1_ok", "hr_ev"):
    assert f"or {lane}" in src[i:i + 120]
print("ok")
