import type { SVGProps } from 'react'

const PATHS = {
  plus: <path d="M12 5v14M5 12h14" />,
  search: (<><circle cx="11" cy="11" r="6" /><path d="m20 20-4.2-4.2" /></>),
  close: <path d="m6 6 12 12M18 6 6 18" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  send: <path d="M12 19V5m-7 7 7-7 7 7" />,
  stop: <rect x="7" y="7" width="10" height="10" rx="2" />,
  clip: <path d="m20 11.5-8 8a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7L9.7 17.2a1.7 1.7 0 0 1-2.4-2.4L15 7" />,
  copy: (<><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M5 15V6a2 2 0 0 1 2-2h9" /></>),
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  edit: <path d="m4 20 1-4L16.5 4.5a2 2 0 0 1 3 3L8 19l-4 1z" />,
  fork: (<><circle cx="7" cy="6" r="2" /><circle cx="7" cy="18" r="2" /><circle cx="17" cy="9" r="2" /><path d="M7 8v8M17 11c0 3-2 5-6 5H7" /></>),
  refresh: <path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" />,
  trash: <path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12M10 11v5M14 11v5" />,
  sliders: (<><path d="M4 8h9M17 8h3M4 16h3M11 16h9" /><circle cx="15" cy="8" r="2" /><circle cx="9" cy="16" r="2" /></>),
  chevronRight: <path d="m9 6 6 6-6 6" />,
  chevronDown: <path d="m6 9 6 6 6-6" />,
  panel: (<><rect x="4" y="5" width="16" height="14" rx="2" /><path d="M15 5v14" /></>),
  folder: <path d="M4 7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7z" />,
  chat: <path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-8l-4 3.5V16H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z" />,
  bolt: <path d="M13 3 5 13h6l-1 8 8-10h-6z" />,
  bot: (<><rect x="5" y="8" width="14" height="10" rx="3" /><path d="M12 8V5" /><circle cx="12" cy="4" r="1" /><path d="M9.5 13v1M14.5 13v1" /></>),
  terminal: <path d="m5 7 5 5-5 5M12 17h7" />,
  globe: (<><circle cx="12" cy="12" r="8" /><path d="M4 12h16M12 4c2.5 2.5 2.5 13.5 0 16M12 4c-2.5 2.5-2.5 13.5 0 16" /></>),
  file: <path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM14 3v5h5" />,
  code: <path d="m9 8-4 4 4 4M15 8l4 4-4 4" />,
  external: <path d="M14 5h5v5M19 5l-8 8M17 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h4" />,
  layers: <path d="m12 4 8 4-8 4-8-4 8-4zM4 12l8 4 8-4M4 16l8 4 8-4" />,
  alert: (<><circle cx="12" cy="12" r="8" /><path d="M12 8v5M12 16h.01" /></>),
  download: <path d="M12 4v11m-5-4 5 5 5-5M5 20h14" />,
  clock: (<><circle cx="12" cy="12" r="8" /><path d="M12 8v4l3 2" /></>),
  lock: (<><rect x="6" y="11" width="12" height="9" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></>),
  dots: (<><circle cx="6" cy="12" r="1.2" fill="currentColor" /><circle cx="12" cy="12" r="1.2" fill="currentColor" /><circle cx="18" cy="12" r="1.2" fill="currentColor" /></>),
  memory: (<><rect x="5" y="6" width="14" height="12" rx="2" /><path d="M9 6V4M15 6V4M9 20v-2M15 20v-2M9 10h6M9 14h4" /></>),
  down: <path d="M12 5v14m-6-6 6 6 6-6" />,
  ghost: (<><path d="M6 20V11a6 6 0 0 1 12 0v9l-2.25-1.8L13.5 20 12 18.8 10.5 20 8.25 18.2 6 20z" /><path d="M9.5 11h.01M14.5 11h.01" /></>),
  chevronLeft: <path d="m15 6-6 6 6 6" />,
  key: (<><circle cx="8" cy="15" r="3.5" /><path d="m10.5 12.5 8-8M15 7l2.5 2.5M17.5 4.5 20 7" /></>),
  image: (<><rect x="4" y="5" width="16" height="14" rx="2" /><circle cx="9" cy="10" r="1.5" /><path d="m5 17 5-4.5 3 2.5 3-3 3 3" /></>),
  upload: <path d="M12 16V5m-5 4 5-5 5 5M5 20h14" />,
  server: (<><rect x="4" y="5" width="16" height="6" rx="2" /><rect x="4" y="13" width="16" height="6" rx="2" /><path d="M8 8h.01M8 16h.01" /></>),
  monitor: (<><rect x="3" y="4" width="18" height="13" rx="2" /><path d="M8 21h8M12 17v4" /></>),
  palette: (<><path d="M12 4a8 8 0 1 0 0 16c1.2 0 1.8-.8 1.5-1.8-.4-1.2.3-2.2 1.5-2.2H17a3 3 0 0 0 3-3c0-4-3.6-7-8-7z" /><path d="M8 11h.01M11 8h.01M15 9h.01" /></>),
  flask: <path d="M10 4h4M11 4v5l-5 9a1.5 1.5 0 0 0 1.3 2.2h9.4A1.5 1.5 0 0 0 18 18l-5-9V4M8.5 15h7" />,
  home: <path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4v-5H9v5H5a1 1 0 0 1-1-1v-7.5z" />,
} as const

export type IconName = keyof typeof PATHS

interface IconProps extends Omit<SVGProps<SVGSVGElement>, 'name'> {
  name: IconName
  size?: number
}

/** Line icons drawn on a 24px grid at 1.5 stroke to match the UI typeface. */
export function Icon({ name, size = 18, ...rest }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {PATHS[name]}
    </svg>
  )
}
