export interface Doc {
  id: string
  title: string
  url: string
  tags: string[]
  content: string
  points: string[]
  snippet?: { lang: string; caption: string; code: string }
}

/**
 * Reference notes the local backend answers from. Every entry points at the
 * public page it summarises, so citations resolve to real documentation.
 */
export const CORPUS: Doc[] = [
  {
    id: 'mdn-text-wrap',
    title: 'CSS text-wrap',
    url: 'https://developer.mozilla.org/en-US/docs/Web/CSS/text-wrap',
    tags: ['css', 'typography', 'text wrapping', 'balance', 'pretty', 'headings', 'orphans'],
    content:
      'The text-wrap property controls how text inside a block is broken across lines. The balance value spreads lines evenly, which suits headings, and pretty favours a better layout over speed, which avoids a lone word on the last line of a paragraph.',
    points: [
      'balance is limited to short blocks: Chromium applies it up to 6 lines and Firefox up to 10.',
      'pretty targets body copy and mainly prevents orphans on the final line.',
      'Both values are hints, so unsupported browsers fall back to normal wrapping with no layout break.',
    ],
    snippet: {
      lang: 'css',
      caption: 'Balanced headings, tidy paragraphs',
      code: 'h1, h2, h3, h4 { text-wrap: balance; }\np, li { text-wrap: pretty; }',
    },
  },
  {
    id: 'mdn-readablestream',
    title: 'ReadableStream',
    url: 'https://developer.mozilla.org/en-US/docs/Web/API/ReadableStream',
    tags: ['streams', 'streaming', 'readablestream', 'backpressure', 'fetch', 'tokens', 'javascript'],
    content:
      'A ReadableStream represents a source of data that can be consumed chunk by chunk. An underlying source supplies chunks through start, pull and cancel callbacks, and a reader pulls them with read(), which gives the consumer natural backpressure.',
    points: [
      'pull() is only called when the internal queue has room, so a slow consumer slows the producer.',
      'getReader() locks the stream; tee() splits it into two branches that can be read independently.',
      'Calling reader.cancel() runs the source cancel() callback, which is the place to abort upstream work.',
    ],
    snippet: {
      lang: 'ts',
      caption: 'Wrap an async generator in a stream',
      code:
        'function toStream<T>(gen: AsyncGenerator<T>): ReadableStream<T> {\n  return new ReadableStream<T>({\n    async pull(controller) {\n      const { value, done } = await gen.next()\n      if (done) controller.close()\n      else controller.enqueue(value)\n    },\n    async cancel() {\n      await gen.return(undefined)\n    },\n  })\n}',
    },
  },
  {
    id: 'mdn-workers',
    title: 'Web Workers API',
    url: 'https://developer.mozilla.org/en-US/docs/Web/API/Web_Workers_API',
    tags: ['workers', 'web workers', 'threads', 'parallel', 'background', 'postmessage', 'javascript', 'concurrency'],
    content:
      'Web Workers run a script on a background thread so heavy work does not block the page. The page and the worker talk through postMessage and cannot share the DOM, and module workers are created with the type: "module" option.',
    points: [
      'Messages are copied with the structured clone algorithm unless the value is transferable.',
      'worker.terminate() stops a worker immediately, which makes cancellation cheap.',
      'Workers have no DOM access, but they can use fetch, IndexedDB and timers.',
    ],
    snippet: {
      lang: 'ts',
      caption: 'Start a module worker with Vite',
      code:
        "const worker = new Worker(new URL('./job.worker.ts', import.meta.url), { type: 'module' })\nworker.postMessage({ task: 'index', payload })\nworker.onmessage = (event) => console.log(event.data)",
    },
  },
  {
    id: 'mdn-abort',
    title: 'AbortController',
    url: 'https://developer.mozilla.org/en-US/docs/Web/API/AbortController',
    tags: ['abort', 'cancel', 'cancellation', 'fetch', 'signal', 'timeout', 'javascript'],
    content:
      'An AbortController creates a signal that can cancel one or more asynchronous operations such as fetch requests. Calling abort() flips signal.aborted and fires an abort event, and AbortSignal.timeout(ms) gives a signal that aborts on its own.',
    points: [
      'fetch rejects with an AbortError when its signal aborts, so callers should treat that as a normal outcome.',
      'AbortSignal.any() combines several signals into one.',
      'A signal is single-use: once aborted, create a new controller for the next request.',
    ],
  },
  {
    id: 'mdn-container-queries',
    title: 'CSS container queries',
    url: 'https://developer.mozilla.org/en-US/docs/Web/CSS/CSS_containment/Container_queries',
    tags: ['css', 'responsive', 'container queries', 'layout', 'mobile', 'grid', 'breakpoints'],
    content:
      'Container queries apply styles based on the size of a parent container rather than the viewport. You mark the parent with container-type: inline-size and then write @container rules, so a component adapts to the space it is given wherever it is placed.',
    points: [
      'Components stay reusable because they respond to their own slot, not the window width.',
      'container-type: inline-size only tracks width, which keeps layout cost low.',
      'Combine with clamp() for type and spacing so the design is fluid between breakpoints.',
    ],
    snippet: {
      lang: 'css',
      caption: 'A panel that goes two-column when it has room',
      code:
        '.panel { container-type: inline-size; }\n@container (min-width: 640px) {\n  .panel-body { display: grid; grid-template-columns: 1.5fr 1fr; gap: 24px; }\n}',
    },
  },
  {
    id: 'mdn-indexeddb',
    title: 'IndexedDB API',
    url: 'https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API',
    tags: ['indexeddb', 'storage', 'offline', 'database', 'browser', 'dexie', 'local'],
    content:
      'IndexedDB is a transactional, asynchronous database built into the browser for structured data, including files and blobs. It is scoped to an origin, supports indexes for fast lookups, and its low-level API is verbose enough that most projects use a wrapper.',
    points: [
      'Storage is per origin and can be evicted under pressure unless persistence is requested with navigator.storage.persist().',
      'Schema changes happen in versioned upgrade transactions.',
      'Unlike localStorage it does not block the main thread and holds far more than the usual 5 MB.',
    ],
  },
  {
    id: 'react-useeffect',
    title: 'React useEffect',
    url: 'https://react.dev/reference/react/useEffect',
    tags: ['react', 'useeffect', 'debounce', 'hooks', 'cleanup', 'search', 'input', 'timers'],
    content:
      'useEffect synchronizes a component with an external system. The function you return is the cleanup, and React runs it before the effect re-runs and when the component unmounts, which is exactly what a debounce timer needs.',
    points: [
      'In development Strict Mode runs effects twice to expose missing cleanup.',
      'List every reactive value the effect reads in its dependency array.',
      'Clearing the timeout in cleanup means only the last keystroke in a burst fires the request.',
    ],
    snippet: {
      lang: 'ts',
      caption: 'useDebounce with cleanup',
      code:
        "import { useEffect, useState } from 'react'\n\nexport function useDebounce<T>(value: T, delay: number): T {\n  const [debounced, setDebounced] = useState(value)\n  useEffect(() => {\n    const timer = setTimeout(() => setDebounced(value), delay)\n    return () => clearTimeout(timer)\n  }, [value, delay])\n  return debounced\n}",
    },
  },
  {
    id: 'react-usedeferredvalue',
    title: 'React useDeferredValue',
    url: 'https://react.dev/reference/react/useDeferredValue',
    tags: ['react', 'deferred', 'rendering', 'performance', 'debounce', 'search', 'concurrent'],
    content:
      'useDeferredValue lets part of the UI lag behind a fast-changing value so typing stays responsive. It has no fixed delay and the deferred render can be interrupted, which makes it a rendering tool rather than a way to cut network calls.',
    points: [
      'Debounce reduces requests; useDeferredValue reduces render work. They solve different problems.',
      'The deferred render is interruptible, so a newer keystroke abandons stale work.',
      'It does not stop a fetch from firing for every intermediate value.',
    ],
  },
  {
    id: 'dexie',
    title: 'Dexie.js with React',
    url: 'https://dexie.org/docs/Tutorial/React',
    tags: ['dexie', 'indexeddb', 'react', 'livequery', 'storage', 'offline', 'database'],
    content:
      'Dexie wraps IndexedDB with a promise-based API, typed tables and a declarative schema. Its liveQuery feature re-runs a query whenever the data it read changes, and the dexie-react-hooks package exposes it as useLiveQuery.',
    points: [
      'Declare indexes in db.version(n).stores(); only indexed fields can be used in where() clauses.',
      'Bump the version number whenever the schema changes and Dexie runs the upgrade for you.',
      'Compound indexes such as [chatId+createdAt] make ordered per-conversation reads cheap.',
    ],
  },
  {
    id: 'python-asyncio',
    title: 'Python asyncio',
    url: 'https://docs.python.org/3/library/asyncio.html',
    tags: ['python', 'asyncio', 'async', 'await', 'concurrency', 'tasks', 'gather', 'timeout'],
    content:
      'asyncio runs coroutines on an event loop and is suited to I/O-bound work such as network calls. Since Python 3.11, asyncio.TaskGroup gives structured concurrency and asyncio.timeout() gives a context-manager deadline.',
    points: [
      'asyncio.gather() runs awaitables concurrently; a TaskGroup also cancels siblings when one fails.',
      'CPU-bound work blocks the loop, so move it to a process pool with loop.run_in_executor().',
      'Always await or cancel tasks you create, or exceptions are lost.',
    ],
    snippet: {
      lang: 'python',
      caption: 'Fetch several URLs with a deadline',
      code:
        'import asyncio\nimport aiohttp\n\nasync def fetch(session: aiohttp.ClientSession, url: str) -> str:\n    async with session.get(url) as response:\n        response.raise_for_status()\n        return await response.text()\n\nasync def main(urls: list[str]) -> list[str]:\n    async with aiohttp.ClientSession() as session:\n        async with asyncio.timeout(10):\n            async with asyncio.TaskGroup() as group:\n                tasks = [group.create_task(fetch(session, u)) for u in urls]\n    return [task.result() for task in tasks]',
    },
  },
  {
    id: 'python-sqlite3',
    title: 'Python sqlite3',
    url: 'https://docs.python.org/3/library/sqlite3.html',
    tags: ['python', 'sqlite', 'sql', 'database', 'injection', 'parameters', 'security'],
    content:
      'The sqlite3 module is a DB-API 2.0 interface to SQLite. Values must be passed as parameters with ? or named placeholders instead of string formatting, and using the connection as a context manager commits on success and rolls back on an exception.',
    points: [
      'Parameter binding is the defence against SQL injection; never build queries with f-strings.',
      'The connection context manager does not close the connection, so call close() yourself.',
      'Enable PRAGMA foreign_keys = ON per connection because SQLite leaves it off by default.',
    ],
    snippet: {
      lang: 'python',
      caption: 'Parameterised insert in a transaction',
      code:
        'import sqlite3\n\nwith sqlite3.connect("app.db") as conn:\n    conn.execute("PRAGMA foreign_keys = ON")\n    conn.execute(\n        "INSERT INTO users (email, created_at) VALUES (?, datetime(\'now\'))",\n        (email,),\n    )',
    },
  },
  {
    id: 'telegram-bot-api',
    title: 'Telegram Bot API',
    url: 'https://core.telegram.org/bots/api',
    tags: ['telegram', 'bot', 'api', 'sendmessage', 'getupdates', 'webhook', 'chatbot'],
    content:
      'The Bot API is an HTTP interface: every call goes to https://api.telegram.org/bot<token>/METHOD and returns JSON with an ok flag. A bot receives Update objects either by long polling with getUpdates or through a webhook set with setWebhook.',
    points: [
      'sendMessage needs chat_id and text, and text is limited to 4096 characters after entity parsing.',
      'Every Update carries a monotonically increasing update_id, which you use to acknowledge updates.',
      'getUpdates and setWebhook are mutually exclusive: while a webhook is set, getUpdates returns an error.',
    ],
    snippet: {
      lang: 'ts',
      caption: 'Send a message from a server',
      code:
        "const response = await fetch(`https://api.telegram.org/bot${process.env.TELEGRAM_BOT_TOKEN}/sendMessage`, {\n  method: 'POST',\n  headers: { 'Content-Type': 'application/json' },\n  body: JSON.stringify({ chat_id: chatId, text }),\n})\nif (!response.ok) throw new Error(`Telegram returned ${response.status}`)",
    },
  },
  {
    id: 'telegram-webhooks',
    title: 'Telegram webhooks guide',
    url: 'https://core.telegram.org/bots/webhooks',
    tags: ['telegram', 'webhook', 'https', 'secret token', 'bot', 'tls', 'server'],
    content:
      'A webhook makes Telegram POST each update to an HTTPS URL you control. Supported ports are 443, 80, 88 and 8443, and the secret_token parameter of setWebhook is echoed back in the X-Telegram-Bot-Api-Secret-Token header so your server can reject forged requests.',
    points: [
      'Verify the secret token header on every request before parsing the body.',
      'Respond with a 2xx quickly; Telegram retries failed deliveries.',
      'The URL must be HTTPS with a certificate Telegram can validate.',
    ],
  },
  {
    id: 'wcag-quickref',
    title: 'WCAG 2.1 quick reference',
    url: 'https://www.w3.org/WAI/WCAG21/quickref/',
    tags: ['accessibility', 'wcag', 'contrast', 'a11y', 'touch targets', 'keyboard', 'color'],
    content:
      'WCAG level AA requires a contrast ratio of at least 4.5:1 for normal text and 3:1 for large text and interface components. Success criterion 2.5.5 recommends touch targets of at least 44 by 44 CSS pixels, and every function must work from the keyboard.',
    points: [
      'Do not rely on colour alone to convey state; pair it with text, shape or an icon.',
      'Focus indicators must be visible; removing outlines without a replacement fails 2.4.7.',
      'Respect prefers-reduced-motion for any animation that is not essential.',
    ],
  },
  {
    id: 'postgres-indexes',
    title: 'PostgreSQL indexes',
    url: 'https://www.postgresql.org/docs/current/indexes.html',
    tags: ['postgres', 'postgresql', 'sql', 'index', 'btree', 'database', 'performance', 'query'],
    content:
      'PostgreSQL defaults to B-tree indexes, which handle equality and range queries, and also offers Hash, GiST, SP-GiST, GIN and BRIN for other access patterns. Every index speeds up reads on its columns but adds cost to each write, so index what your queries filter and sort on.',
    points: [
      'Run EXPLAIN (ANALYZE) before and after adding an index to confirm the planner uses it.',
      'GIN suits full-text search and jsonb containment; BRIN suits huge append-only tables.',
      'A multicolumn index is only useful for queries that constrain its leading columns.',
    ],
    snippet: {
      lang: 'sql',
      caption: 'Index for newest-first pagination',
      code:
        'CREATE INDEX CONCURRENTLY messages_chat_created_idx\n  ON messages (chat_id, created_at DESC);\n\nSELECT id, body\nFROM messages\nWHERE chat_id = $1 AND created_at < $2\nORDER BY created_at DESC\nLIMIT 50;',
    },
  },
  {
    id: 'docker-get-started',
    title: 'Docker get started',
    url: 'https://docs.docker.com/get-started/',
    tags: ['docker', 'container', 'image', 'dockerfile', 'compose', 'deployment', 'devops'],
    content:
      'Docker packages an application and its dependencies into an image, and a container is a running instance of that image. A Dockerfile describes the build, docker run starts a container, and Compose describes multi-container setups in one YAML file.',
    points: [
      'Order Dockerfile steps from least to most frequently changing so layer caching helps.',
      'Run the process as a non-root user inside the image.',
      'Use a .dockerignore file to keep secrets and node_modules out of the build context.',
    ],
  },
  {
    id: 'k8s-overview',
    title: 'Kubernetes overview',
    url: 'https://kubernetes.io/docs/concepts/overview/',
    tags: ['kubernetes', 'k8s', 'pods', 'deployment', 'orchestration', 'containers', 'devops', 'scaling'],
    content:
      'Kubernetes schedules containers across a cluster and keeps the actual state matching the state you declare. A Pod is the smallest deployable unit, a Deployment manages replicas and rollouts, and a Service gives a stable address to a changing set of Pods.',
    points: [
      'Set resource requests and limits so the scheduler can place Pods sensibly.',
      'Readiness probes keep traffic away from Pods that are not ready, and liveness probes restart stuck ones.',
      'Configuration lives in ConfigMaps and Secrets rather than baked into images.',
    ],
  },
  {
    id: 'rust-book',
    title: 'The Rust Programming Language',
    url: 'https://doc.rust-lang.org/book/',
    tags: ['rust', 'ownership', 'borrowing', 'result', 'cargo', 'memory safety', 'systems'],
    content:
      'Rust enforces memory safety at compile time through ownership: each value has one owner, borrows are either many shared references or one mutable reference, and the value is dropped when the owner goes out of scope. Fallible functions return Result, and the ? operator propagates errors.',
    points: [
      'No garbage collector is involved; destructors run deterministically at scope end.',
      'The borrow checker rejects data races on shared state at compile time.',
      'cargo handles builds, tests, dependencies and formatting through one tool.',
    ],
    snippet: {
      lang: 'rust',
      caption: 'Propagating errors with ?',
      code:
        'use std::{fs, io};\n\nfn line_count(path: &str) -> Result<usize, io::Error> {\n    let text = fs::read_to_string(path)?;\n    Ok(text.lines().count())\n}',
    },
  },
  {
    id: 'go-effective',
    title: 'Effective Go',
    url: 'https://go.dev/doc/effective_go',
    tags: ['go', 'golang', 'goroutines', 'channels', 'concurrency', 'defer', 'errors'],
    content:
      'Effective Go describes idiomatic Go. Concurrency is built on goroutines and channels under the slogan "Do not communicate by sharing memory; instead, share memory by communicating", errors are ordinary values returned from functions, and defer schedules cleanup for when a function returns.',
    points: [
      'gofmt settles formatting, so style debates do not exist.',
      'Check and handle every returned error; wrap with fmt.Errorf and %w to keep the cause.',
      'Pass context.Context as the first argument to anything that can block or be cancelled.',
    ],
  },
  {
    id: 'ts-generics',
    title: 'TypeScript generics',
    url: 'https://www.typescriptlang.org/docs/handbook/2/generics.html',
    tags: ['typescript', 'generics', 'types', 'constraints', 'extends', 'javascript'],
    content:
      'Generics let a function or type work over many types while keeping the relationship between inputs and outputs. A constraint written as T extends Shape limits what T may be, and TypeScript infers T from the arguments in most calls.',
    points: [
      'Prefer inference over spelling the type argument at the call site.',
      'Use keyof with a constraint to write type-safe property accessors.',
      'Do not add a type parameter that appears only once; it adds noise without safety.',
    ],
    snippet: {
      lang: 'ts',
      caption: 'A constrained accessor',
      code: 'function pick<T, K extends keyof T>(obj: T, key: K): T[K] {\n  return obj[key]\n}\n\nconst port = pick({ host: \'localhost\', port: 5432 }, \'port\') // number',
    },
  },
  {
    id: 'node-streams',
    title: 'Node.js streams',
    url: 'https://nodejs.org/api/stream.html',
    tags: ['node', 'nodejs', 'streams', 'pipeline', 'backpressure', 'files', 'javascript'],
    content:
      'Node.js has four stream types: Readable, Writable, Duplex and Transform. stream.pipeline from stream/promises connects them, forwards errors and destroys every stream on failure, which is safer than chaining .pipe() by hand.',
    points: [
      'Respect the false return of write() and wait for the drain event to apply backpressure.',
      'Async iteration over a Readable is the simplest way to consume chunks.',
      'Always use pipeline so a failed stream does not leak file descriptors.',
    ],
    snippet: {
      lang: 'ts',
      caption: 'Compress a file with pipeline',
      code:
        "import { createReadStream, createWriteStream } from 'node:fs'\nimport { pipeline } from 'node:stream/promises'\nimport { createGzip } from 'node:zlib'\n\nawait pipeline(createReadStream('app.log'), createGzip(), createWriteStream('app.log.gz'))",
    },
  },
  {
    id: 'arch-systemd',
    title: 'systemd (Arch Wiki)',
    url: 'https://wiki.archlinux.org/title/Systemd',
    tags: ['linux', 'systemd', 'service', 'unit', 'journalctl', 'arch', 'daemon', 'boot'],
    content:
      'systemd manages services through unit files, with administrator units placed in /etc/systemd/system. systemctl enable --now starts a unit and enables it at boot, and journalctl -u NAME reads its logs.',
    points: [
      'Run systemctl daemon-reload after editing a unit file.',
      'Restart=on-failure with RestartSec keeps a crashing service from spinning.',
      'Hardening options such as NoNewPrivileges=true and ProtectSystem=strict shrink the attack surface.',
    ],
    snippet: {
      lang: 'ini',
      caption: 'A hardened service unit',
      code:
        '[Unit]\nDescription=Aira Agent API\nAfter=network-online.target\n\n[Service]\nExecStart=/usr/local/bin/aira-agent-api\nUser=aira-agent\nRestart=on-failure\nRestartSec=3\nNoNewPrivileges=true\nProtectSystem=strict\nProtectHome=true\n\n[Install]\nWantedBy=multi-user.target',
    },
  },
  {
    id: 'owasp-top-ten',
    title: 'OWASP Top 10',
    url: 'https://owasp.org/www-project-top-ten/',
    tags: ['security', 'owasp', 'injection', 'access control', 'vulnerabilities', 'web', 'pentest', 'hacking'],
    content:
      'The OWASP Top 10 ranks the most common web application risks. In the 2021 edition, Broken Access Control is first, followed by Cryptographic Failures and Injection, with Server-Side Request Forgery added as A10.',
    points: [
      'Access control must be enforced on the server for every request, not hidden in the UI.',
      'Injection is prevented by parameterised queries and output encoding, not by input blacklists.',
      'Logging and monitoring failures turn a small breach into a long one.',
    ],
  },
  {
    id: 'owasp-authentication',
    title: 'OWASP Authentication Cheat Sheet',
    url: 'https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html',
    tags: ['authentication', 'login', 'passwords', 'security', 'mfa', 'sessions', 'enumeration', 'owasp'],
    content:
      'The cheat sheet recommends generic login error messages so attackers cannot learn which accounts exist, rate limiting or lockout against guessing, and multi-factor authentication wherever possible. Passwords should be allowed to be long and stored with a slow, salted hash.',
    points: [
      'Return the same message and timing for unknown users and wrong passwords.',
      'Check new passwords against known-breached lists instead of imposing composition rules.',
      'Invalidate and rotate the session identifier after login.',
    ],
  },
  {
    id: 'mdn-cors',
    title: 'Cross-Origin Resource Sharing (CORS)',
    url: 'https://developer.mozilla.org/en-US/docs/Web/HTTP/CORS',
    tags: ['cors', 'http', 'browser', 'security', 'headers', 'preflight', 'api', 'origin'],
    content:
      'CORS lets a server declare which other origins may read its responses. Non-simple requests trigger a preflight OPTIONS request, and Access-Control-Allow-Origin cannot be the wildcard when the request includes credentials.',
    points: [
      'CORS is enforced by the browser; it does not protect an API from non-browser clients.',
      'Echo back a validated origin from an allowlist instead of reflecting whatever arrives.',
      'Add Vary: Origin when the response differs by origin so caches stay correct.',
    ],
  },
  {
    id: 'mdn-csp',
    title: 'Content Security Policy',
    url: 'https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP',
    tags: ['csp', 'security', 'xss', 'headers', 'scripts', 'nonce', 'browser'],
    content:
      'Content-Security-Policy is a response header that limits where scripts, styles and other resources may load from, which reduces the impact of cross-site scripting. A strict policy uses nonces or hashes for inline scripts and avoids unsafe-inline and unsafe-eval.',
    points: [
      'Start with Content-Security-Policy-Report-Only to see what would break.',
      'default-src \'self\' with explicit exceptions is easier to audit than a long allowlist.',
      'frame-ancestors replaces X-Frame-Options for clickjacking protection.',
    ],
  },
  {
    id: 'git-book',
    title: 'Pro Git',
    url: 'https://git-scm.com/book/en/v2',
    tags: ['git', 'version control', 'branch', 'rebase', 'merge', 'commit', 'workflow'],
    content:
      'Pro Git covers branching, merging and rebasing in depth. Merge preserves history exactly as it happened, while rebase replays commits onto a new base for a linear history, and the book advises never rebasing commits that others already have.',
    points: [
      'git rebase -i lets you squash and reword local commits before sharing them.',
      'git reflog recovers commits after a bad reset or rebase.',
      'Small, focused commits make git bisect and code review far more effective.',
    ],
  },
  {
    id: 'vite-guide',
    title: 'Vite guide',
    url: 'https://vite.dev/guide/',
    tags: ['vite', 'bundler', 'build', 'frontend', 'env', 'dev server', 'javascript', 'react'],
    content:
      'Vite serves source files over native ES modules in development and produces an optimised bundle for production. Only environment variables prefixed with VITE_ are exposed to client code through import.meta.env, so secrets must never use that prefix.',
    points: [
      'Anything in VITE_ variables ends up readable in the shipped JavaScript.',
      'Web Workers are bundled with new Worker(new URL(...), import.meta.url).',
      'The preview command serves the production build locally for a last check.',
    ],
  },
  {
    id: 'zustand',
    title: 'Zustand',
    url: 'https://zustand.docs.pmnd.rs/',
    tags: ['zustand', 'state', 'react', 'store', 'persist', 'hooks', 'selectors'],
    content:
      'Zustand is a small state library where a store is a hook created with create(). Components subscribe with a selector so they re-render only when the selected slice changes, and the persist middleware saves state to localStorage.',
    points: [
      'Select the smallest slice you need; selecting the whole store re-renders on every change.',
      'Return stable references from selectors or use useShallow for objects and arrays.',
      'Actions live in the store, so they can be called outside React.',
    ],
  },
  {
    id: 'motion-react',
    title: 'Motion for React',
    url: 'https://motion.dev/docs/react',
    tags: ['motion', 'animation', 'spring', 'framer', 'react', 'transitions', 'reduced motion', 'sheet'],
    content:
      'Motion animates React components through the motion element and AnimatePresence, which keeps an exiting element mounted until its exit animation ends. A spring transition is configured with stiffness and damping, and useReducedMotion reads the operating system preference.',
    points: [
      'stiffness 300 with damping 30 settles quickly with almost no overshoot, which suits sheets and dialogs.',
      'Skip the animation entirely when useReducedMotion returns true.',
      'Animate transform and opacity; avoid animating layout properties on large trees.',
    ],
    snippet: {
      lang: 'tsx',
      caption: 'A sheet with a spring and reduced-motion support',
      code:
        "const reduce = useReducedMotion()\n<motion.aside\n  initial={{ x: reduce ? 0 : 48, opacity: 0 }}\n  animate={{ x: 0, opacity: 1 }}\n  exit={{ opacity: 0 }}\n  transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 300, damping: 30 }}\n/>",
    },
  },
  {
    id: 'rfc9110',
    title: 'RFC 9110: HTTP Semantics',
    url: 'https://www.rfc-editor.org/rfc/rfc9110',
    tags: ['http', 'rest', 'api', 'methods', 'status codes', 'idempotent', 'headers'],
    content:
      'RFC 9110 defines HTTP methods and status codes. GET, HEAD and OPTIONS are safe, while PUT and DELETE are idempotent, meaning repeating the request leaves the server in the same state as sending it once.',
    points: [
      'Use 201 with a Location header for creation, 204 when there is nothing to return.',
      '401 means the client is not authenticated; 403 means it is authenticated but not allowed.',
      'POST is neither safe nor idempotent, so retries need an idempotency key.',
    ],
  },
  {
    id: 'rfc6749',
    title: 'RFC 6749: OAuth 2.0',
    url: 'https://www.rfc-editor.org/rfc/rfc6749',
    tags: ['oauth', 'authorization', 'tokens', 'scopes', 'security', 'api', 'login'],
    content:
      'OAuth 2.0 lets a client obtain limited access to a resource on behalf of its owner through an access token. The authorization code grant is the standard flow for apps with a user, and public clients should add PKCE from RFC 7636.',
    points: [
      'Request the narrowest scopes the feature needs.',
      'Keep access tokens short-lived and use refresh tokens to renew them.',
      'Validate the state parameter on the redirect to block cross-site request forgery.',
    ],
  },
  {
    id: 'sqlite-docs',
    title: 'SQLite documentation',
    url: 'https://www.sqlite.org/docs.html',
    tags: ['sqlite', 'sql', 'database', 'wal', 'embedded', 'local', 'storage', 'offline'],
    content:
      'SQLite is a serverless, zero-configuration database stored in a single file. Write-ahead logging mode, enabled with PRAGMA journal_mode=WAL, lets readers continue while a writer commits, which suits apps with one writer and many readers.',
    points: [
      'A single file makes backup and migration straightforward.',
      'Only one writer holds the lock at a time, so keep write transactions short.',
      'It is a strong default for desktop, mobile and single-node web apps.',
    ],
  },
  {
    id: 'libadwaita',
    title: 'libadwaita',
    url: 'https://gnome.pages.gitlab.gnome.org/libadwaita/doc/main/',
    tags: ['gtk4', 'libadwaita', 'adwaita', 'gnome', 'desktop', 'adaptive', 'linux', 'gui'],
    content:
      'libadwaita provides adaptive widgets and styling for GTK4 applications. AdwNavigationSplitView collapses a sidebar layout on narrow windows, AdwBreakpoint changes properties at a given width, and AdwStyleManager follows the system light and dark preference.',
    points: [
      'Use AdwBreakpoint instead of hand-written resize handlers for adaptive layouts.',
      'Prefer the stock style classes so apps follow the system accent and theme.',
      'AdwToastOverlay is the standard way to show transient messages.',
    ],
  },
  {
    id: 'mdn-clipboard',
    title: 'Clipboard API',
    url: 'https://developer.mozilla.org/en-US/docs/Web/API/Clipboard_API',
    tags: ['clipboard', 'copy', 'browser', 'javascript', 'permissions', 'secure context'],
    content:
      'navigator.clipboard.writeText() copies text asynchronously. It only works in a secure context and generally needs a user gesture, so a copy button should call it directly inside its click handler and handle the rejection.',
    points: [
      'Catch the returned promise; permission can be denied or the document unfocused.',
      'Keep a textarea and execCommand fallback only if you must support very old browsers.',
      'Show confirmation near the button, for example by swapping its icon for a check.',
    ],
  },
  {
    id: 'github-actions',
    title: 'GitHub Actions',
    url: 'https://docs.github.com/en/actions',
    tags: ['github', 'actions', 'ci', 'cd', 'workflow', 'yaml', 'automation', 'secrets', 'devops'],
    content:
      'GitHub Actions runs workflows defined as YAML files in .github/workflows. A workflow lists triggers under on, jobs that run on runners, and steps; credentials come from encrypted secrets read as secrets.NAME rather than being written into the file.',
    points: [
      'Pin third-party actions to a full commit SHA, not a moving tag.',
      'Grant the GITHUB_TOKEN the minimum permissions with a permissions block.',
      'Cache dependencies with the setup actions to cut build time.',
    ],
  },
  {
    id: 'nginx-docs',
    title: 'nginx documentation',
    url: 'https://nginx.org/en/docs/',
    tags: ['nginx', 'proxy', 'reverse proxy', 'server', 'tls', 'rate limit', 'deployment', 'linux'],
    content:
      'nginx can terminate TLS and forward requests to an application with proxy_pass. The limit_req directive applies a leaky-bucket rate limit per key such as the client address, which blunts brute-force and scraping.',
    points: [
      'Pass the original host and client address upstream with proxy_set_header.',
      'Disable proxy buffering for server-sent events and streamed responses.',
      'Redirect HTTP to HTTPS and send a Strict-Transport-Security header.',
    ],
  },
]
