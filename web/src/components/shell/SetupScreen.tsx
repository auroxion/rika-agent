import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useCustomization } from '../../lib/bridge/customization'
import { Icon } from '../common/Icon'

/**
 * First run.
 *
 * The bridge starts with no profile and no setup flag, and the web used to drop
 * a fresh install into an empty chat with no name, no picture and no idea where
 * anything else lives. This asks for the three things the bridge stores locally
 * (a name, a picture, interests), says where providers and the sandbox live, and
 * records that setup is done. Every field here is editable later in Settings.
 */
export function SetupScreen() {
  const profile = useCustomization((s) => s.profile)
  const avatar = useCustomization((s) => s.avatar)
  const onboarding = useCustomization((s) => s.onboarding)
  const error = useCustomization((s) => s.error)
  const save = useCustomization((s) => s.save)
  const uploadAvatar = useCustomization((s) => s.uploadAvatar)
  const clearAvatar = useCustomization((s) => s.clearAvatar)
  const complete = useCustomization((s) => s.complete)
  const [name, setName] = useState(profile.display_name)
  const [interests, setInterests] = useState<string[]>(profile.interests)
  const [interest, setInterest] = useState('')
  const [busy, setBusy] = useState(false)
  const file = useRef<HTMLInputElement>(null)

  // The profile is loaded before this screen mounts, so local state is the edit.
  // Syncing it back from the store on every change would wipe a name or an
  // interest the user typed after the last save.

  const addInterest = () => {
    const value = interest.trim()
    if (!value || interests.some((item) => item.toLowerCase() === value.toLowerCase())) return
    setInterests([...interests, value])
    setInterest('')
  }

  const finish = async (skip = false) => {
    setBusy(true)
    if (!skip) {
      const patch: { display_name?: string; interests?: string[] } = {}
      if (name.trim() !== profile.display_name) patch.display_name = name.trim()
      if (interests.join('|') !== profile.interests.join('|')) patch.interests = interests
      if (Object.keys(patch).length) await save(patch)
    }
    const done = await complete()
    setBusy(false)
    if (done) return
    setBusy(false)
  }

  const providers = onboarding?.provider_profile_count ?? 0

  return (
    <div className="setup">
      <div className="setup-card">
        <header className="setup-head">
          <span className="setup-mark" aria-hidden="true"><Icon name="chat" size={22} /></span>
          <h1 className="setup-title">Set up Aira</h1>
          <p className="setup-copy muted">
            Everything here stays on this machine. Nothing is uploaded, and every field can be changed later in Settings.
          </p>
        </header>

        <div className="setup-row">
          <label className="setup-label" htmlFor="setup-name">What should Aira call you?</label>
          <input
            id="setup-name"
            className="input"
            autoComplete="given-name"
            placeholder="Your name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            onBlur={() => { if (name.trim() !== profile.display_name) void save({ display_name: name.trim() }) }}
          />
        </div>

        <div className="setup-row">
          <span className="setup-label">A picture, if you want one</span>
          <div className="setup-avatar">
            {avatar ? <img src={avatar} alt="Your profile picture" /> : <span className="setup-avatar-empty"><Icon name="image" size={20} /></span>}
            <div className="setup-avatar-actions">
              <input
                ref={file}
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                className="sr-only"
                onChange={(event) => {
                  const chosen = event.target.files?.[0]
                  if (chosen) void uploadAvatar(chosen)
                  event.target.value = ''
                }}
              />
              <button type="button" className="btn btn-sm" onClick={() => file.current?.click()}>Choose picture</button>
              {avatar && <button type="button" className="btn btn-sm" onClick={() => void clearAvatar()}>Remove</button>}
            </div>
          </div>
          <p className="field-hint">PNG, JPEG, WebP or GIF, up to 2 MB.</p>
        </div>

        <div className="setup-row">
          <label className="setup-label" htmlFor="setup-interest">Interests, so context starts useful</label>
          <div className="setup-interest">
            <input
              id="setup-interest"
              className="input"
              placeholder="e.g. distributed systems"
              value={interest}
              onChange={(event) => setInterest(event.target.value)}
              onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); addInterest() } }}
            />
            <button type="button" className="btn btn-sm" disabled={!interest.trim()} onClick={addInterest}>
              <Icon name="plus" size={14} /> Add
            </button>
          </div>
          {interests.length > 0 && (
            <ul className="setup-chips">
              {interests.map((item) => (
                <li key={item} className="chip">
                  {item}
                  <button type="button" className="chip-x" aria-label={`Remove ${item}`} onClick={() => setInterests(interests.filter((entry) => entry !== item))}>
                    <Icon name="close" size={12} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="setup-row setup-next">
          <p className="setup-label">Two more things, whenever you want them</p>
          <ul className="setup-links">
            <li>
              <Icon name="key" size={15} />
              {providers > 0
                ? `${providers} ${providers === 1 ? 'provider is' : 'providers are'} connected.`
                : <span>No provider yet. <Link to="/settings/providers">Add one</Link> before asking Aira anything.</span>}
            </li>
            <li>
              <Icon name="server" size={15} />
              <span>A sandbox image is what gives a chat its own computer. <Link to="/settings">Settings</Link> has it.</span>
            </li>
          </ul>
        </div>

        {error && <p className="field-error">{error}</p>}

        <footer className="setup-foot">
          <button type="button" className="btn" disabled={busy} onClick={() => void finish(true)}>Skip for now</button>
          <button type="button" className="btn primary" disabled={busy} onClick={() => void finish(false)}>
            {busy ? 'Saving…' : 'Finish setup'}
          </button>
        </footer>
      </div>
    </div>
  )
}
