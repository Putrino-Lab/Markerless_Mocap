// Enclosure for the trigger box: Arduino UNO R4 Minima (or UNO R3), two RJ45 screw-terminal
// breakouts, two 3.5 mm panel jacks (Azure Kinect "Sync in" and EMG trigger), one 5 mm LED.
// MEASURE YOUR BREAKOUT BOARDS and edit the rj45_* values before printing.
// Print: PETG or PLA, 0.2 mm, 20% infill. Base: open side up, no supports. Lid: flat.
// Hardware: 4 x M3x6 screws for the Arduino (into the standoffs), 4 x M3x10 for the lid.

part = "base";          // "base" or "lid"

wall = 2.4; floor_t = 2.4; gap = 3;
uno_w = 68.6; uno_d = 53.4;                       // Arduino UNO footprint
uno_holes = [[13.97, 2.54], [15.24, 50.8], [66.04, 7.62], [66.04, 35.56]];
rj45_w = 32; rj45_d = 30; rj45_h = 22;            // RJ45 breakout board footprint and jack height
inner_w = uno_w + 2 * gap + 2 * (rj45_w + gap);   // Arduino in the middle, a breakout each side
inner_d = max(uno_d, rj45_d) + 2 * gap;
inner_h = 32;
standoff_h = 5;

module shell() {
    difference() {
        cube([inner_w + 2 * wall, inner_d + 2 * wall, inner_h + floor_t]);
        translate([wall, wall, floor_t]) cube([inner_w, inner_d, inner_h + 1]);
        // USB-C on the Arduino's left edge (UNO R4 Minima; enlarge for a UNO R3's USB-B)
        translate([-1, wall + gap + 38 - 6, floor_t + standoff_h]) cube([wall + 2, 12, 8]);
        // RJ45 openings, front wall, one per breakout
        for (x = [wall + gap, wall + inner_w - gap - rj45_w])
            translate([x + rj45_w / 2 - 8, -1, floor_t + standoff_h]) cube([16, wall + 2, 14]);
        // two 3.5 mm jacks (6.2 mm holes) and a 5 mm LED on the back wall
        for (x = [inner_w / 2 - 15, inner_w / 2 + 15])
            translate([x + wall, inner_d + wall - 1, floor_t + 18]) rotate([-90, 0, 0]) cylinder(d = 6.2, h = wall + 2, $fn = 40);
        translate([inner_w / 2 + wall, inner_d + wall - 1, floor_t + 26]) rotate([-90, 0, 0]) cylinder(d = 5.2, h = wall + 2, $fn = 40);
    }
    // Arduino standoffs (M3, self-tapping into 2.6 mm holes)
    ux = wall + gap + rj45_w + gap; uy = wall + gap;
    for (h = uno_holes)
        translate([ux + h[0], uy + h[1], floor_t])
            difference() { cylinder(d = 6, h = standoff_h, $fn = 30); cylinder(d = 2.6, h = standoff_h + 1, $fn = 20); }
    // breakout standoffs: four posts at the board corners (2.6 mm holes); adjust to your board
    for (x = [wall + gap, wall + inner_w - gap - rj45_w])
        for (dx = [3, rj45_w - 3], dy = [3, rj45_d - 3])
            translate([x + dx, wall + gap + dy, floor_t])
                difference() { cylinder(d = 6, h = standoff_h, $fn = 30); cylinder(d = 2.6, h = standoff_h + 1, $fn = 20); }
    // lid screw posts in the corners
    for (x = [wall + 3, wall + inner_w - 3], y = [wall + 3, wall + inner_d - 3])
        translate([x, y, floor_t])
            difference() { cylinder(d = 6, h = inner_h, $fn = 30); cylinder(d = 2.6, h = inner_h + 1, $fn = 20); }
}

module lid() {
    difference() {
        cube([inner_w + 2 * wall, inner_d + 2 * wall, 2.4]);
        for (x = [wall + 3, wall + inner_w - 3], y = [wall + 3, wall + inner_d - 3])
            translate([x, y, -1]) cylinder(d = 3.4, h = 5, $fn = 20);
        translate([wall + 6, wall + 6, 1.6]) linear_extrude(1) text("ARC sync", size = 7);
    }
}

if (part == "base") shell(); else lid();
