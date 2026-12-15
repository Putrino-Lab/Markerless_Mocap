// Grip-aperture gauges: cylinders of known diameter for checking grip aperture.
// Hold each one between thumb and index fingertips (pads on opposite sides) for 5 s.
// Print: PLA or PETG, 0.2 mm layers, 3 walls, 15% infill, no supports. Measure each
// printed diameter with calipers and use the MEASURED value as the reference.
// Export: OpenSCAD -> set `which` -> F6 (render) -> F7 (export STL). Or print all at once.

diameters = [20, 40, 60, 80, 100];   // mm
height = 100;                        // mm
which = -1;                          // -1 = all side by side; 0..4 = one gauge

module gauge(d) {
    difference() {
        cylinder(d = d, h = height, $fn = 180);
        // engraved label on the top face
        translate([0, 0, height - 0.8])
            linear_extrude(1)
                text(str(d), size = min(d / 3, 12), halign = "center", valign = "center");
    }
}

if (which < 0) {
    for (i = [0 : len(diameters) - 1])
        translate([sum_to(i) + i * 10, 0, 0]) gauge(diameters[i]);
} else {
    gauge(diameters[which]);
}

// x offset of gauge i: sum of the earlier diameters (plus half of this one's)
function sum_to(i) = (i == 0) ? diameters[0] / 2
                   : sum_to(i - 1) + diameters[i - 1] / 2 + diameters[i] / 2;
