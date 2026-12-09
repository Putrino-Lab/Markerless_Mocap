"""The clinical tests the app records, FMA-UE and ARAT, as tasks to record and items to score.

A task is one thing the participant does in front of the cameras (one recording, or
several takes of it). An item is one score on the form. Most tasks have one item; some
have several, e.g. the FMA-UE flexor synergy is one movement scored for six joints.

FMA-UE: Fugl-Meyer et al., Scand J Rehabil Med 1975; items and scoring as in the
University of Gothenburg protocol (updated 2015-03-11). Motor part A-D, max 66. The
sensation (H), passive joint motion and joint pain (J) parts are listed too, without a
recording. The score descriptions here are short paraphrases; the protocol is the reference.

ARAT: Lyle 1981; standardized by Yozbatiran, Der-Yeghiaian and Cramer, Neurorehabil Neural
Repair 2008. 19 items scored 0-3 in four subtests, max 57.
"""

NPF = [(0, "none"), (1, "partial"), (2, "full")]
REFLEX = [(0, "none"), (2, "can be elicited")]
LUMBAR = [(0, "can't, or hand stays in front of the hip bone"), (1, "hand gets behind the hip bone"),
          (2, "reaches the low back")]
FLEX = [(0, "arm goes out or elbow bends at once"), (1, "arm goes out or elbow bends on the way"),
        (2, "reaches it, no abduction or elbow bend")]
ABD = [(0, "palm turns up or elbow bends at once"), (1, "palm turns up or elbow bends on the way"),
       (2, "reaches 90°, elbow straight, palm down")]
PRONSUP = [(0, "can't take the position, no turning"), (1, "limited turning, holds the position"),
           (2, "full turning, holds the position")]
NORMAL_REFLEX = [(0, "2 of 3 markedly hyperactive"), (1, "1 markedly hyperactive, or 2 lively"),
                 (2, "at most 1 lively, none hyperactive")]
STABILITY = [(0, "under 15° active extension"), (1, "15°, but no resistance"), (2, "holds 15° against resistance")]
REPEATED = [(0, "can't do it voluntarily"), (1, "limited range"), (2, "full range, smooth")]
CIRCUMDUCTION = [(0, "can't do it voluntarily"), (1, "jerky or incomplete"), (2, "complete and smooth")]
HOOK = [(0, "can't"), (1, "holds the position, weak"), (2, "holds against resistance")]
TREMOR = [(0, "marked"), (1, "slight"), (2, "none")]
DYSMETRIA = [(0, "pronounced or unsystematic"), (1, "slight and systematic"), (2, "none")]
TIME = [(0, "6 s or more slower than the other side"), (1, "2-5 s slower"), (2, "under 2 s difference")]
TOUCH = [(0, "nothing felt"), (1, "reduced or altered"), (2, "normal")]
POSITION = [(0, "under 3/4 right, or none"), (1, "3/4 right, or clearly worse"), (2, "all right")]
MOTION = [(0, "only a few degrees"), (1, "decreased"), (2, "normal")]
PAIN = [(0, "marked pain"), (1, "some pain"), (2, "no pain")]
ARAT_SCORES = [(0, "can't do any part"), (1, "does part of it"), (2, "completes it, but slowly or with great difficulty"),
               (3, "normal")]


def tug(thing):
    return [(0, "can't"), (1, f"holds the {thing}, not against a tug"), (2, "holds against a tug")]


def task(task_id, section, name, how, items, record=True):
    """items: (item_id, name, part, options); a task with one item can give "" as the item name."""
    return dict(id=task_id, section=section, name=name, how=how, record=record,
                items=[dict(id=i, name=n or name, part=p, options=[dict(value=v, text=t) for v, t in o])
                       for i, n, p, o in items])


A, B, C, D = ("A. Upper extremity", "B. Wrist", "C. Hand", "D. Coordination/speed")
HJ = "H-J. Sensation, passive motion, pain (optional)"
JOINTS = [("shoulder-flexion", "Shoulder flexion (0-180°)"), ("shoulder-abduction", "Shoulder abduction (0-90°)"),
          ("shoulder-er", "Shoulder external rotation"), ("shoulder-ir", "Shoulder internal rotation"),
          ("elbow-flexion", "Elbow flexion"), ("elbow-extension", "Elbow extension"),
          ("forearm-pronation", "Forearm pronation"), ("forearm-supination", "Forearm supination"),
          ("wrist-flexion", "Wrist flexion"), ("wrist-extension", "Wrist extension"),
          ("finger-flexion", "Finger flexion"), ("finger-extension", "Finger extension")]

FMA_UE = {
    "key": "fma-ue",
    "name": "FMA-UE",
    "long_name": "Fugl-Meyer Assessment, upper extremity",
    "minutes": "20-30",
    "table": False,
    "max_score": 2,
    "setup": [
        "No table. Participant on a chair without armrests, feet on the floor, in the middle of every camera's view.",
        "Keep the space in front of and beside the participant clear: the arm reaches forward, out to the side and "
        "overhead.",
        "The examiner stands to the side so they don't block a camera, especially during the hand tasks.",
    ],
    "tasks": [
        task("a1-reflexes", A, "Reflexes", "Tap the biceps, finger flexor and triceps tendons.", [
            ("a1-flexors", "Flexors: biceps and/or finger flexors", "A.I", REFLEX),
            ("a1-extensors", "Extensors: triceps", "A.I", REFLEX)], record=False),
        task("a2-flexor-synergy", A, "Flexor synergy",
             "Hand from the opposite knee up to the ear on the same side, without help from gravity.", [
                 ("a2-retraction", "Shoulder retraction", "A.II", NPF),
                 ("a2-elevation", "Shoulder elevation", "A.II", NPF),
                 ("a2-abduction", "Shoulder abduction (90°)", "A.II", NPF),
                 ("a2-external-rotation", "Shoulder external rotation", "A.II", NPF),
                 ("a2-elbow-flexion", "Elbow flexion", "A.II", NPF),
                 ("a2-supination", "Forearm supination", "A.II", NPF)]),
        task("a2-extensor-synergy", A, "Extensor synergy", "Hand from the ear on the same side down to the opposite knee.", [
            ("a2-adduction-ir", "Shoulder adduction / internal rotation", "A.II", NPF),
            ("a2-elbow-extension", "Elbow extension", "A.II", NPF),
            ("a2-pronation", "Forearm pronation", "A.II", NPF)]),
        task("a3-lumbar", A, "Hand to lumbar spine", "Hand from the lap round to the small of the back.", [
            ("a3-lumbar", "", "A.III", LUMBAR)]),
        task("a3-flexion-90", A, "Shoulder flexion 0-90°",
             "Arm forward to shoulder height, elbow straight, forearm neutral.", [("a3-flexion-90", "", "A.III", FLEX)]),
        task("a3-pronsup-90", A, "Pronation-supination, elbow 90°",
             "Elbow bent to 90° at the side, shoulder at 0°: turn the palm up and down.",
             [("a3-pronsup-90", "", "A.III", PRONSUP)]),
        task("a4-abduction-90", A, "Shoulder abduction 0-90°",
             "Arm out to the side to shoulder height, elbow straight, palm down.", [("a4-abduction-90", "", "A.IV", ABD)]),
        task("a4-flexion-180", A, "Shoulder flexion 90-180°",
             "Arm forward and up overhead, elbow straight, forearm neutral.", [("a4-flexion-180", "", "A.IV", FLEX)]),
        task("a4-pronsup-0", A, "Pronation-supination, elbow straight",
             "Arm forward 30-90°, elbow straight: turn the palm up and down.", [("a4-pronsup-0", "", "A.IV", PRONSUP)]),
        task("a5-reflexes", A, "Normal reflex activity",
             "Only if part IV scored 6 (otherwise it counts 0). Biceps, triceps, finger flexors, compared with the "
             "other side.", [("a5-reflexes", "", "A.V", NORMAL_REFLEX)], record=False),
        task("b-stability-90", B, "Wrist stability, elbow 90°",
             "Elbow at 90°, palm down, shoulder at 0°. Wrist up 15°, then against resistance. Support at the elbow is "
             "allowed, not at the wrist.", [("b-stability-90", "", "B", STABILITY)]),
        task("b-repeated-90", B, "Wrist up and down, elbow 90°",
             "Same position, fingers slightly bent: bend the wrist up and down, repeatedly.",
             [("b-repeated-90", "", "B", REPEATED)]),
        task("b-stability-0", B, "Wrist stability, elbow straight",
             "Elbow straight, palm down, arm slightly forward and out. Wrist up 15°, then against resistance.",
             [("b-stability-0", "", "B", STABILITY)]),
        task("b-repeated-0", B, "Wrist up and down, elbow straight",
             "Same position: bend the wrist up and down, repeatedly.", [("b-repeated-0", "", "B", REPEATED)]),
        task("b-circumduction", B, "Wrist circumduction", "Elbow at 90°, palm down: circle the wrist.",
             [("b-circumduction", "", "B", CIRCUMDUCTION)]),
        task("c-mass-flexion", C, "Mass flexion", "From fingers fully open, close the whole hand. Support at the elbow "
             "is allowed, not at the wrist.", [("c-mass-flexion", "", "C", NPF)]),
        task("c-mass-extension", C, "Mass extension", "From a closed hand, open all the fingers.",
             [("c-mass-extension", "", "C", NPF)]),
        task("c-grasp-a", C, "Grasp a: hook", "Fingers bent at the middle and end joints, knuckles straight; hold "
             "against resistance.", [("c-grasp-a", "", "C", HOOK)]),
        task("c-grasp-b", C, "Grasp b: thumb adduction", "Thumb straight, a scrap of paper between the thumb and the "
             "index knuckle; tug it.", [("c-grasp-b", "", "C", tug("paper"))]),
        task("c-grasp-c", C, "Grasp c: pincer", "Pad of the thumb against the pad of the index finger round a pencil; "
             "tug upward.", [("c-grasp-c", "", "C", tug("pencil"))]),
        task("c-grasp-d", C, "Grasp d: cylinder", "Hold a small can, thumb opposed; tug upward.",
             [("c-grasp-d", "", "C", tug("can"))]),
        task("c-grasp-e", C, "Grasp e: spherical", "Hold a tennis ball, fingers spread, thumb opposed; tug away.",
             [("c-grasp-e", "", "C", tug("ball"))]),
        task("d-finger-nose", D, "Finger to nose, 5 times",
             "Eyes closed: index fingertip from the knee to the nose 5 times, as fast as possible, starting and ending "
             "on the knee. Time the other side too.", [
                 ("d-tremor", "Tremor", "D", TREMOR),
                 ("d-dysmetria", "Dysmetria", "D", DYSMETRIA),
                 ("d-time", "Time, compared with the other side", "D", TIME)]),
        task("h-sensation", HJ, "Sensation", "Eyes closed, compared with the other side.", [
            ("h-touch-arm", "Light touch: upper arm, forearm", "H", TOUCH),
            ("h-touch-palm", "Light touch: palm", "H", TOUCH),
            ("h-position-shoulder", "Position sense: shoulder", "H", POSITION),
            ("h-position-elbow", "Position sense: elbow", "H", POSITION),
            ("h-position-wrist", "Position sense: wrist", "H", POSITION),
            ("h-position-thumb", "Position sense: thumb (IP joint)", "H", POSITION)], record=False),
        task("j-motion", HJ, "Passive joint motion", "Compared with the other side.",
             [(f"j-motion-{k}", n, "J motion", MOTION) for k, n in JOINTS], record=False),
        task("j-pain", HJ, "Joint pain during passive motion", "During the passive motion above.",
             [(f"j-pain-{k}", n, "J pain", PAIN) for k, n in JOINTS], record=False),
    ],
    # (name, parts, max). Part A.V counts only when part A.IV scored the full 6.
    "totals": [("A", ["A.I", "A.II", "A.III", "A.IV", "A.V"], 36), ("B", ["B"], 10), ("C", ["C"], 14),
               ("D", ["D"], 6), ("Motor A-D", ["A.I", "A.II", "A.III", "A.IV", "A.V", "B", "C", "D"], 66),
               ("H", ["H"], 12), ("J motion", ["J motion"], 24), ("J pain", ["J pain"], 24)],
    "main_total": "Motor A-D",
}

ARAT_ITEMS = [
    ("grasp-1", "Grasp", "Block, 10 cm cube"), ("grasp-2", "Grasp", "Block, 2.5 cm cube"),
    ("grasp-3", "Grasp", "Block, 5 cm cube"), ("grasp-4", "Grasp", "Block, 7.5 cm cube"),
    ("grasp-5", "Grasp", "Ball, 7.5 cm"), ("grasp-6", "Grasp", "Stone, 10 x 2.5 x 1 cm"),
    ("grip-1", "Grip", "Pour water glass to glass"), ("grip-2", "Grip", "Tube, 2.25 cm"),
    ("grip-3", "Grip", "Tube, 1 x 16 cm"), ("grip-4", "Grip", "Washer over bolt"),
    ("pinch-1", "Pinch", "Ball bearing, ring finger and thumb"), ("pinch-2", "Pinch", "Marble, index finger and thumb"),
    ("pinch-3", "Pinch", "Ball bearing, middle finger and thumb"),
    ("pinch-4", "Pinch", "Ball bearing, index finger and thumb"), ("pinch-5", "Pinch", "Marble, ring finger and thumb"),
    ("pinch-6", "Pinch", "Marble, middle finger and thumb"),
    ("gross-1", "Gross movement", "Hand behind head"), ("gross-2", "Gross movement", "Hand on top of head"),
    ("gross-3", "Gross movement", "Hand to mouth"),
]

ARAT = {
    "key": "arat",
    "name": "ARAT",
    "long_name": "Action Research Arm Test",
    "minutes": "5-15",
    "table": True,
    "max_score": 3,
    "setup": [
        "ARAT kit on the table, with the shelf 37 cm above the table top, all of it in every camera's view.",
        "Participant on a chair without armrests, feet on the floor. Hands start and finish each item palms down "
        "on the table; for gross movement, hands on the lap.",
        "Shortcut rules: a 3 on a subtest's first item scores the whole subtest 3s; a 0 on its second item means "
        "the rest of that subtest are 0. Enter the scores you give.",
    ],
    "tasks": [task(i, s, n, "Hands start palms down on the table." if s != "Gross movement" else "Hands start on the lap.",
                   [(i, "", s, ARAT_SCORES)]) for i, s, n in ARAT_ITEMS],
    "totals": [("Grasp", ["Grasp"], 18), ("Grip", ["Grip"], 12), ("Pinch", ["Pinch"], 18),
               ("Gross movement", ["Gross movement"], 9),
               ("Total", ["Grasp", "Grip", "Pinch", "Gross movement"], 57)],
    "main_total": "Total",
}

PROTOCOLS = {p["key"]: p for p in (FMA_UE, ARAT)}


def get_task(test, task_id):
    for t in PROTOCOLS[test]["tasks"]:
        if t["id"] == task_id:
            return t
    raise KeyError(f"{test} has no task {task_id}")


def items(test):
    """Every scored item of a test: {item_id: (task, item)}."""
    return {it["id"]: (t, it) for t in PROTOCOLS[test]["tasks"] for it in t["items"]}


def valid_score(test, item_id, value):
    t, it = items(test)[item_id]
    return value in [o["value"] for o in it["options"]]


def totals(test, scores):
    """Totals by part for {item_id: score} (each item's score, e.g. its best take).
    Returns [dict(name, score, max, scored, of)]: scored/of = items with a score / items in it."""
    p = PROTOCOLS[test]
    by_part = {}
    for item_id, (t, it) in items(test).items():
        by_part.setdefault(it["part"], []).append(item_id)
    part_score = {part: sum(scores[i] for i in ids if scores.get(i) is not None) for part, ids in by_part.items()}
    if test == "fma-ue" and part_score.get("A.IV", 0) < 6:
        part_score["A.V"] = 0                        # normal reflex activity counts only after a full part IV
    out = []
    for name, parts, mx in p["totals"]:
        ids = [i for part in parts for i in by_part.get(part, [])]
        out.append(dict(name=name, score=sum(part_score.get(part, 0) for part in parts), max=mx,
                        scored=sum(1 for i in ids if scores.get(i) is not None), of=len(ids)))
    return out


def for_page():
    """The tests, their tasks and score choices, in the shape the web page uses."""
    return {k: dict(name=p["name"], long_name=p["long_name"], minutes=p["minutes"], setup=p["setup"],
                    table=p["table"], max_score=p["max_score"], main_total=p["main_total"], tasks=p["tasks"])
            for k, p in PROTOCOLS.items()}
