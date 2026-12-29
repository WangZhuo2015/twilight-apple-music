const clamp = (value, max) => Number.isFinite(value) ? Math.min(max, Math.max(0, value)) : 0
const plain = value => typeof value === 'string'
  ? value.slice(0, 960).replace(/[\u0000-\u001F\u007F\u202A-\u202E\u2066-\u2069]/g, ' ').trim()
  : ''

export function snapshot(data) {
  const active = !!(data.available && data.active)
  const volumeAt = data.available && Number.isSafeInteger(data.volumeAt) && data.volumeAt>0 ? data.volumeAt : 0
  const ref = active && typeof data.ref === 'string' && /^[0-9a-f]{24}$/.test(data.ref) ? data.ref : ''
  const cover = ref && typeof data.cover === 'string' && data.cover.length < 6500 &&
    /^data:image\/jpeg;base64,\/9j\/[a-zA-Z0-9+/]+={0,2}$/.test(data.cover) ? data.cover : ''
  const playing = active && data.status === 'Playing'
  const paused = active && data.status === 'Paused'
  const title = active ? plain(data.title) : ''
  const artist = active ? plain(data.artist) : ''
  const length = active ? clamp(data.length, 604800) : 0
  const position = clamp(data.position,length)
  const generation = active && data.native && Number.isSafeInteger(data.generation) && data.generation>0
    ? data.generation : 0
  const positionMs = Number.isSafeInteger(data.positionMs) && Math.floor(data.positionMs/1000)===position
    ? clamp(data.positionMs,length*1000) : position*1000
  return {
    available: !!data.available, active, playing, paused, title, artist, length,
    native: active && data.native===true,
    playerId: active && data.native===true && typeof data.playerId==='string' && /^[0-9a-f]{24}$/.test(data.playerId)
      ? data.playerId : '',
    ref, cover, preview:!!ref && data.preview === true,
    libraryError: active && data.libraryError === true && data.status === 'Stopped',
    hint: plain(data.hint),
    position, positionMs, generation,
    volume: (active || volumeAt>0) && Number.isFinite(data.volume) ? Math.round(clamp(data.volume, 100)) : null,
    volumeAt,
    canToggle: active && !!(playing ? data.canPause : data.canPlay),
    canSeek: length > 0 && !!data.canSeek,
    canPrevious: active && !!data.canPrevious,
    canNext: active && !!data.canNext,
    hasTrack: active && !!(playing || paused || title || artist || length || data.canPlay),
  }
}

export function stamp(seconds) {
  const two = n => String(Math.floor(n) % 60).padStart(2, '0')
  const minutes = Math.floor(seconds / 60)
  const prefix = minutes >= 60 ? Math.floor(minutes / 60) + ':' + two(minutes) : minutes
  return prefix + ':' + two(seconds)
}

// The player supplies an opaque reference for a manual selection. After a
// natural transition MPRIS may only have a title, artist and track clock.
// A second version on the same album can share both strings. Never turn a
// tap on an ambiguous row into Pause, or reuse that version's cover.
export function playingRow(state, rows, chosen) {
  if (!state.hasTrack || !rows?.length) return null
  if (state.ref) {
    if (chosen?.type==='songs' && chosen.ref===state.ref && rows.includes(chosen)) return chosen
    return rows.find(r=>r.type==='songs' && r.ref===state.ref) || null
  }
  if (!state.title) return null
  const norm = s => (s || '').trim().toLowerCase()
  const title = norm(state.title), artist = norm(state.artist)
  let best = null, score = Infinity
  for (const row of rows) {
    if (row.type!=='songs' || norm(row.title)!==title ||
        (artist && row.subtitle && norm(row.subtitle)!==artist)) continue
    // Chrome truncates to seconds. MusicKit rounds its catalog duration.
    // A short sample says nothing about the length of the full recording.
    const timed = state.length>32 && row.duration>0
    const delta = timed ? Math.abs(state.length-row.duration) : 3
    if (timed && delta>2) continue
    if (delta<score) { best=row; score=delta }
    else if (delta===score) best=null
  }
  return best
}

export function sameTrack(a, b) {
  return (a.playerId || '') === (b.playerId || '') &&
    (a.generation || 0) === (b.generation || 0) && (a.ref || '') === (b.ref || '') &&
    a.title === b.title && a.artist === b.artist && a.length === b.length
}

// The host only receives the final value. A change of track, a second finger
// or a vertical escape invalidates the entire gesture, even if it moves back.
export function slider(element, action, preview, commit, signal) {
  const viewport = element.ownerDocument.defaultView
  let drag = null
  const listen = (target, name, fn, capture = false) => target.addEventListener(name, fn, {signal, capture})
  function cancel() {
    if (!drag) return
    const id = drag.id
    drag = null
    if (element.hasPointerCapture(id)) element.releasePointerCapture(id)
    element.classList.remove('dragging')
    preview(null)
  }
  function move(event) {
    if (event.pointerId !== drag?.id) return
    const {left, width, top, height} = drag.rect
    if (Math.abs(event.clientY - top - height / 2) > 110 || event.clientX < 0 || event.clientX >= viewport.innerWidth) {
      cancel()
      return
    }
    const fraction = clamp((event.clientX - left) / width, 1)
    drag.value = action === 'seek' ? fraction : Math.round(fraction * 100)
    preview(drag.value)
  }
  listen(viewport, 'blur', cancel)
  listen(viewport, 'pointerdown', event => {
    if (drag && drag.id !== event.pointerId) cancel()
  }, true)
  listen(element, 'pointerdown', event => {
    if (!event.isPrimary || event.button !== 0 || element.tabIndex < 0 || drag) return
    event.preventDefault()
    element.setPointerCapture(event.pointerId)
    drag = {id: event.pointerId, rect: element.getBoundingClientRect()}
    element.classList.add('dragging')
    move(event)
  })
  listen(element, 'pointermove', move)
  listen(element, 'pointerup', event => {
    move(event)
    if (event.pointerId !== drag?.id) return
    const {value} = drag
    cancel()
    commit(action, value)
  })
  for (const name of ['pointercancel', 'lostpointercapture']) {
    listen(element, name, event => {
      if (drag?.id === event.pointerId) cancel()
    })
  }
  listen(element, 'keydown', event => {
    if (event.key === 'Escape') cancel()
    if (element.tabIndex < 0 || drag) return
    const max = Number(element.getAttribute('aria-valuemax'))
    const now = Number(element.getAttribute('aria-valuenow'))
    const keys = {ArrowLeft: now - 5, ArrowDown: now - 5, ArrowRight: now + 5, ArrowUp: now + 5, Home: 0, End: max}
    if (!Object.hasOwn(keys, event.key)) return
    event.preventDefault()
    const next = clamp(keys[event.key], max)
    commit(action, action === 'seek' ? next / max : next)
  })
  return cancel
}
