import type { Attachment } from '../types'

type Severity = 'high' | 'medium' | 'low'

interface Rule {
  id: string
  severity: Severity
  title: string
  test: (line: string) => boolean
  /** Rules that would echo a credential must not print the line. */
  redact?: boolean
}

const RULES: Rule[] = [
  {
    id: 'secret',
    severity: 'high',
    title: 'Possible hardcoded credential',
    redact: true,
    test: (l) => /(api[_-]?key|secret|token|passwd|password)\s*[:=]\s*['"][^'"\s]{8,}['"]/i.test(l) || /AKIA[0-9A-Z]{16}/.test(l),
  },
  {
    id: 'dynamic-eval',
    severity: 'high',
    title: 'Dynamic code execution',
    test: (l) => /\beval\s*\(|new\s+Function\s*\(/.test(l),
  },
  {
    id: 'shell-exec',
    severity: 'high',
    title: 'Shell command built from a string',
    test: (l) => /shell\s*=\s*True|os\.system\s*\(|child_process\.exec\s*\(/.test(l),
  },
  {
    id: 'sql-concat',
    severity: 'high',
    title: 'SQL assembled with string concatenation or interpolation',
    test: (l) =>
      /(SELECT|INSERT|UPDATE|DELETE)\b[^;\n]*['"`]\s*\+/i.test(l) ||
      /f["'](SELECT|INSERT|UPDATE|DELETE)\b[^"']*\{/i.test(l) ||
      /`(SELECT|INSERT|UPDATE|DELETE)\b[^`]*\$\{/i.test(l),
  },
  {
    id: 'html-sink',
    severity: 'medium',
    title: 'Raw HTML sink',
    test: (l) => /\.innerHTML\s*=|dangerouslySetInnerHTML|document\.write\s*\(/.test(l),
  },
  {
    id: 'empty-catch',
    severity: 'medium',
    title: 'Error swallowed by an empty catch block',
    test: (l) => /catch\s*(\([^)]*\))?\s*\{\s*\}/.test(l) || /except[^:\n]*:\s*pass\b/.test(l),
  },
  {
    id: 'plain-http',
    severity: 'low',
    title: 'Plain http:// URL',
    test: (l) => /http:\/\/(?!localhost|127\.0\.0\.1|\[::1\])/.test(l),
  },
  {
    id: 'any-type',
    severity: 'low',
    title: 'Explicit any type',
    test: (l) => /:\s*any\b|as\s+any\b/.test(l),
  },
  {
    id: 'debug-log',
    severity: 'low',
    title: 'Leftover debug logging',
    test: (l) => /console\.log\s*\(/.test(l),
  },
  {
    id: 'todo',
    severity: 'low',
    title: 'Unfinished marker',
    test: (l) => /\b(TODO|FIXME|XXX)\b/.test(l),
  },
]

const LONG_LINE = 120
const RANK: Record<Severity, number> = { high: 0, medium: 1, low: 2 }

interface Finding {
  file: string
  line: number
  severity: Severity
  title: string
  excerpt: string | null
}

export function reviewAttachments(attachments: Attachment[]): { markdown: string; findings: number; lines: number } {
  const findings: Finding[] = []
  let scanned = 0
  const longLines = new Map<string, number>()

  for (const file of attachments) {
    const lines = file.text.split('\n')
    scanned += lines.length
    lines.forEach((text, index) => {
      for (const rule of RULES) {
        if (rule.test(text)) {
          findings.push({
            file: file.name,
            line: index + 1,
            severity: rule.severity,
            title: rule.title,
            excerpt: rule.redact ? null : text.trim().slice(0, 100),
          })
        }
      }
      if (text.length > LONG_LINE) longLines.set(file.name, (longLines.get(file.name) ?? 0) + 1)
    })
  }

  findings.sort((a, b) => RANK[a.severity] - RANK[b.severity] || a.file.localeCompare(b.file) || a.line - b.line)

  const out: string[] = []
  const names = attachments.map((a) => `\`${a.name}\``).join(', ')
  out.push(`Scanned ${scanned.toLocaleString('en-US')} lines in ${names} with ${RULES.length + 1} static checks.`)

  if (findings.length === 0 && longLines.size === 0) {
    out.push('No findings. Static checks catch patterns, not design problems, so a manual read is still worth doing.')
    return { markdown: out.join('\n\n'), findings: 0, lines: scanned }
  }

  out.push('## Findings')
  const shown = findings.slice(0, 25)
  out.push(
    shown
      .map((f, i) => {
        const where = `\`${f.file}:${f.line}\``
        const quote = f.excerpt ? `\n   \`${f.excerpt.replace(/`/g, "'")}\`` : '\n   Value hidden from this report.'
        return `${i + 1}. **${f.severity}**: ${f.title} at ${where}.${quote}`
      })
      .join('\n'),
  )
  if (findings.length > shown.length) out.push(`${findings.length - shown.length} more findings were omitted.`)
  if (longLines.size > 0) {
    const rows = [...longLines.entries()].map(([name, n]) => `| \`${name}\` | ${n} |`).join('\n')
    out.push(`## Long lines\n\nLines over ${LONG_LINE} characters:\n\n| File | Lines |\n| --- | ---: |\n${rows}`)
  }
  return { markdown: out.join('\n\n'), findings: findings.length, lines: scanned }
}
