// Wrist-angle wedges: the forearm rests flat on the table, the hand lies on the wedge's
// slope, so the wrist sits at a known flexion (slope down) or extension (slope up).
// Check each printed angle with the goniometer; use the measured angle as the reference.
// Print: PLA/PETG, 0.2 mm, 15% infill, lying on the long flat side, no supports.

angles = [15, 30, 45, 60];   // degrees
length = 140;                // mm along the hand
width  = 100;                // mm across the hand
lip    = 3;                  // mm: thickness at the thin end
which  = -1;                 // -1 = all; 0..3 = one wedge

module wedge(a) {
    h = lip + length * tan(a);
    difference() {
        // right-triangle prism: thin edge at x = 0 (wrist end), tall end at x = length
        hull() {
            cube([0.01, width, lip]);
            translate([length - 0.01, 0, 0]) cube([0.01, width, h]);
        }
        // engraved angle on the side face
        translate([length / 2, 0.8, lip / 2 + 1])
            rotate([90, 0, 0])
                linear_extrude(1)
                    text(str(a, " deg"), size = 8, halign = "center");
    }
}

if (which < 0) {
    for (i = [0 : len(angles) - 1]) translate([0, i * (width + 10), 0]) wedge(angles[i]);
} else {
    wedge(angles[which]);
}
