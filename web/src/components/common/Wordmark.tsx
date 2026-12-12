/**
 * The Aira wordmark: a geometric lowercase a with one flat vertical edge, then IRA
 * in a heavy condensed grotesque, so the whole thing reads AIRA.
 *
 * Drawn as paths rather than set in a font, because the font this was drawn from
 * is not on every machine and a wordmark that reflows is not a wordmark. One
 * colour: it takes `currentColor`, so it inverts with the theme instead of needing
 * a second file for dark, and the counter of the a is punched with evenodd rather
 * than being a second shape that has to line up.
 *
 * The accessible name lives here, because the visible text is gone and this is the
 * only thing naming the app in the sidebar.
 */
export function Wordmark({ className, height = 22 }: { className?: string; height?: number }) {
  return (
    <svg
      className={className}
      viewBox="0 0 606 200"
      height={height}
      role="img"
      aria-label="Aira"
      focusable="false"
      fill="currentColor"
      fillRule="evenodd"
    >
      <title>Aira</title>
      <path d="M100.0,0.0 A100.0,100.0 0 0 0 100.0,200.0 L178.0,200.0 A18.0,18.0 0 0 0 196.0,182.0 L196.0,30.0 A18.0,18.0 0 0 0 178.0,12.0 L147.50,12.0 A100.0,100.0 0 0 1 100.0,0.0 Z M52.0,98.0 A46.0,46.0 0 1 0 144.0,98.0 A46.0,46.0 0 1 0 52.0,98.0 Z" transform="translate(0 0)" />
      <path d="M0,0 H54.0 V200.0 H0 Z" transform="translate(228 0)" />
      <path d="M0,0 H82.0 C106.0,0 118.0,20 118.0,56 C118.0,92 106.0,112.0 82.0,112.0 H54.0 V200.0 H0 Z M54.0,24 H74.0 C84.0,24 92.0,34 92.0,56 C92.0,78 84.0,88 74.0,88 H54.0 Z M54.0,112.0 L94.0,112.0 L148.0,200.0 L106.0,200.0 Z" transform="translate(306 0)" />
      <path d="M0,200.0 L40.0,0 H94.0 L132.0,200.0 H86.0 L86.0,170 H48.0 L36.0,200.0 Z M50.0,150 L72.0,56 L90.0,150 Z" transform="translate(474 0)" />
    </svg>
  )
}
