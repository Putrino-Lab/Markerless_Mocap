"""Write one test's takes as labelled joint-angle files, ready for analysis or machine learning.

The app runs this after processing. It reads the test folder's assessment.json (the takes,
their task and scores, written by the app) and each processed take's angles.csv, and writes:

    <test folder>\\export\\
        takes_index.csv          one row per kept take: arm, section, task, take number, duration,
                                 the score of every item of its task, the task's total, the examiner's
                                 comment on the scores, its angle file
        <test>_<arm>_<task>_take<n>_angles.csv
                                 that take's joint angles frame by frame, with the labels repeated
                                 on every row (study ID, visit, arm, task, take)
        all_takes_angles.csv     every kept take's angles in one long table, the same columns

Discarded takes are left out. Takes not processed yet are listed and skipped. Nothing here
names the participant: the study ID is the only identifier, and ages over 89 are written 90+.

    python processing\\export_assessment.py "C:\\...\\recordings\\2026-12-08_P001-v1_fma-ue"
"""
import argparse
import csv
import json
import sys
from pathlib import Path

LABELS = ["study_id", "visit", "test", "arm", "section", "task_id", "take", "take_id"]


def export(folder):
    folder = Path(folder)
    meta_path = folder / "assessment.json"
    if not meta_path.exists():
        raise SystemExit(f"No assessment.json in {folder}: is this a test folder made by the app?")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    out = folder / "export"
    out.mkdir(exist_ok=True)
    pat = meta.get("patient") or {}
    takes = [k for k in meta["takes"] if k["status"] == "kept" and k.get("folder") and k["task"] != "whole"]
    item_ids = list(meta.get("item_order", []))           # the form's order
    for k in meta["takes"]:
        for i in k["scores"]:
            if i not in item_ids:
                item_ids.append(i)
    take_json = {}
    for k in takes:
        p = folder / "takes" / k["folder"] / "take.json"
        take_json[k["id"]] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        for i in take_json[k["id"]].get("items", {}):
            if i not in item_ids:
                item_ids.append(i)

    written, missing, header = [], [], None
    all_path = out / "all_takes_angles.csv"
    with open(all_path, "w", newline="", encoding="utf-8") as fall:
        wall = csv.writer(fall)
        for k in takes:
            tj = take_json.get(k["id"], {})
            angles = folder / "takes" / k["folder"] / "processed" / "angles.csv"
            if not angles.exists():
                missing.append(k["id"])
                continue
            labels = [meta["study_id"], meta["visit"], meta["test"], k["arm"], tj.get("section", ""), k["task"],
                      k["n"], k["id"]]
            name = f"{meta['test']}_{k['arm']}_{k['task']}_take{k['n']}_angles.csv"
            with open(angles, newline="", encoding="utf-8") as fin, \
                    open(out / name, "w", newline="", encoding="utf-8") as fout:
                rows = csv.reader(fin)
                cols = next(rows)
                w = csv.writer(fout)
                w.writerow(LABELS + cols)
                if header is None:
                    header = LABELS + cols
                    wall.writerow(header)
                for r in rows:
                    w.writerow(labels + r)
                    wall.writerow(labels + r)
            written.append((k, name))

    by_id = {k["id"]: name for k, name in written}
    with open(out / "takes_index.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["study_id", "visit", "date", "test", "age", "sex", "condition", "affected_side", "arm", "section",
                    "task_id", "task", "take", "take_id", "duration_s", "check", "task_score", "task_max",
                    "items_scored"] + [f"score_{i}" for i in item_ids] + ["comment", "angles_file", "take_folder"])
        for k in takes:
            tj = take_json.get(k["id"], {})
            items = tj.get("items", {})
            scored = [k["scores"][i] for i in items if k["scores"].get(i) is not None]
            w.writerow([meta["study_id"], meta["visit"], meta["date"], meta["test"], pat.get("age", ""),
                        pat.get("sex", ""), pat.get("condition", ""), pat.get("affected_side", ""), k["arm"],
                        tj.get("section", ""), k["task"], tj.get("task", ""), k["n"], k["id"], k["duration_s"] or "",
                        k.get("check") or "", sum(scored) if scored else "",
                        sum(tj.get("item_max", {}).values()) or "",
                        f"{len(scored)}/{len(items)}"]
                       + [k["scores"].get(i, "") for i in item_ids]
                       + [k.get("comment", ""), by_id.get(k["id"], ""), k["folder"]])
    if not written:
        all_path.unlink(missing_ok=True)
    print(f"Wrote {len(written)} take(s) to {out}")
    if missing:
        print("Some takes aren't processed yet, so they have no angles:")
        for m in missing:
            print(f"  not processed: {m}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", help="a test folder made by the app, e.g. ...\\recordings\\2026-12-08_P001-v1_fma-ue")
    export(ap.parse_args(argv).folder)


if __name__ == "__main__":
    sys.exit(main())
