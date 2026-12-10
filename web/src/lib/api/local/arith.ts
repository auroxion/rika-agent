/**
 * Small recursive-descent evaluator for + - * / % ^ and parentheses.
 * Used instead of eval so tool input can never run arbitrary code.
 */
export function evaluateArithmetic(source: string): number {
  const text = source.replace(/\s+/g, '')
  if (!text || !/^[-+*/%^().\d]+$/.test(text)) throw new Error('Expression contains unsupported characters')
  let pos = 0

  const peek = () => text[pos]
  const take = () => text[pos++]

  function number(): number {
    const start = pos
    while (pos < text.length && /[\d.]/.test(text[pos] as string)) pos++
    const raw = text.slice(start, pos)
    const value = Number(raw)
    if (!raw || Number.isNaN(value)) throw new Error(`Unexpected token at position ${start + 1}`)
    return value
  }

  function primary(): number {
    if (peek() === '(') {
      take()
      const value = sum()
      if (take() !== ')') throw new Error('Missing closing parenthesis')
      return value
    }
    if (peek() === '-') {
      take()
      return -power()
    }
    if (peek() === '+') {
      take()
      return power()
    }
    return number()
  }

  function power(): number {
    const base = primary()
    if (peek() === '^') {
      take()
      return Math.pow(base, power())
    }
    return base
  }

  function product(): number {
    let value = power()
    while (peek() === '*' || peek() === '/' || peek() === '%') {
      const op = take()
      const rhs = power()
      if (op === '*') value *= rhs
      else if (rhs === 0) throw new Error('Division by zero')
      else value = op === '/' ? value / rhs : value % rhs
    }
    return value
  }

  function sum(): number {
    let value = product()
    while (peek() === '+' || peek() === '-') {
      const op = take()
      const rhs = product()
      value = op === '+' ? value + rhs : value - rhs
    }
    return value
  }

  const result = sum()
  if (pos !== text.length) throw new Error(`Unexpected token at position ${pos + 1}`)
  if (!Number.isFinite(result)) throw new Error('Result is not finite')
  return result
}
