// Only the current native player can resolve these row handles. Keep one
// bounded, detached prefix in this WebView and never retain the live shelf.
const lifetime = 10 * 60 * 1000
const handle = value => typeof value === 'string' && /^[0-9a-f]{24}$/.test(value)
const validTime = (loaded, now) => Number.isSafeInteger(loaded) && loaded > 0 &&
  loaded <= now && now - loaded < lifetime
const thumbnail = /^data:image\/jpeg;base64,\/9j\/[a-zA-Z0-9+/]{1,6460}={0,2}$/
let saved = null
let expiry
// shelf updates page.loaded on every append. The first batch survives those
// updates, but is replaced on refresh. A late cover must not revive an old one.
const origins = new WeakMap()

export function forgetLibrary() {
  clearTimeout(expiry)
  saved = null
}

function player(state) {
  const id = state?.native === true && state.active === true && state.available !== false &&
    state.libraryError !== true && state.signed !== false && handle(state.playerId) ? state.playerId : null
  if (saved && saved.id !== id) forgetLibrary()
  return id
}

function text(value, limit) {
  return typeof value === 'string' && value.length <= limit*2 && [...value].length <= limit &&
    !/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(value)
}

function song(row) {
  if (row?.type !== 'songs' || !handle(row.ref) || typeof row.available !== 'boolean' ||
      !text(row.title,110) || !row.title.trim() || !text(row.subtitle ?? '',100) ||
      !Number.isSafeInteger(row.duration) || row.duration < 0 || row.duration > 604800) return null
  const item = {type:'songs', ref:row.ref, title:row.title, subtitle:row.subtitle ?? '',
    duration:row.duration, available:row.available}
  if (row.hasCover === true) item.hasCover = true
  if (typeof row.color === 'string' && /^[0-9a-f]{6}$/i.test(row.color)) item.color = row.color
  if (typeof row.cover === 'string' && row.cover.length < 6500 && thumbnail.test(row.cover)) item.cover = row.cover
  return item
}

function copy() {
  const {page, origin} = saved
  const batches = page.batches.map(batch=>({...batch}))
  origins.set(batches[0],origin)
  return {...page, rows:page.rows.map(row=>({...row})), batches}
}

export function recallLibrary(state) {
  if (!player(state) || !saved) return null
  if (validTime(saved.page.loaded,Date.now())) return copy()
  forgetLibrary()
  return null
}

// Retain whole batches so a tap can enqueue the exact remainder of its
// original batch and continue at the server's cursor. A filtered page may
// have fewer than 12 entries. Never infer an offset from the number of rows.
function prefix(page) {
  if (!Array.isArray(page.batches) || !Array.isArray(page.rows)) return null
  const batches = []
  let end = 0, next = 0
  for (const batch of page.batches.slice(0,10)) {
    const limit = batch?.end, cursor = batch?.next
    if (!Number.isSafeInteger(limit) || limit<=end || limit-end>12 || limit>page.rows.length ||
        !Number.isSafeInteger(cursor) || cursor<0 || cursor>1000000 ||
        (cursor && cursor<=next) || (!cursor && limit<page.rows.length)) return null
    batches.push({end:limit,next:cursor})
    end = limit
    next = cursor
  }
  if (!end || (end<page.rows.length && batches.length<10)) return null
  return {end,next,batches}
}

export function rememberLibrary(state, page) {
  const id = player(state)
  if (!id) return null
  if (['login','denied','subscription','missing'].includes(page?.code)) forgetLibrary()
  if (page?.kind !== 'songs' || page.code !== 'ok' || page.term || page.parent || page.item ||
      (page.tab !== undefined && page.tab !== 'library')) return null

  const batch = Array.isArray(page.batches) && page.batches[0]
  const origin = origins.get(batch)
  if (origin && origin !== saved?.origin) return null
  const loaded = origin?.loaded ?? page.loaded
  const now = Date.now()
  const subset = prefix(page)
  if (!subset || !validTime(loaded,now) || !validTime(page.loaded,now)) {
    forgetLibrary()
    return null
  }
  const {end,next,batches} = subset
  const rows = []
  for (let i=0; i<end; i++) {
    const row = song(page.rows[i])
    if (!row) {
      forgetLibrary()
      return null
    }
    rows.push(row)
  }
  const scroll = Number.isSafeInteger(page.scroll) && page.scroll >= 0 && page.scroll < end*100
    ? page.scroll : 0
  if (!origin) {
    forgetLibrary()
    expiry = setTimeout(forgetLibrary,lifetime - (now-loaded))
    expiry.unref?.()
  }
  saved = {id, origin:origin ?? {loaded}, page:{
    kind:'songs', term:'', parent:null, item:null, tab:'library', rows, batches,
    code:'ok', more:next, loaded, message:'', pending:false, rechecking:false, attempts:0, scroll, revision:batches.length,
  }}
  if (typeof state.region==='string' && /^[a-z]{2}$/.test(state.region)) saved.page.region=state.region
  origins.set(batch,saved.origin)
  return copy()
}
