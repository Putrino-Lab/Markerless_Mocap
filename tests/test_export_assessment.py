"""From the app's takes and scores to labelled joint-angle files, and batch processing finding takes."""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import session as ses  # noqa: E402

import export_assessment  # noqa: E402
import process_all  # noqa: E402


def make_session(tmp_path):
    settings = ses.Settings(tmp_path / "mocap-work", direct=True)
    st = ses.new_session(settings, "P001", 1, ["fma-ue"], "OG", dict(age=61, sex="male", condition="Stroke",
                                                                     affected_side="left"), "Sam Example")
    done = []
    for task, seconds in (("a3-lumbar", 8.0), ("a3-lumbar", 6.5), ("c-grasp-e", 5.0)):
        k = ses.new_take(settings, st, "fma-ue", task)
        Path(k["folder"]).mkdir(parents=True)
        (Path(k["folder"]) / "session.json").write_text("{}")
        ses.begin_take(settings, st, k)
        done.append(ses.finish_take(settings, st, "fma-ue", k["id"], dict(duration_s=seconds, status="ok", cameras=[])))
    ses.set_score(settings, st, "fma-ue", done[0]["id"], "a3-lumbar", 1)
    ses.set_score(settings, st, "fma-ue", done[1]["id"], "a3-lumbar", 2)
    ses.discard_take(settings, st, "fma-ue", done[2]["id"])
    for k in done[:2]:                                           # as processing leaves them
        out = Path(k["folder"]) / "processed"
        out.mkdir()
        (out / "angles.csv").write_text("frame,seconds,clock_time,L_elbow_flexion_deg\n0,0.000,t,10.0\n1,0.033,t,11.5\n")
    return settings, st, done


def test_export(tmp_path):
    settings, st, done = make_session(tmp_path)
    folder = Path(st["assessments"]["fma-ue"]["folder"])
    out = export_assessment.export(folder)
    names = sorted(p.name for p in out.iterdir())
    assert names == ["all_takes_angles.csv", "fma-ue_left_a3-lumbar_take1_angles.csv",
                     "fma-ue_left_a3-lumbar_take2_angles.csv", "takes_index.csv"]     # the discarded take is left out
    index = list(csv.DictReader(open(out / "takes_index.csv", encoding="utf-8")))
    assert [(r["take"], r["score_a3-lumbar"], r["task_score"], r["task_max"]) for r in index] == [
        ("1", "1", "1", "2"), ("2", "2", "2", "2")]
    assert index[0]["age"] == "61" and index[0]["arm"] == "left" and index[0]["section"] == "A. Upper extremity"
    rows = list(csv.DictReader(open(out / "all_takes_angles.csv", encoding="utf-8")))
    assert len(rows) == 4 and rows[2]["take"] == "2" and rows[2]["L_elbow_flexion_deg"] == "10.0"
    assert all("Sam" not in p.read_text(encoding="utf-8") for p in out.iterdir())


def test_batch_processing_finds_takes(tmp_path):
    settings, st, done = make_session(tmp_path)
    found = process_all.recordings(settings.recordings_dir)
    assert {d.name for d in found} == {Path(k["folder"]).name for k in done}
    todo = process_all.to_process(found)
    assert {d.name for d in todo} == {Path(k["folder"]).name for k in done[:2]}          # not the discarded one
    assert process_all.day_of(todo[0]) == st["date"]
    assert json.loads((todo[0] / "take.json").read_text())["kept"]
