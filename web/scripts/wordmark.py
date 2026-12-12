"""Generate the Aira wordmark from the proportions measured off his reference.

The path data in web/src/components/common/Wordmark.tsx is generated from this
file and the component is the source of truth at runtime. To re-derive it, or to
move a number and see what it does, run:

    python3 web/scripts/wordmark.py

It prints the whole <svg>; the four <path d="..."> values and the viewBox are what
go into the component. Changing a constant here and re-measuring the render is how
the mark was corrected to the reference the first time, and it is the only way to
correct it again by measurement rather than by eye.

Every number here is measured from the bitmap he sent, normalised to a 200-unit
cap height. The reference is not one weight: its a has a bowl stroke of 57 units
(0.285 of cap) while the I, R and A stems are 30 units (0.151). That contrast is
the design, so it is reproduced rather than averaged away.

Bitmap measurements used, in units: a is 220 tall and 220 wide with 17.4 above
the cap line and 2.7 below the baseline; its counter is a circle of radius 53
concentric with a bowl of radius 110; its flat top edge sits 4.3 above the cap
line and the slab on its right is 57 wide. I is 30 wide. R is 101 wide with its
bowl reaching 94.7 and its counter from 33 to 97. A is 108.7 wide with a 41.6
flat apex and a triangular counter from 47.5 down to 124. Gaps are 33, 27 and 25.
"""
import math

CAP = 200.0
BASELINE = CAP
# The a rises 17.45 above the cap line and dips 2.7 below the baseline; the box
# takes the larger of the two on both sides so the mark is centred in its box.
OVERSHOOT = 17.45

# Stems of the I, R and A: 0.151 of cap.
STEM = 30.2
# The a's bowl stroke: 0.285 of cap, nearly twice the stems, as in the reference.
BOWL_STROKE = 57.0


def a_glyph():
    """Lowercase a: a heavy round bowl with a flat slab on its right.

    The bowl is a circle of radius 110, so the a overshoots the cap line by 17.4
    and the baseline by 2.7 the way a round letter should. Its counter is a
    circle of radius 53 on the same centre, which makes the bowl stroke 57. The
    slab runs from the counter's right edge to the letter's right edge, and its
    top edge is a straight line 4.3 above the cap line that meets the bowl's arc
    at the notch.
    """
    r = 110.05
    cx = r
    top = -17.45
    bottom = top + 2 * r
    cy = top + r
    counter_r = r - BOWL_STROKE
    slab_left = cx + counter_r
    slab_right = 2 * r
    top_edge = -4.3
    # Where the bowl's arc crosses the top edge: the notch, solved so the arc and
    # the straight edge meet exactly rather than overlapping.
    dy = cy - top_edge
    notch_x = cx + math.sqrt(r * r - dy * dy)
    outer = (
        f"M{notch_x:.2f},{top_edge} "
        f"L{slab_right:.2f},{top_edge} "
        f"L{slab_right:.2f},{bottom:.2f} "
        f"L{cx:.2f},{bottom:.2f} "
        f"A{r:.2f},{r:.2f} 0 1 1 {notch_x:.2f},{top_edge} Z"
    )
    counter = (
        f"M{cx - counter_r:.2f},{cy:.2f} "
        f"A{counter_r:.2f},{counter_r:.2f} 0 1 0 {cx + counter_r:.2f},{cy:.2f} "
        f"A{counter_r:.2f},{counter_r:.2f} 0 1 0 {cx - counter_r:.2f},{cy:.2f} Z"
    )
    return outer + " " + counter, slab_right


def i_glyph():
    return f"M0,0 H{STEM:.2f} V{BASELINE} H0 Z", STEM


def r_glyph():
    """R: stem, bowl and leg as one outline.

    The leg is part of the outer contour rather than a shape laid over the bowl,
    because under evenodd an overlap would punch a hole exactly where the two
    meet. The bowl closes at 122 and the leg leaves it at 104, which is where the
    reference's two edges separate.
    """
    bowl_right = 94.7
    bowl_bottom = 122.0
    leg_outer_foot = 100.9
    leg_inner_foot = 68.5
    leg_inner_branch = 58.0
    counter_left = STEM
    counter_right = 64.0
    counter_top = 33.0
    counter_bottom = 97.0
    outer = (
        f"M0,{BASELINE} L0,0 H52 "
        f"C78,0 {bowl_right},24 {bowl_right},62 "
        f"C{bowl_right},86 {bowl_right - 2},98 {bowl_right - 14},104 "
        f"L{leg_outer_foot},{BASELINE} L{leg_inner_foot},{BASELINE} "
        f"L{leg_inner_branch},{bowl_bottom} L{STEM},{bowl_bottom} L{STEM},{BASELINE} Z"
    )
    counter = (
        f"M{counter_left},{counter_top} H{counter_right - 10} "
        f"C{counter_right - 4},{counter_top} {counter_right},{counter_top + 10} {counter_right},{counter_top + 32} "
        f"C{counter_right},{counter_bottom - 10} {counter_right - 4},{counter_bottom} {counter_right - 10},{counter_bottom} "
        f"H{counter_left} Z"
    )
    return outer + " " + counter, leg_outer_foot


def a_cap_glyph():
    """A: a flat 41.6 apex, legs splayed to 108.7, a triangular counter and a low crossbar."""
    apex_left = 33.6
    apex_width = 41.6
    apex_right = apex_left + apex_width
    foot_right = 108.4
    inner_right_foot = 77.1
    inner_left_foot = 31.0
    crossbar_top = 124.0
    crossbar_bottom = 155.0
    inner_right_at_bar = 70.3
    inner_left_at_bar = 37.9
    outer = (
        f"M0,{BASELINE} L{apex_left:.2f},0 H{apex_right:.2f} L{foot_right:.2f},{BASELINE} "
        f"H{inner_right_foot:.2f} L{inner_right_at_bar:.2f},{crossbar_bottom} "
        f"H{inner_left_at_bar:.2f} L{inner_left_foot:.2f},{BASELINE} Z"
    )
    counter = f"M54.1,47.5 L43.4,{crossbar_top} H65.1 Z"
    return outer + " " + counter, foot_right


def build(ra_gap=0.0):
    glyphs = [a_glyph(), i_glyph(), r_glyph(), a_cap_glyph()]
    # Measured gaps: wider after the a's slab than between the straight stems.
    # The R-to-A gap is his call and not the reference's: the reference measures 24.7
    # here, and he asked for the A hard against the R's leg. 0 is the closest the two
    # shapes get without overlapping ink, so it is also the floor.
    gaps = [32.9, 27.2, ra_gap]
    x = 0.0
    parts = []
    for index, (path, width) in enumerate(glyphs):
        parts.append(f'<path d="{path}" transform="translate({x:.1f} 0)" />')
        x += width
        if index < len(gaps):
            x += gaps[index]
    return x, parts


if __name__ == "__main__":
    import sys
    gap = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0
    width, parts = build(gap)
    body = "\n    ".join(parts)
    # The box carries the a's overshoot, so the cap height sits inside it rather
    # than being clipped by it.
    print(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -{OVERSHOOT:.2f} {width:.1f} {CAP + 2 * OVERSHOOT:.2f}" '
        f'fill="currentColor" fill-rule="evenodd" role="img" aria-label="Aira">\n'
        f'  <title>Aira</title>\n  <g>\n    {body}\n  </g>\n</svg>'
    )
