/**
 * The Aira wordmark, drawn as paths rather than set in a font: a wordmark that
 * depends on an installed face is not a wordmark, and this one has to render the
 * same on every machine.
 *
 * Every proportion is measured off the reference artwork, normalised to a 200-unit
 * cap height, because the reference is not one weight: the a's bowl stroke is 57
 * units while the I, R and A stems are 30. That contrast is the design, so it is
 * reproduced rather than averaged away. The a overshoots the cap line by 17.4 and
 * the baseline by 2.7, the way a round letter should, so the viewBox carries that
 * overshoot and the cap height sits inside it.
 *
 * One colour: it takes `currentColor`, so it inverts with the theme instead of
 * needing a second file for dark. Each letter is one path whose counters are
 * subpaths, punched by evenodd, and the R's leg is part of its outline because an
 * overlapping shape would punch a hole where the two meet.
 *
 * The R-to-A gap is the one measurement that is not the reference's: the reference
 * leaves 24.7 units there and he asked for the A hard against the R's leg, so the
 * two shapes now touch at the baseline. That is the floor; any closer and they
 * overlap.
 *
 * The accessible name lives here, because the visible text is gone and this is the
 * only thing naming the app in the sidebar.
 */
export function Wordmark({ className, height = 26 }: { className?: string; height?: number }) {
  return (
    <svg
      className={className}
      viewBox="0 -17.45 519.7 234.90"
      height={height}
      role="img"
      aria-label="Aira"
      focusable="false"
      fill="currentColor"
      fillRule="evenodd"
    >
      <title>Aira</title>
      <path d="M162.22,-4.3 L220.10,-4.3 L220.10,202.65 L110.05,202.65 A110.05,110.05 0 1 1 162.22,-4.3 Z M57.00,92.60 A53.05,53.05 0 1 0 163.10,92.60 A53.05,53.05 0 1 0 57.00,92.60 Z" transform="translate(0.0 0)" />
      <path d="M0,0 H30.20 V200.0 H0 Z" transform="translate(253.0 0)" />
      <path d="M0,200.0 L0,0 H52 C78,0 94.7,24 94.7,62 C94.7,86 92.7,98 80.7,104 L100.9,200.0 L68.5,200.0 L58.0,122.0 L30.2,122.0 L30.2,200.0 Z M30.2,33.0 H54.0 C60.0,33.0 64.0,43.0 64.0,65.0 C64.0,87.0 60.0,97.0 54.0,97.0 H30.2 Z" transform="translate(310.4 0)" />
      <path d="M0,200.0 L33.60,0 H75.20 L108.40,200.0 H77.10 L70.30,155.0 H37.90 L31.00,200.0 Z M54.1,47.5 L43.4,124.0 H65.1 Z" transform="translate(411.3 0)" />
    </svg>
  )
}
