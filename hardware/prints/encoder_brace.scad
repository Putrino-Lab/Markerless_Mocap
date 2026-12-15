// Encoder brace: a hinge worn on the outside of the elbow (or wrist) with a magnetic angle
// sensor on its axis, so every video frame gets a measured joint angle (see the build guide).
//
//   forearm part: plate + knuckle + shaft; a 6 x 2.5 mm DIAMETRIC magnet glued into the shaft end
//   upper part:   plate + knuckle with a bore the shaft turns in
//   cap:          screws onto the upper knuckle and holds the Adafruit AS5600 board, chip facing
//                 the magnet about 1.5 mm away (the sensor reads up to 3 mm)
//
// Print each part flat (set `part`), PETG preferred, 0.2 mm, 4 walls, 30% infill, no supports.
// Measure your AS5600 board with calipers and set board_w / board_l / chip_off first.
// Hardware: 2 x M3x12 screws (cap to knuckle), 2 x 25 mm hook-and-loop straps per plate,
// thin foam under the plates, a drop of superglue for the magnet. Grease the shaft lightly.
// For the wrist: plate_upper = 90 (forearm side), plate_lower = 70 (back of the hand).

part = "forearm";           // "forearm", "upper", "cap" or "all" (preview only)
plate_upper = 120;          // mm, along the upper arm
plate_lower = 120;          // mm, along the forearm
plate_w = 34;               // mm
plate_t = 4;                // mm
knuckle_d = 32; knuckle_t = 6;
shaft_d = 10; clearance = 0.35;
magnet_d = 6.2; magnet_t = 2.6;        // pocket for a 6 x 2.5 mm magnet
board_w = 25.6; board_l = 18.0; board_t = 1.7;   // Adafruit STEMMA QT board (measure yours)
chip_off = [0, 0];          // chip centre relative to board centre, mm (measure yours)
air_gap = 1.5;              // magnet face to chip face
strap_w = 27; strap_slot = 4;

module strap_slots(len) {
    for (x = [len * 0.35, len * 0.8])
        translate([x - strap_slot / 2, -1, -1]) cube([strap_slot, strap_w > plate_w ? plate_w + 2 : strap_w, plate_t + 2]);
}

module plate(len) {
    difference() {
        hull() {
            cylinder(d = plate_w, h = plate_t, $fn = 60);
            translate([len, 0, 0]) cylinder(d = plate_w, h = plate_t, $fn = 60);
        }
        translate([0, -strap_w / 2, 0]) strap_slots(len);
    }
}

module forearm_part() {
    difference() {
        union() {
            rotate([0, 0, 180]) plate(plate_lower);
            cylinder(d = knuckle_d, h = knuckle_t, $fn = 90);
            cylinder(d = shaft_d, h = 2 * knuckle_t + 0.4, $fn = 60);          // through the upper knuckle
        }
        translate([0, 0, 2 * knuckle_t + 0.4 - magnet_t]) cylinder(d = magnet_d, h = magnet_t + 1, $fn = 40);
    }
}

module upper_part() {
    z0 = knuckle_t + 0.2;                    // sits on the forearm knuckle with a 0.2 mm gap
    translate([0, 0, z0]) difference() {
        union() {
            plate(plate_upper);
            cylinder(d = knuckle_d, h = knuckle_t, $fn = 90);
        }
        translate([0, 0, -1]) cylinder(d = shaft_d + 2 * clearance, h = knuckle_t + 2, $fn = 60);
        for (a = [90, 270]) rotate([0, 0, a]) translate([knuckle_d / 2 - 4, 0, -1]) cylinder(d = 2.6, h = knuckle_t + 2, $fn = 20);
    }
}

module cap() {
    h = air_gap + board_t + 2;
    z0 = 2 * knuckle_t + 0.4;                // magnet face level
    translate([0, 0, z0]) difference() {
        cylinder(d = knuckle_d, h = h, $fn = 90);
        // board pocket from below: chip down, centred on the axis
        translate([-board_w / 2 - chip_off[0], -board_l / 2 - chip_off[1], air_gap]) cube([board_w + 0.4, board_l + 0.4, board_t + 0.2]);
        // clearance above the magnet and for the shaft end
        translate([0, 0, -1]) cylinder(d = shaft_d + 2, h = air_gap + 1, $fn = 60);
        // cable exit for the STEMMA QT lead
        translate([board_w / 2 - 2, -4, air_gap]) cube([knuckle_d, 8, board_t + 1]);
        for (a = [90, 270]) rotate([0, 0, a]) translate([knuckle_d / 2 - 4, 0, -1]) cylinder(d = 3.4, h = h + 2, $fn = 20);
    }
}

if (part == "forearm") forearm_part();
else if (part == "upper") translate([0, 0, -(knuckle_t + 0.2)]) upper_part();
else if (part == "cap") rotate([180, 0, 0]) translate([0, 0, -(2 * knuckle_t + 0.4) - (air_gap + board_t + 2)]) cap();
else { forearm_part(); upper_part(); cap(); }
