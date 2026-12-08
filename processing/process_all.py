"""Process every recording from one session day in one go.

In the Miniforge Prompt, from the repo folder:

    conda activate mocap-process
    python processing\\process_all.py 2026-12-01
    python processing\\process_all.py latest            (the newest day that has recordings)

For each recording made that day it runs the same steps as process_recording.py, using that
day's calib-start calibration (calib-end if calib-start hasn't been calibrated). Calibration,
test and aim recordings are skipped, and so are recordings that are already processed, unless
you add --redo. Run calibrate.py for the day first.

Boxes around the participant (regions.json from pick_regions.py): a recording without its own
uses the boxes of another recording from the same day, since the cameras didn't move. If no
recording that day has boxes, it stops and asks you to draw them once. --whole-picture skips
the boxes altogether.

Any other option is passed on to process_recording.py, e.g. --no-videos or --cutoff 6.
MediaPipe takes about 1-1.5 hours per 10 minutes of three cameras, so leave it running; if it
stops, run the same command again and it carries on where it left off.

Takes recorded task by task in the app (<test folder>\\takes\\...) are processed like any
recording; discarded takes are skipped. Afterwards each test folder's joint-angle files are
written again (export_assessment.py: one file per take, named by task, and takes_index.csv).

At the end it lists every recording with how much of each arm it tracked in 3D, and saves the
list as processing_<day>.csv in the recordings folder.
"""
import argparse
import csv
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_io  # noqa: E402

SKIP_WORDS = ("calib", "test", "aim")


def label_of(folder):
    """'2026-12-01_115239_arat' -> 'arat'."""
    parts = folder.name.split("_", 2)
    return parts[2] if len(parts) == 3 else folder.name


def day_of(folder):
    return folder.name[:10]


def recordings(base):
    """Recording folders, and the takes the app saves inside each test folder (<test folder>/takes/*)."""
    base = Path(base)
    if not base.exists():
        raise SystemExit(f"There's no recordings folder at {base}.")
    found = [d for d in base.iterdir() if d.is_dir() and (d / "session.json").exists()]
    found += [d for d in base.glob("*/takes/*") if d.is_dir() and (d / "session.json").exists()]
    return sorted(found, key=lambda d: d.name)


def discarded(folder):
    """A take marked Discard in the app (take.json says so): left out."""
    p = Path(folder) / "take.json"
    try:
        return p.exists() and not json.loads(p.read_text()).get("kept", True)
    except ValueError:
        return False


def pick_day(folders, day):
    days = sorted({day_of(d) for d in folders})
    if not days:
        raise SystemExit("No recordings found.")
    if day == "latest":
        return days[-1]
    if day not in days:
        raise SystemExit(f"No recordings from {day}. Days with recordings: {', '.join(days[-8:])}")
    return day


def pick_calibration(folders):
    """That day's newest calibrated calib-start, else calib-end."""
    for word in ("calib-start", "calib-end"):
        done = [d for d in folders if label_of(d).endswith(word) and (d / "camera_calibration.toml").exists()]
        if done:
            return done[-1]
    raise SystemExit("None of this day's calibration recordings has been calibrated yet. Run "
                     "python processing\\calibrate.py calib-end and calibrate.py calib-start first.")


def to_process(folders):
    return [d for d in folders if not any(w in label_of(d).lower() for w in SKIP_WORDS) and not discarded(d)]


def share_regions(todo, folders):
    """Copy regions.json from a recording that has one to those that don't. Returns the donor or None."""
    have = [d for d in folders if (d / "regions.json").exists()]
    if not have:
        return None
    donor = have[-1]
    for d in todo:
        if not (d / "regions.json").exists():
            shutil.copyfile(donor / "regions.json", d / "regions.json")
            print(f"  {d.name}: using the boxes from {donor.name}")
    return donor


def arm_coverage(processed):
    """Share of frames with the whole right / left arm in 3D, from quality.csv."""
    path = Path(processed) / "quality.csv"
    if not path.exists():
        return None, None
    rows = list(csv.DictReader(open(path)))
    if not rows:
        return None, None
    return tuple(sum(int(r[k]) for r in rows) / len(rows) for k in ("R_arm_3d", "L_arm_3d"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day", help="a day like 2026-12-01, or 'latest'")
    ap.add_argument("--calibration", help="a calibration .toml or calibration recording (default: the day's own)")
    ap.add_argument("--redo", action="store_true", help="process recordings that are already processed again")
    ap.add_argument("--base", type=Path, default=session_io.RECORDINGS_DIR, help="the recordings folder")
    args, passed_on = ap.parse_known_args(argv)

    folders = recordings(args.base)
    day = pick_day(folders, args.day)
    folders = [d for d in folders if day_of(d) == day]
    cal = Path(args.calibration) if args.calibration else pick_calibration(folders)
    todo = to_process(folders)
    print(f"{day}: {len(todo)} recording(s) to look at, calibration {cal.name}")
    if not todo:
        return []

    if "--whole-picture" not in passed_on:
        if share_regions(todo, folders) is None:
            raise SystemExit("No recording from this day has boxes around the participant yet. Draw them once:\n"
                             f"  python processing\\pick_regions.py {todo[0].name}\n"
                             "then run this again (the other recordings use the same boxes). "
                             "Or add --whole-picture if nobody else was in the room.")

    import process_recording
    results = []
    console = sys.stdout
    for i, rec in enumerate(todo, 1):
        done = (rec / "processed" / "run_info.json").exists()
        if done and not args.redo:
            print(f"\n[{i}/{len(todo)}] {rec.name}: already processed, skipping (--redo to do it again)")
            results.append((rec, "already done", rec / "processed"))
            continue
        print(f"\n[{i}/{len(todo)}] {rec.name}")
        try:
            out = process_recording.main([str(rec), "--calibration", str(cal)] + passed_on)
            results.append((rec, "done", out))
        except KeyboardInterrupt:
            sys.stdout = console
            print("\nStopped. Run the same command again to carry on.")
            raise
        except (SystemExit, Exception) as e:   # one bad recording shouldn't stop the rest
            sys.stdout = console
            print(f"  FAILED: {e}")
            results.append((rec, f"failed: {e}", None))
        finally:
            sys.stdout = console

    tests = sorted({d.parent.parent for d in todo if d.parent.name == "takes" and (d.parent.parent / "assessment.json").exists()})
    if tests:
        import export_assessment
        for folder in tests:
            print()
            export_assessment.export(folder)

    table = Path(args.base) / f"processing_{day}.csv"
    with open(table, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["recording", "status", "right_arm_3d", "left_arm_3d", "processed_folder"])
        print(f"\n{'recording':<40} {'status':<14} right arm  left arm")
        for rec, status, out in results:
            r, lft = arm_coverage(out) if out else (None, None)
            pct = ["" if v is None else f"{100 * v:.0f}%" for v in (r, lft)]
            w.writerow([rec.name, status, pct[0], pct[1], str(out or "")])
            print(f"{rec.name:<40} {status[:14]:<14} {pct[0]:>9}  {pct[1]:>8}")
    print(f"\nSaved {table}")
    return results


if __name__ == "__main__":
    main()
