"""The two clinical tests the app records, ARAT and FMA-UE, and the items in each.

During a recording the app lists these items and saves the time each one starts
(item_marks.csv in the recording folder), so each test can later be cut into its items.
The item lists follow the standard forms:

ARAT: Lyle 1981; standardized by Yozbatiran, Der-Yeghiaian and Cramer, Neurorehabil
Neural Repair 2008. 19 items in four subtests. Items can be skipped by the scoring
rules (a top score on the first item, or a zero on the second, settles the subtest).

FMA-UE: Fugl-Meyer et al. 1975; the University of Gothenburg protocol and manual. The
motor part (A-D) is listed item by item; sensation, passive motion and joint pain
(H-J) are listed as one item each so that time can be left out of the movement data.
"""

ARAT = {
    "key": "arat",
    "name": "ARAT",
    "long_name": "Action Research Arm Test",
    "minutes": "5-15",
    "table": True,
    "start_pose": "both hands resting palms down on the table",
    "setup": [
        "ARAT kit on the table, with the shelf 37 cm above the table top, all of it in every camera's view.",
        "Participant on a chair without armrests, feet on the floor.",
        "Hands start and finish each item palms down on the table; for gross movement, hands on the lap.",
        "Test one arm at a time: set the arm below before starting, and switch it when the other arm begins.",
    ],
    "items": [
        ("grasp-1", "Grasp", "Block, 10 cm cube"),
        ("grasp-2", "Grasp", "Block, 2.5 cm cube"),
        ("grasp-3", "Grasp", "Block, 5 cm cube"),
        ("grasp-4", "Grasp", "Block, 7.5 cm cube"),
        ("grasp-5", "Grasp", "Ball, 7.5 cm"),
        ("grasp-6", "Grasp", "Stone, 10 x 2.5 x 1 cm"),
        ("grip-1", "Grip", "Pour water glass to glass"),
        ("grip-2", "Grip", "Tube, 2.25 cm"),
        ("grip-3", "Grip", "Tube, 1 x 16 cm"),
        ("grip-4", "Grip", "Washer over bolt"),
        ("pinch-1", "Pinch", "Ball bearing, ring finger and thumb"),
        ("pinch-2", "Pinch", "Marble, index finger and thumb"),
        ("pinch-3", "Pinch", "Ball bearing, middle finger and thumb"),
        ("pinch-4", "Pinch", "Ball bearing, index finger and thumb"),
        ("pinch-5", "Pinch", "Marble, ring finger and thumb"),
        ("pinch-6", "Pinch", "Marble, middle finger and thumb"),
        ("gross-1", "Gross movement", "Hand behind head"),
        ("gross-2", "Gross movement", "Hand on top of head"),
        ("gross-3", "Gross movement", "Hand to mouth"),
    ],
}

FMA_UE = {
    "key": "fma-ue",
    "name": "FMA-UE",
    "long_name": "Fugl-Meyer Assessment, upper extremity",
    "minutes": "20-30",
    "table": False,
    "start_pose": "both hands resting on the thighs",
    "setup": [
        "No table. Participant on a chair without armrests, feet on the floor, in the middle of every camera's view.",
        "Keep the space in front of and beside the participant clear: the arm reaches forward, out to the side and overhead.",
        "The examiner sits or stands to the side so they don't block any camera, especially during the hand items.",
        "Set the arm being tested below.",
    ],
    "items": [
        ("a1-flexors", "A. Upper extremity", "Reflexes: flexors (biceps, finger flexors)"),
        ("a1-extensors", "A. Upper extremity", "Reflexes: extensors (triceps)"),
        ("a2-flexor-synergy", "A. Upper extremity", "Flexor synergy: hand from knee to ear"),
        ("a2-extensor-synergy", "A. Upper extremity", "Extensor synergy: hand from ear to opposite knee"),
        ("a3-lumbar", "A. Upper extremity", "Hand to lumbar spine"),
        ("a3-flexion-90", "A. Upper extremity", "Shoulder flexion 0-90°, elbow 0°"),
        ("a3-pronsup-90", "A. Upper extremity", "Pronation-supination, elbow 90°"),
        ("a4-abduction-90", "A. Upper extremity", "Shoulder abduction 0-90°, elbow 0°"),
        ("a4-flexion-180", "A. Upper extremity", "Shoulder flexion 90-180°, elbow 0°"),
        ("a4-pronsup-0", "A. Upper extremity", "Pronation-supination, elbow 0°"),
        ("a5-reflexes", "A. Upper extremity", "Normal reflex activity"),
        ("b-stability-90", "B. Wrist", "Stability at 15° extension, elbow 90°"),
        ("b-repeated-90", "B. Wrist", "Repeated flexion/extension, elbow 90°"),
        ("b-stability-0", "B. Wrist", "Stability at 15° extension, elbow 0°"),
        ("b-repeated-0", "B. Wrist", "Repeated flexion/extension, elbow 0°"),
        ("b-circumduction", "B. Wrist", "Circumduction"),
        ("c-mass-flexion", "C. Hand", "Mass flexion"),
        ("c-mass-extension", "C. Hand", "Mass extension"),
        ("c-grasp-a", "C. Hand", "Grasp a: hook grasp"),
        ("c-grasp-b", "C. Hand", "Grasp b: thumb adduction (paper)"),
        ("c-grasp-c", "C. Hand", "Grasp c: pincer (pencil)"),
        ("c-grasp-d", "C. Hand", "Grasp d: cylinder (can)"),
        ("c-grasp-e", "C. Hand", "Grasp e: spherical (ball)"),
        ("d-finger-nose", "D. Coordination/speed", "Finger to nose, 5 times"),
        ("h-sensation", "H-J. Not movement", "Sensation"),
        ("i-passive", "H-J. Not movement", "Passive joint motion"),
        ("j-pain", "H-J. Not movement", "Joint pain"),
    ],
}

PROTOCOLS = {p["key"]: p for p in (ARAT, FMA_UE)}

# Marks that aren't test items: a pause, setting up, instructions
BREAK = ("break", "Other", "Break (not testing)")


def item(test, item_id):
    """(item_id, section, name) for an item of a test, or the break mark."""
    if item_id == BREAK[0]:
        return BREAK
    for it in PROTOCOLS[test]["items"]:
        if it[0] == item_id:
            return it
    raise KeyError(f"{test} has no item {item_id}")


def for_page():
    """The tests and their items in the shape the web page uses."""
    return {k: dict(name=p["name"], long_name=p["long_name"], minutes=p["minutes"], setup=p["setup"],
                    table=p["table"], start_pose=p["start_pose"],
                    items=[dict(id=i, section=s, name=n) for i, s, n in p["items"]])
            for k, p in PROTOCOLS.items()}
