import { Icon } from '../common/Icon'

/**
 * What a browser tab with no runtime shows.
 *
 * The interface used to fall back to a client that simulated the whole runtime in
 * the browser, so this page would have shown conversations, messages and runs
 * that never happened. There is no second backend: the app talks to the Aira
 * bridge and nothing else, and without one it says so.
 */
export function NoRuntime() {
  return (
    <main className="setup-shell">
      <div className="setup" style={{ display: 'grid', placeItems: 'center' }}>
      <div className="setup-card" role="status">
        <div className="setup-mark">
          <Icon name="chat" size={20} />
        </div>
        <h1 className="setup-title">Aira needs its runtime</h1>
        <p className="setup-intro">
          This is the Aira interface, and the runtime that answers your chats runs in the Aira desktop app on this
          machine. This tab has no connection to it, so there is nothing here to show.
        </p>
        <ul className="plainlist setup-list">
          <li>
            <Icon name="check" size={15} /> Open Aira from the desktop app, which starts its runtime and hands this page
            the address.
          </li>
          <li>
            <Icon name="check" size={15} /> If the app is open already, reload this tab from it rather than from a
            bookmark.
          </li>
        </ul>
      </div>
      </div>
    </main>
  )
}
