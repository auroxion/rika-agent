import { memo, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import remarkGfm from 'remark-gfm'
import { Icon } from './Icon'
import { copyText } from '../../lib/clipboard'

function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (typeof node === 'object' && 'props' in node) return textOf((node.props as { children?: ReactNode }).children)
  return ''
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false)
  const element = Array.isArray(children) ? children[0] : children
  const className = (element as { props?: { className?: string } } | undefined)?.props?.className ?? ''
  const language = /language-([\w+-]+)/.exec(className)?.[1] ?? ''
  const raw = textOf(children).replace(/\n$/, '')

  const copy = async () => {
    if (await copyText(raw)) {
      setCopied(true)
      setTimeout(() => setCopied(false), 1600)
    }
  }

  return (
    <figure className="codeblock">
      <figcaption>
        <span className="mono">{language || 'text'}</span>
        <button type="button" className="icon-btn" onClick={copy} aria-label={copied ? 'Copied' : 'Copy code'}>
          <Icon name={copied ? 'check' : 'copy'} size={16} />
        </button>
      </figcaption>
      <pre tabIndex={0}>{children}</pre>
    </figure>
  )
}

const components: Components = {
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  a: ({ href, children }) => {
    const label = textOf(children)
    const isCitation = /^\d{1,2}$/.test(label)
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" className={isCitation ? 'cite' : undefined} aria-label={isCitation ? `Source ${label}` : undefined}>
        {children}
      </a>
    )
  },
  table: ({ children }) => (
    <div className="table-wrap" role="region" aria-label="Table" tabIndex={0}>
      <table>{children}</table>
    </div>
  ),
}

interface Props {
  children: string
  className?: string
}

export const Markdown = memo(function Markdown({ children, className }: Props) {
  return (
    <div className={`prose ${className ?? ''}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[[rehypeHighlight, { detect: false, ignoreMissing: true }]]} components={components}>
        {children}
      </ReactMarkdown>
    </div>
  )
}, (a, b) => a.children === b.children && a.className === b.className)
