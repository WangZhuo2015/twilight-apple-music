import {snapshot} from './player.js'

// The browser owns the screen until browse settles. Cancellation only requests
// that handoff. A late cancellation reply cannot affect a subsequent launch.
export function createSession(host, changed) {
  let state = snapshot({})
  let phase = 'loading'
  let error = ''
  let retryPage = null
  let openingPage = null
  let revision = 0
  let launch = 0
  let closed = false
  const busy = () => closed || ['opening', 'cancelling', 'control'].includes(phase)
  // Playback and master volume have different clocks. Keep transport free
  // during a key repeat and never install a stale media snapshot from a
  // volume acknowledgement. Relative taps run against the physical level.
  const adjustments = []
  let writing = false, target = null
  const publish = () => changed({
    state: target === null ? state : {...state, volume:target},
    phase, error, retryPage, openingPage,
  })

  async function adjust(action, value) {
    if (closed || openingPage || state.volume === null) return
    const absolute = action === 'volume'
    const direction = action === 'volumeUp' ? 5 : -5
    const next = absolute ? value : (target ?? state.volume) + direction
    if (!Number.isFinite(next)) return
    target = Math.max(0,Math.min(100,Math.round(next)))
    if (absolute) adjustments.length = 0
    adjustments.push(absolute ? {action,value:target} : {action})
    publish()
    if (writing) return
    writing = true
    try {
      while (!closed && adjustments.length) {
        const ack = snapshot(await host.call('music.control',adjustments.shift()))
        if (closed || state.volume === null) break
        if (ack.volume !== null && ack.volumeAt >= state.volumeAt)
          state = {...state,volume:ack.volume,volumeAt:ack.volumeAt}
      }
    } catch (e) {
      if (!closed) {
        host.toast(e.message)
        await refresh()
      }
    } finally {
      adjustments.length = 0
      target = null
      writing = false
      if (!closed) publish()
    }
  }

  function update(data) {
    if (closed) return
    revision++
    const next = snapshot(data)
    if (next.volume !== null && state.volume !== null && next.volumeAt < state.volumeAt) {
      next.volume = state.volume
      next.volumeAt = state.volumeAt
    }
    state = next
    if (state.volume === null) {
      adjustments.length = 0
      target = null
    }
    if (phase === 'loading') phase = 'ready'
    if (!retryPage) error = ''
    publish()
  }

  async function refresh(landing=false, initial) {
    const ticket = ++revision
    try {
      const data = await (initial ?? host.call('music.status',landing ? {landing:true} : undefined))
      if (!closed && ticket === revision) {
        update(data)
        if (landing && !data?.active) return data?.landing
      }
    } catch (e) {
      if (closed || ticket !== revision) return
      if (!retryPage) error = e.message
      phase = 'ready'
      state = snapshot({})
      publish()
    }
  }

  async function control(action, value) {
    if (['volume','volumeUp','volumeDown'].includes(action)) return adjust(action,value)
    if (busy() || !state.active) return
    phase = 'control'
    const ticket = ++revision
    publish()
    try {
      const result = await host.call('music.control', value === undefined ? {action} : {action, value})
      if (closed) return
      phase = 'ready'
      if (action === 'stop') host.go('home')
      else if (ticket === revision) update(result)
      else publish()
      return true
    } catch (e) {
      if (closed) return
      host.toast(e.message)
      phase = 'ready'
      publish()
      await refresh()
    }
  }

  async function browse(page) {
    if (busy()) return
    launch++
    const ticket = ++revision
    phase = 'opening'
    openingPage = page
    error = ''
    retryPage = null
    publish()
    let result
    try {
      result = await host.call('music.browse', {page})
    } catch (e) {
      if (phase !== 'cancelling') {
        error = e.message
        retryPage = page
      }
    }
    if (closed) return
    openingPage = null
    phase = 'ready'
    // The service returns the post-handoff state. Avoid painting the previous
    // panel or racing a second status request when that snapshot is fresh.
    if (ticket === revision && typeof result?.active === 'boolean') return update(result)
    publish()
    await refresh()
  }

  async function cancelOpen() {
    if (closed || phase !== 'opening') return
    const ticket = launch
    phase = 'cancelling'
    publish()
    try {
      await host.call('music.cancel')
    } catch (e) {
      if (closed || ticket !== launch || phase !== 'cancelling') return
      phase = 'opening'
      host.toast(e.message)
      publish()
    }
  }

  function primary() {
    if (phase === 'opening') return cancelOpen()
    if (busy() || phase === 'loading') return
    if (retryPage) {
      // A browser that went away while resuming has no tab to return to.
      return browse(retryPage === 'resume' && !state.active ? 'search' : retryPage)
    }
    if (state.available) {
      // The user may have moved anywhere inside the official site. Only an
      // explicit shortcut should navigate. Resume keeps that tab untouched.
      if (state.libraryError && !state.hasTrack) return browse('library')
      return browse(state.active ? 'resume' : 'search')
    }
    phase = 'loading'
    publish()
    return refresh()
  }

  const unsubscribe = host.on('music.status', update)
  function close() {
    if (closed) return
    closed = true
    unsubscribe()
    if (phase === 'opening') host.call('music.cancel').catch(() => {})
  }

  publish()
  return {refresh, control, browse, cancelOpen, primary, close}
}
