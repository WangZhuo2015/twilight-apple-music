// Coalesce navigation reads, but send a tap immediately on the same player.
export const groups = {
  library: {songs:'歌曲', playlists:'歌单', albums:'专辑', artists:'艺人', recent:'最近添加'},
  search: {find:'歌曲', findAlbums:'专辑', findLists:'歌单', mine:'资料库'},
  charts: {charts:'热门'}, history: {history:'最近播放'},
}
export const group = kind => Object.keys(groups).find(k => Object.hasOwn(groups[k], kind))
export const errors = {
  subscription: ['暂时无法访问资料库', 'Apple 已识别登录，尚未向这台音响开放订阅权限。'],
  login: ['需要登录 Apple Music', '登录后可读取你的资料库，音响会保留本次登录。'],
  denied: ['Apple 未允许本次访问', '请稍后重试。现有登录已保留。'],
  network: ['暂时连不上 Apple Music', '请检查音响的无线网络，稍后重试。'],
  timeout: ['Apple Music 响应超时', '连接时间过长，请稍后再试。'],
  missing: ['内容已更新', '重新加载列表后再选择这项内容。'],
  limited: ['请求过于频繁', '请稍等片刻，再试一次。'],
  unavailable: ['暂时无法播放这首歌', '请选择另一首歌。'],
  unsupported: ['本机暂不支持此音频', '请选择另一首歌。'],
  notAllowed: ['未能开始播放', '请再点一次要播放的歌曲。'],
  playback: ['Apple Music 播放失败', '请检查连接或选择其他歌曲。'],
}
const personal = kind => group(kind) === 'library' || kind === 'mine' || kind === 'history'

function page(kind, term = '', parent = null, item = null) {
  return {kind, term, parent, item, tab:parent?.tab ?? group(kind), rows:[], batches:[], code:'', more:0,
    pending:false, rechecking:false, attempts:0, scroll:0, revision:0}
}

// After the owner fixes sharing on their phone, refresh the visible, blocked
// library without replacing a search, public chart, or playback queue.
const delays = [30000, 90000, 180000]
export function createShelf(host, changed, played, {foreground, after=setTimeout, cancel=clearTimeout} = {}) {
  let current, next, running = false, closed = false, accessRevision = 0
  let signed, region = '', rights = '', selection = null, query = ''
  let subscriptionActive, timer = null
  function dropChoice(notify=false) {
    if (!current?.choice) return
    current.choice = null
    if (notify) emit()
  }
  function reserve(row) {
    const view = current
    const repeat = view.choice===row
    dropChoice()
    if (!repeat && view.pending && view.rows.includes(row)) {
      view.choice = row
    }
    emit()
  }
  function verify(view, result) {
    const row = view.choice
    const index = view.rows.indexOf(row)
    const fresh = result.rows?.[index]
    dropChoice()
    if (!row || !foreground?.()) return
    if (result.code!=='ok') return
    if (result.signed===true && view.cached.region===result.region && result.tag===view.cached.tag &&
        fresh?.type==='songs' && fresh.available && fresh.title===row.title &&
        fresh.subtitle===row.subtitle && fresh.duration===row.duration && /^[0-9a-f]{24}$/.test(fresh.ref)) return fresh
    host.toast('资料库已更新，请重新选歌')
  }
  // Keep the loaded prefix and real scroll offset as one unit. Never persist
  // opaque handles or personal search terms in the shared desktop WebView.
  const pages = new Map()
  const key = p => JSON.stringify([p.kind,p.term,p.item?.ref ?? ''])
  function save(view) {
    if (!view || view.code!=='ok' || !view.rows.length || view.rows.length>360) return
    pages.delete(key(view))
    pages.set(key(view),view)
    let total = 0
    for (const cached of pages.values()) total += cached.rows.length
    while (pages.size>12 || total>720) {
      const first = pages.keys().next().value
      total -= pages.get(first).rows.length
      pages.delete(first)
    }
  }
  const fresh = view => view?.code==='ok' && Date.now()-view.loaded < (view.kind==='history' ? 15000 : 600000)
  function visit(view, landing=false) {
    if (current && key(current)===key(view) && (current.pending ||
        fresh(current))) return
    cancelCheck()
    dropChoice()
    if (next) next.view.pending = false
    next = null
    const cached = pages.get(key(view))
    if (fresh(cached)) {
      current = cached
      current.parent = view.parent
      current.item = view.item
      current.tab = view.tab
      save(current)
      emit()
      return
    }
    current = view
    read(landing)
  }
  let libraryKind = 'songs', searchKind = 'find'
  const emit = () => {
    if (!closed) changed({page:current, signed, region, rights, subscriptionActive, accessRevision,
      checkingAgain:timer !== null, selection, query, libraryKind, searchKind})
  }
  function cancelCheck() {
    if (timer !== null) cancel(timer)
    timer = null
  }
  function checkAgain(view) {
    const transient = view.attempts > 0 && ['network','timeout'].includes(view.code)
    if (!foreground || (view.code !== 'subscription' && !transient) || !signed || view.tab !== 'library' ||
        view.parent || view.rows.length || view.attempts >= delays.length) return
    const id = after(() => {
      if (closed || view !== current || timer !== id) return
      timer = null
      view.attempts++
      if (!foreground()) {
        checkAgain(view)
        emit()
        return
      }
      read(false, true)
    }, delays[view.attempts])
    timer = id
  }
  function invalidate() {
    dropChoice()
    accessRevision++
    cancelCheck()
    pages.clear()
    selection = null
  }
  function discardView(code) {
    next = null
    current = current.parent ? page('songs') : page(current.kind,current.term)
    current.code = code === 'ok' ? 'missing' : code
    checkAgain(current)
  }
  function remember(reply, kind, stale=false) {
    const known = !!reply.region && typeof reply.signed === 'boolean'
    const refused = ['subscription','login','denied'].includes(reply.code)
    const changed = known && signed !== undefined && (reply.region!==region || reply.signed!==signed)
    // Navigation can supersede rows, but never a revocation from the same
    // player. Conversely, an obsolete success cannot restore access.
    if (!refused && !changed && (stale || !known)) return false
    if (changed || refused) {
      invalidate()
      rights = ''
    }
    if (known) {
      signed = reply.signed
      region = reply.region
    }
    if (reply.code==='login') signed = false
    if (!signed) rights = 'login'
    else if (reply.code === 'subscription') rights = 'subscription'
    else if (reply.code === 'ok' && personal(kind)) rights = 'ok'
    else if (rights === 'login') rights = ''
    if (rights !== 'subscription') subscriptionActive = undefined
    else if (reply.code === 'subscription')
      subscriptionActive = typeof reply.subscriptionActive === 'boolean' ? reply.subscriptionActive : undefined
    return changed || refused
  }
  async function collect(request) {
    try {
      // A long search can also be the continuation source of a queue.
      // Stage text only. A partial transfer can never trigger playback.
      const term=request.term || request.source?.term
      if (term?.length>1800) {
        let token
        for (let start=0,offset=0;start<term.length;) {
          if (closed) return {code:'cancelled'}
          let end=Math.min(start+1800,term.length)
          if (end<term.length && /[\uD800-\uDBFF]/.test(term[end-1])) end--
          const reply=await host.call('music.collection',{kind:'termPart',part:term.slice(start,end),token,offset:offset++})
          if (!reply?.token) return {code:'network'}
          token=reply.token
          start=end
        }
        if (closed) return {code:'cancelled'}
        request=request.term ? {...request,term:'',token} : {...request,source:{...request.source,term:''},token}
      }
      const result = await host.call('music.collection', request)
      if (result?.code) return result
    } catch (e) { return {code:'network',message:e.message} }
    return {code:'network'}
  }
  async function pump() {
    running = true
    try {
      while (next && !closed) {
        const job = next
        next = null
        let {view, request} = job
        const result = await collect(request)
        if (closed || job.accessRevision !== accessRevision) continue
        view.pending = view.rechecking = false
        const stale = view !== current
        const revoked = remember(result, request.kind, stale)
        if (stale) {
          if (revoked) {
            // An unsent first page carries no handles from the old player.
            // A cached page, child link or continuation must be discarded.
            if (next && !current.parent && !current.rows.length && !next.request.offset)
              next.accessRevision = accessRevision
            else discardView(result.code)
          }
          emit()
          continue
        }
        let resume
        if (view.cached) {
          // Drop all unverified cards, even on a failed read. A queued
          // gesture may only play a new handle from this exact live reply.
          if (!revoked) resume = verify(view,result)
          current = view = page('songs')
          if (result.tag===job.view.cached.tag) view.tag = result.tag
        }
        if (job.landing && ['subscription','login'].includes(result.code)) {
          // The charts have their own selected tab and an explicit status.
          // Never pass public songs off as a member's personal collection.
          open('charts')
          continue
        }
        if (revoked && (view.parent || request.offset || (view.rows.length && result.code!=='ok'))) {
          discardView(result.code)
          emit()
          continue
        }
        if (result.code === 'ok' && Array.isArray(result.rows)) {
          if (job.replace) {
            current = page(view.kind,view.term,view.parent,view.item)
            current.scroll = view.scroll
          }
          const target = current
          target.code = 'ok'
          target.loaded = Date.now()
          target.message = ''
          target.rows.push(...result.rows)
          target.more = Number.isSafeInteger(result.more) && result.more > request.offset ? result.more : 0
          target.batches.push({end:target.rows.length,next:target.more})
          target.revision++
          if (job.replace) pages.delete(key(target))
          save(target)
        } else if (job.replace && ['network','timeout','limited'].includes(result.code)) {
          host.toast('刷新失败，已保留原来的列表')
        } else {
          view.code = Object.hasOwn(errors, result.code) ? result.code : 'network'
          view.message = result.message
          checkAgain(view)
        }
        if (resume && current.rows.includes(resume)) void play(resume)
        else emit()
      }
    } finally { running = false }
  }
  function read(landing = false, rechecking = false, replace = false) {
    // A play request already owns a copy of its suffix and cursor.
    // The independent read lane can keep browsing during network startup.
    if (closed || current.pending) return
    cancelCheck()
    const {kind,term,item,more} = current
    const request = {kind, offset:replace ? 0 : more}
    if (replace) request.refresh = true
    if (item) request.ref = item.ref
    else if (term) request.term = term
    current.pending = true
    current.rechecking = rechecking
    if (next) next.view.pending = false
    next = {request,landing,replace,accessRevision,view:current}
    emit()
    if (!running) void pump()
  }
  function open(kind, term = '', landing = false) {
    if (closed || !group(kind)) return
    if (group(kind) === 'search') {
      query = term.trim()
      if (!query) return
      term = query
      searchKind = kind
    }
    if (group(kind) === 'library') libraryKind = kind
    visit(page(kind, term),landing)
  }
  function enter(row) {
    if (closed || !current?.rows.includes(row)) return
    if (row.type === 'songs') return play(row)
    visit(page('children', '', current, row))
  }
  async function play(row = current?.item) {
    if (!row?.available || selection || closed || !['albums','playlists','songs'].includes(row.type)) return
    if (current?.cached) return reserve(row)
    selection = row
    const request = {kind:row.type === 'songs' ? 'play' : 'all',ref:row.ref}
    if (row.type==='songs') {
      const at = current.rows.indexOf(row)
      const batch = current.batches.find(b=>b.end>at)
      if (!batch || at<0) { selection = null; return }
      const following = current.rows.slice(at+1,batch.end)
        .filter(s=>s.available && s.type==='songs').map(s=>s.ref)
      if (following.length) request.following = following
      if (batch.next && current.kind!=='recent') {
        const source = request.source = {kind:current.kind,offset:batch.next}
        if (current.item) source.ref = current.item.ref
        if (current.term) source.term = current.term
      }
    }
    const ticket = accessRevision
    // Launch the write before updating the dock or touching its artwork.
    const response = collect(request)
    emit()
    const result = await response
    if (closed || ticket !== accessRevision) return
    selection = null
    const revoked = remember(result, request.kind)
    if (revoked) discardView(result.code)
    if (result.code !== 'ok') host.toast(result.message || (errors[result.code] ?? errors.playback)[0])
    else if (!revoked) played(row, result.preview === true)
    emit()
  }
  function back() {
    if (!current?.parent || closed) return
    if (next) next.view.pending = false
    next = null
    current = current.parent
    emit()
  }
  function reset() {
    invalidate()
    next = current = null
    signed = subscriptionActive = undefined
    rights = region = query = ''
    libraryKind = 'songs'
    searchKind = 'find'
    emit()
  }
  function close() {
    dropChoice()
    cancelCheck()
    pages.clear()
    closed = true
    next = null
    if (running) host.call('music.cancel').catch(()=>{})
  }
  function more() {
    if (current?.more) read()
  }
  function retry() {
    if (!current || current.pending || selection) return
    if (!current.rows.length && current.code === 'missing' && current.parent) {
      let base = current
      while (base.parent) base = base.parent
      return open(base.kind,base.term)
    }
    if (current.code !== 'ok') return read()
    read(false,false,true)
  }
  function start(snapshot, cached) {
    if (closed || current) return
    if (!snapshot || !fresh(snapshot) || snapshot.kind!=='songs' || !snapshot.rows.length || !snapshot.region) {
      if (!cached || !/^[0-9a-f]{32}$/.test(cached.tag) || !/^[a-z]{2}$/.test(cached.region) ||
          !Array.isArray(cached.rows) || !cached.rows.length || cached.rows.length>12 ||
          !cached.rows.every(r=>r?.type==='songs' && !('ref' in r) && r.title)) return open('songs','',true)
      current = page('songs')
      current.cached = cached
      current.rows = cached.rows
      read(true)
      return
    }
    region=snapshot.region
    rights='ok'
    signed=true
    current=snapshot
    save(current)
    emit()
  }
  return {start, open, more, enter, play, back, reset, retry, close, cancelChoice:()=>dropChoice(true)}
}
