// Runs only in the private playback process. No access to cookies, browser
// storage, account details, credentials, payment controls or raw media URLs.
// MusicKit manages authorization and playback. The host supplies one validated
// argument by value, never JavaScript, a URL, a selector or an API path.
(async function collection(request,continuation) {
  'use strict'
  if (location.origin !== 'https://music.apple.com' || !/^\/(?:[a-z]{2}\/)?library\/albums\/?$/.test(location.pathname))
    return {code: 'starting'}
  const kit = window.MusicKit?.getInstance?.()
  if (!kit?.api?.music || !/^[a-z]{2}$/.test(kit.storefrontId)) return {code: 'starting'}
  const region = kit.storefrontId
  const signed = kit.isAuthorized === true
  if (!signed && request.restoring) return {code: 'starting'}
  const state = code => ({code, signed, region})
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms))
  const limit = 12
  const {kind, term, offset, item} = request
  // Lifetime is the private player, not the desktop. The sign-in browser
  // never shares these maps. Keep covers and API objects inside MusicKit.
  if (collection.cache?.kit !== kit || collection.cache.region !== region ||
      collection.cache.signed !== signed) {
    collection.cache = {kit,region,signed,pages:new Map(),images:new Map(),
      small:new Map(),large:new Map(),media:new Map(),rated:new Map()}
  }
  const cache = collection.cache
  const access=cache.access
  const current = () => collection.cache===cache && kit.storefrontId===region &&
    (kit.isAuthorized===true)===signed
  const contentCurrent=()=>current() && access===cache.access
  function keep(map,key,value,count) {
    map.delete(key)
    map.set(key,value)
    while (map.size>count) map.delete(map.keys().next().value)
    return value
  }
  // This document belongs to the private audio player. The visible Tauri
  // view and the separate sign-in browser never run this function. Skip
  // duplicate layout without minimizing Chrome (that stalls media startup).
  if (signed && kind==='songs' && !offset && !cache.prepared) {
    const doc=window.document
    if (doc?.body && doc.head) {
      cache.prepared=true
      try {
        doc.body.style.contentVisibility='hidden'
        const hint=doc.createElement('link')
        hint.rel='preconnect'
        hint.crossOrigin='anonymous'
        hint.href='https://play.itunes.apple.com'
        doc.head.append(hint)
      } catch { /* neither rendering support nor a connection hint is required */ }
    }
  }
  const catalog = '/v1/catalog/' + region + '/'
  const library = '/v1/me/library/'
  const types = {find: 'songs', findAlbums: 'albums', findLists: 'playlists', mine: 'library-songs'}
  const names = {songs: 'song', albums: 'album', playlists: 'playlist', artists: 'artist'}
  const allowedId = id => typeof id === 'string' && /^[a-zA-Z0-9._-]{1,128}$/.test(id) && id !== '.' && id !== '..'
  const clean = (s, n) => typeof s === 'string' ? s.replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, ' ').trim().slice(0, n) : ''
  function classify(e) {
    const issue = [e?.errors, e?.data?.errors, e?.response?.data?.errors, e?.response?.errors,
      e?.response?.body?.errors, e?.error?.errors].find(Array.isArray)?.[0]
    const status = Number(issue?.status ?? e?.response?.status ?? e?.status ?? e?.statusCode)
    if (Number(issue?.code ?? e?.code) === 40015) return 'subscription'
    if (status === 429) return 'limited'
    if (status === 401 || status === 403) return signed ? 'denied' : 'login'
    if (status === 404) return 'missing'
    if (e?.name === 'NotAllowedError') return 'notAllowed'
    if (e?.name === 'NotSupportedError') return 'unsupported'
    return 'network'
  }
  async function read(path, query) {
    const res = await kit.api.music(path, query)
    if (res?.data?.errors?.length || res?.errors?.length) throw res
    if (!res?.data || !kit || access!==cache.access || kit.storefrontId !== region || (kit.isAuthorized === true) !== signed)
      throw Error('session')
    return res.data
  }
  // Authorization and an active subscription are different. Ask only after
  // Apple refuses a personal read. A missing field or slow reply says nothing
  // about the plan. Only the boolean may leave the playback process.
  async function denied() {
    const result = state('subscription')
    if (!signed || (!['songs','albums','artists','playlists','recent','history','mine'].includes(kind) &&
        !(kind === 'children' && item?.type?.startsWith('library-')))) return result
    let timer
    try {
      const active = await Promise.race([
        read('/v1/me/account', {meta:'subscription'}).then(r => r.meta?.subscription?.active),
        new Promise(resolve => { timer = setTimeout(resolve, 2600) }),
      ])
      if (typeof active === 'boolean') result.subscriptionActive = active
    } catch { /* keep the original refusal when metadata is unavailable */ }
    finally { clearTimeout(timer) }
    return result
  }
  function row(r) {
    const a = r?.attributes
    const type = r?.type
    const group = type?.replace(/^library-/, '')
    if (!a || !allowedId(r.id) || !Object.hasOwn(names, group) || !clean(a.name, 100)) return null
    const catalogId = a.playParams?.catalogId
    const hue = a.artwork?.bgColor
    return {
      id: r.id, type, title: clean(a.name, 110), subtitle: clean(a.artistName || a.curatorName, 100),
      duration: Math.max(0, Math.min(604800, Math.round(Number(a.durationInMillis || 0) / 1000))) || 0,
      catalogId: allowedId(catalogId) ? catalogId : '',
      color: /^[a-f0-9]{6}$/i.test(hue) ? hue : '',
      available: group !== 'songs' || !!a.playParams || !!a.previews?.length,
      image: a.artwork?.url
    }
  }
  // The renderer has no network. Decode only Apple's bounded artwork and
  // export a fresh JPEG, never the source URL, cookies or original bytes.
  function palette(ctx, size) {
    const sample = document.createElement('canvas')
    sample.width = sample.height = 12
    const small = sample.getContext('2d')
    small.drawImage(ctx.canvas, 0, 0, size, size, 0, 0, 12, 12)
    const data = small.getImageData(0,0,12,12).data
    const swatches = []
    for (let n=0; n<data.length; n+=4) {
      const rgb = Array.from(data.slice(n,n+3))
      const sat = Math.max(...rgb)-Math.min(...rgb)
      const light = (rgb[0]*3 + rgb[1]*6 + rgb[2]) / 10
      swatches.push({rgb, weight:sat - Math.abs(light-130)*.45})
    }
    const hues = []
    for (let i=0; i<3; i++) {
      swatches.sort((a,b)=>b.weight-a.weight)
      const pick = swatches.shift().rgb
      hues.push(pick.map(v=>v.toString(16).padStart(2,'0')).join(''))
      for (const s of swatches) {
        const distance = s.rgb.reduce((sum,v,n)=>sum+Math.abs(v-pick[n]),0)
        s.weight -= Math.max(0, 220-distance)
      }
    }
    return hues
  }

  async function artwork(r, large=false, tile=false, ahead=false) {
    const template = r.image
    delete r.image
    if (typeof template !== 'string' || template.length > 1200) return
    // Shared albums often appear on all twelve rows. Share both a pending
    // decode and the completed, bounded JPEG. Never cache transient failures.
    const pool = large ? cache.large : cache.small
    const key = large ? 'jacket' : 'cover'
    // A previously visited song may share its album's template. Keep the
    // larger tile distinct, within the same bounded thumbnail cache.
    const id = tile ? 'tile:'+template : template
    const task = keep(pool,id,pool.get(id) || decode(template,large,tile,ahead),large ? 6 : 144)
    const data = await task
    if (!data[key] && pool.get(id)===task) pool.delete(id)
    if (contentCurrent()) Object.assign(r,data)
  }
  async function decode(template,large,tile,ahead) {
    const data = {}
    await renderCover(data,template,large,tile,ahead)
    return data
  }
  async function renderCover(r,template,large,tile,ahead) {
    try {
      const width = large ? '640' : tile ? '224' : '112'
      const url = new URL(template.replaceAll('{w}',width).replaceAll('{h}',width).replaceAll('{f}','jpg'))
      const format = large ? /\/640x640[a-z]*\.(jpg|jpeg|png|webp)$/i :
        tile ? /\/224x224[a-z]*\.(jpg|jpeg|png|webp)$/i : /\/112x112[a-z]*\.(jpg|jpeg|png|webp)$/i
      if (url.protocol !== 'https:' || url.username || url.password || url.port || url.search || url.hash ||
          !/^[a-z0-9-]+\.mzstatic\.com$/i.test(url.hostname) ||
          !url.pathname.startsWith('/image/thumb/') || !format.test(url.pathname)) return
      const maxBytes = large ? 1048576 : 131072
      // Keep a transient image failure separate from a missing cover. The
      // player can try once more *after* requesting the lyrics.
      let result
      try {
        result = await fetch(url.href, {credentials:'omit', redirect:'error',
          referrerPolicy:'no-referrer', priority:large && !ahead ? 'auto' : 'low',
          signal:AbortSignal.timeout(large ? 6200 : 1500)})
      } catch {
        if (large) r.retryJacket = true
        return
      }
      if (large && (result.status===408 || result.status>=500)) r.retryJacket = true
      if (!result.ok || !/^image\/(jpeg|png|webp)\b/i.test(result.headers.get('content-type') || '') ||
          Number(result.headers.get('content-length')) > maxBytes) return
      const blob = await result.blob()
      if (blob.size > maxBytes) return
      const size = large ? 640 : tile ? 208 : 96
      const cover = await createImageBitmap(blob, {resizeWidth:size, resizeHeight:size})
      try {
        const canvas = document.createElement('canvas')
        const ctx = canvas.getContext('2d', {alpha:false})
        for (const side of large ? [size,480,352] : tile ? [size,144,96] : [size]) {
          canvas.width = canvas.height = side
          ctx.imageSmoothingQuality = 'high'
          ctx.drawImage(cover, 0, 0, side, side)
          for (const quality of large ? [.9,.77,.62] : [.78,.64]) {
            const jpeg = canvas.toDataURL('image/jpeg',quality)
            if (jpeg.length >= (large ? 96000 : tile ? 14980 : 6480)) continue
            r[large ? 'jacket' : 'cover'] = jpeg
            if (large) r.tones = palette(ctx,side)
            return
          }
        }
      } finally { cover.close() }
    } catch { /* metadata remains usable offline or without artwork */ }
  }

  // TTML clock values are offsets in the song, not wall time. Untimed
  // transcripts stay readable without inventing a line-by-line schedule.
  function milliseconds(raw) {
    if (!raw) return -1
    // Apple mixes bare decimal seconds below one minute with MM:SS.mmm
    // in the very same track.
    const unit = /^(\d+(?:\.\d+)?)(ms|s|m|h)?$/.exec(raw)
    const clock = /^(?:(\d+):)?(\d+):([0-5]?\d(?:\.\d+)?)$/.exec(raw)
    const n = unit ? Number(unit[1]) * ({ms:1,s:1000,m:60000,h:3600000})[unit[2] || 's'] :
      clock ? ((Number(clock[1] || 0)*60+Number(clock[2]))*60+Number(clock[3]))*1000 : -1
    return n >= 0 && n <= 604800000 ? Math.round(n) : -1
  }
  async function transcript(xml,valid) {
    if (typeof xml !== 'string' || !xml.length || /<!DOCTYPE|<!ENTITY/i.test(xml)) return
    const doc = new DOMParser().parseFromString(xml,'application/xml')
    if (doc.documentElement.localName !== 'tt' || doc.getElementsByTagNameNS('*','parsererror').length) return
    const body = doc.getElementsByTagNameNS('*','body')[0]
    if (!body) return
    const paragraphs = body.getElementsByTagNameNS('*','p')
    let processed=0
    const lines = []
    for (const p of paragraphs) {
      if (++processed%128===0) {
        await new Promise(done=>setTimeout(done,0))
        if (!valid()) return
      }
      const value = p.textContent.replace(/[\p{Cc}\p{Cf}\p{Z}]+/gu,' ').trim()
      if (!value) continue
      const start = p.getAttribute('begin') || p.querySelector('[begin]')?.getAttribute('begin')
      const ms = milliseconds(start)
      // Split exceptional paragraphs without cutting a surrogate pair.
      for (const part of value.match(/.{1,2048}/gu) || []) {
        if (part.trim()) lines.push([ms,part.trim()])
      }
    }
    if (!lines.length) return
    if (lines.some(([ms])=>ms>=0)) {
      let last = 0
      for (const line of lines) {
        if (line[0]<0) line[0] = last
        else last = line[0]
      }
      lines.sort((a,b)=>a[0]-b[0])
    }
    return lines
  }

  function lyricId(media) {
    const params=media?.attributes?.playParams
    return [params?.catalogId,params?.id,media?.id].map(String).find(s=>/^\d{1,20}$/.test(s))
  }
  // The selected MusicKit queue is the sole owner of the audio timeline.
  // Hint only the active element. Never open another stream or move the
  // playhead. Warm one accepted successor once the current song is buffered.
  function prepareNext(source,time,duration) {
    if (!signed || !contentCurrent() || source.paused || source.seeking || !kit.isPlaying ||
        !Number.isFinite(time) || !Number.isFinite(duration) || duration<=32 || time<1 ||
        time>duration-15 || cache.write || cache.skip ||
        kit.shuffleMode || kit.repeatMode || window.navigator?.connection?.saveData) return
    const queue=kit.queue, slot=queue?.position
    if (!Number.isSafeInteger(slot) || slot<0 || !kit.nowPlayingItem?.id ||
        queue.items?.[slot]?.id!==kit.nowPlayingItem.id) return
    const next=queue.items[slot+1]
    const playable=queue.nextPlayableItem
    if (!next?.id || (playable && playable.id!==next.id)) return
    const ranges=source.buffered
    for (let i=0; i<ranges?.length; i++) {
      const ahead=ranges.end(i)-source.currentTime
      if (!(ranges.start(i)<=source.currentTime && ahead>=4)) continue
      if (source.preload==='metadata' || source.preload==='none') source.preload='auto'
      const image=next.attributes?.artwork?.url
      // A full initial buffer can afford to prepare for a quick skip.
      if ((time>=4 || ahead>=16) && typeof image==='string' && image && image.length<=1200 &&
          !cache.warming && cache.lastWarm!==next.id && !cache.large.has(image)) {
        cache.lastWarm=next.id
        cache.warming=true
        const release=()=>{cache.warming=false}
        artwork({image},true,false,true).then(release,release)
      }
      // Give the current track priority. Never issue a speculative read for
      // the same slot twice or allow a late result to replace current lyrics.
      const id=lyricId(next)
      if ((time>=8 || (time>=3 && ahead>=16)) && id && next.attributes?.hasLyrics!==false &&
          !cache.readingAhead && ahead>=8 && (cache.ahead?.item!==next.id || cache.ahead.id!==id)) {
        const entry=cache.ahead={item:next.id,id}
        const valid=()=>contentCurrent() && cache.ahead===entry && !kit.shuffleMode &&
          !kit.repeatMode && kit.queue?.items?.[slot+1]?.id===entry.item &&
          (kit.queue.position===slot || kit.queue.position===slot+1)
        cache.readingAhead=true
        read(catalog+'songs/'+id+'/lyrics',{})
          .then(result=>valid() && transcript(result.data?.[0]?.attributes?.ttml,valid))
          .then(parsed=>{if (parsed && valid()) entry.parsed=parsed})
          .catch(()=>{}).finally(()=>{cache.readingAhead=false})
      }
      break
    }
  }

  // Publish MusicKit's playback clock to MPRIS without replacing transport
  // handlers. Never substitute the full catalogue length for a finite clip.
  function syncPosition() {
    const session = window.navigator?.mediaSession
    const doc = window.document
    if (!session?.setPositionState || !doc) return
    if (collection.clock?.cache === cache) return collection.clock.start()
    collection.clock?.close()
    const controller = new AbortController()
    let source, sent
    function clear() {
      if (sent) {
        sent = null
        try { session.setPositionState() } catch {}
      }
    }
    function publish(force) {
      try {
        if (!source || source.ended || !kit.nowPlayingItem) return clear()
        // Even a finite song whose clock Chrome owns can drain a queue.
        if (!source.paused) extend()
        // MusicKit can append the next song to the same MSE timeline.
        // On X08C the element read 186 s when track two was already at 2 s.
        // Use the player's track clock, never infer it from catalog lengths.
        const local = kit.currentPlaybackTime
        const time = Number.isFinite(local) ? local : source.currentTime
        const rate = source.playbackRate
        const length = source.duration
        const duration = kit.currentPlaybackDuration
        try { prepareNext(source,time,duration) } catch { /* preparation never blocks a clock */ }
        // On the last MSE fragment Chrome can switch from infinity to a
        // fractional duration. Handing the clock back then drops a second
        // in MPRIS and looks like a different song. Keep the original clock
        // only for this same source and item. Never extend finite previews.
        const item = kit.nowPlayingItem.id
        const joined = kit.queue?.position > 0 && duration > 32 && length > duration + 1 &&
          Number.isFinite(local) && source.currentTime > local + 1
        if (!joined && Number.isFinite(length) && length > 0 &&
            !(sent && sent.source === source && item && sent.item === item &&
              length > 32 && duration === sent.duration && Math.abs(length-duration) < 1)) return clear()
        if (!Number.isFinite(duration) || duration <= 0 || duration >= 604800 ||
            !Number.isFinite(time) || time < 0 || time > duration + 1 ||
            !Number.isFinite(rate) || rate <= 0) return clear()
        const position = Math.min(time, duration)
        const now = performance.now()
        if (!force && sent && source === sent.source && item === sent.item &&
            duration === sent.duration && rate === sent.rate) {
          const elapsed = (now - sent.now) / 1000
          const expected = sent.position + (sent.paused ? 0 : elapsed * rate)
          if (elapsed < 8 && Math.abs(position - expected) < .55) return
        }
        session.setPositionState({duration, position, playbackRate:rate})
        sent = {source, item, duration, position, rate, now, paused:source.paused}
      } catch { clear() }
    }
    function onMedia(event) {
      const el = event.target
      if (!['AUDIO','VIDEO'].includes(el?.tagName)) return
      if (event.type === 'playing' && !el.paused) source = el
      if (el !== source) return
      if (event.type === 'ended' || event.type === 'emptied') {
        source = null
        clear()
      } else publish(event.type !== 'timeupdate')
    }
    function start() {
      source = Array.from(doc.querySelectorAll('audio,video')).find(el => !el.paused && !el.ended)
      publish(true)
    }
    function close() {
      controller.abort()
      clear()
      delete collection.clock
    }
    for (const type of ['playing','pause','timeupdate','seeked','durationchange','ratechange','ended','emptied'])
      doc.addEventListener(type, onMedia, {capture:true,signal:controller.signal})
    window.addEventListener('pagehide',close,{once:true,signal:controller.signal})
    collection.clock = {cache,start,close}
    start()
  }

  const playableID = song => song?.catalogId || song?.id
  function isSong(media,song) {
    if (!song || !media) return false
    const params=media.attributes?.playParams
    if (song.catalogId && params?.catalogId && String(params.catalogId)!==song.catalogId) return false
    if (media.id) return [song.id,playableID(song)].includes(String(media.id))
    return [params?.id,params?.catalogId]
      .some(v=>v!=null && [song.id,playableID(song)].includes(String(v)))
  }
  function atSong(slot,song) {
    const q=kit.queue
    return current() && q?.position===slot && isSong(q.items?.[slot],song) && isSong(kit.nowPlayingItem,song)
  }
  function select() {
    cache.selection?.abort()
    return cache.selection=new AbortController()
  }
  // The plan is detached during a tap. Keep the write barrier on the
  // player so a third tap cannot overtake a still-running SDK mutation.
  function writing(pending) {
    const write=cache.write=Promise.resolve(pending)
    const release=()=>{if (cache.write===write) cache.write=null}
    write.then(release,release)
    return write
  }
  function pendingSkip() {
    const skip=cache.skip
    return skip && skip.position===kit.queue?.position && skip.id===kit.nowPlayingItem?.id && skip.done
  }
  async function drainWrites(selection) {
    // A hung SDK operation must not execute this tap after the host timed out.
    let timer,expired=false
    const timeout=new Promise(resolve=>{
      timer=setTimeout(()=>{expired=true;resolve()},8000)
    })
    try {
      while (!expired && current() && cache.selection===selection) {
        if (cache.write) await Promise.race([cache.write.catch(()=>{}),timeout])
        else {
          const skip=pendingSkip()
          if (!skip) break
          // Once the origin changes, an SDK acknowledgement need not delay a tap.
          await Promise.race([skip,wait(80)])
        }
      }
      return !expired
    } finally { clearTimeout(timer) }
  }
  // The shelf sends the cursor AFTER the tapped batch. Anchor at that
  // boundary, not the first occurrence of an ID. Retain only recent IDs.
  const familyOf = s => JSON.stringify([s.kind,s.term,s.item?.type,s.item?.id])
  function rememberBatch(plan,start,songs) {
    if (!plan.batches) return
    plan.batches.push({start,more:plan.next?.offset,songs:songs.map(({id,type,catalogId})=>({id,type,catalogId}))})
    if (plan.batches.length>16) plan.batches.shift()
  }
  function reusableSlot(plan,source,songs) {
    const q=kit.queue
    if (!source || !plan?.batches || plan.family!==familyOf(source) ||
        plan.loading || plan.work || plan.stalled || plan.following.length ||
        kit.shuffleMode || kit.repeatMode || typeof kit.changeToMediaAtIndex!=='function' ||
        !Number.isSafeInteger(q?.position) || q.position<0) return -1
    const playing=plan.batches.find(b=>q.position>=b.start && q.position<b.start+b.songs.length)
    if (!playing || !atSong(q.position,playing.songs[q.position-playing.start])) return -1
    const index=plan.batches.findIndex(b=>b.more===source.offset)
    if (index<0) return -1
    const batch=plan.batches[index], from=batch.songs.length-songs.length
    if (from<0 || songs.some((s,i)=>{
      const expected=batch.songs[from+i]
      return s.type!==expected.type || s.id!==expected.id || playableID(s)!==playableID(expected)
    })) return -1
    // A previous tap may already have extended past this page. Validate
    // every subsequent slot, including duplicates, before keeping its cursor.
    const slot=batch.start+from
    let end=batch.start
    for (const b of plan.batches.slice(index)) {
      if (b.start!==end || !b.songs.every((s,i)=>isSong(q.items[end+i],s))) return -1
      end+=b.songs.length
    }
    return end===q.items.length ? slot : -1
  }

  // Both play() and changeToMediaAtIndex() can settle after sound starts.
  // Race only a fresh playing event followed by two advancing clocks.
  async function confirmStart(slot,selection,start) {
    const doc=window.document
    if (selection.signal.aborted || !doc?.addEventListener || !doc.querySelectorAll) return start()
    const options={capture:true,signal:selection.signal}
    let source,position,time,confirm,epoch=0
    const started=new Promise(resolve=>{confirm=resolve})
    function reset() {
      epoch++
      source=position=time=undefined
    }
    function observe(event) {
      const el=event.target
      if (event.isTrusted!==true || !['AUDIO','VIDEO'].includes(el?.tagName)) return
      if (event.type==='playing') reset()
      else if (el!==source) return
      if (!['playing','timeupdate'].includes(event.type) || el.paused || el.ended || el.seeking ||
          !kit.isPlaying || !atSong(slot,item)) return reset()
      const active=Array.from(doc.querySelectorAll('audio,video')).filter(v=>!v.paused && !v.ended)
      if (active.length!==1 || active[0]!==el) return reset()
      const t=kit.currentPlaybackTime, d=kit.currentPlaybackDuration
      if (!Number.isFinite(t) || t<0 || !Number.isFinite(d) || t>=d || !Number.isFinite(el.currentTime) ||
          t<time || el.currentTime<position) return reset()
      // Metadata can switch while the previous song's clock is still live.
      // Ambiguous starts (including seeks) must wait for the SDK.
      if (item.duration>0 && Math.abs(d-item.duration)>2 && !(d<=32 && item.duration>d+3)) return reset()
      if (event.type==='playing') {
        if (t>2) return reset()
        source=el
      } else if (t>time && el.currentTime>position) {
        const observed=epoch
        Promise.resolve().then(()=>{
          if (observed===epoch && !selection.signal.aborted && !el.paused && !el.ended &&
              !el.seeking && kit.isPlaying && atSong(slot,item)) confirm()
        })
      }
      time=t
      position=el.currentTime
    }
    try {
      for (const type of ['playing','timeupdate','pause','ended','emptied','seeking','waiting'])
        doc.addEventListener(type,observe,options)
    } catch {
      selection.abort()
      return start()
    }
    try { await Promise.race([start(),started]) }
    finally { selection.abort() }
  }
  function changeTrack(slot,selection,plan) {
    const change=()=>kit.changeToMediaAtIndex(slot)
    const pending=isSong(kit.nowPlayingItem,item) ? change() : confirmStart(slot,selection,change)
    preparePage(plan,slot)
    return writing(pending)
  }
  // On this player setQueue applies the listener's content restriction.
  // Both forms of playLater accepted the filtered tracks and then stopped
  // at a blank item. Learn from real queue membership, never from location
  // or the account, and never change the user's MusicKit preferences.
  const rated = song => cache.rated.get(song.type+'/'+song.id)===true
  // Unknown permission: leave explicit tracks selectable through setQueue,
  // but never send them (or an evicted rating) to either playLater form.
  const appendable = song => cache.ratedAccepted===true || cache.rated.get(song.type+'/'+song.id)===false
  function acceptedBatch(songs,items) {
    if (!items?.length || !isSong(items[0],songs[0])) return null
    const matches = records => items.length===records.length &&
      records.every((s,i)=>isSong(items[i],s))
    if (matches(songs)) {
      if (songs.some((s,i)=>rated(s) && (items[i].attributes?.contentRating==='explicit' ||
          cache.media.get(s.type+'/'+s.id)?.attributes?.contentRating==='explicit'))) cache.ratedAccepted=true
      return songs
    }
    const allowed=songs.filter(s=>!rated(s))
    if (allowed.length<songs.length && matches(allowed)) {
      cache.ratedAccepted=false
      return allowed
    }
    return null
  }
  function storedItems(songs) {
    const Item = window.MusicKit.MediaItem
    if (typeof Item!=='function') return null
    try {
      const items = songs.map(s=>{
        const raw = cache.media.get(s.type+'/'+s.id)
        return raw && new Item(raw)
      })
      return items.every((v,i)=>isSong(v,songs[i])) ? items : null
    } catch { return null }
  }
  function expose(rows) {
    for (const r of rows) {
      const id = r.type+'/'+r.id
      if (typeof r.image==='string' && r.image.length<=1200) {
        keep(cache.images,id,r.image,2048)
        r.hasCover=true
      } else cache.images.delete(id)
      delete r.image
    }
    return rows
  }
  function queueView() {
    const q=kit.queue, total=q?.items?.length, position=q?.position
    if (!Number.isSafeInteger(position) || position<0 || position>=total) return state('missing')
    const start = offset ?? position
    const end = Math.min(start+limit,total)
    const rows=[]
    for (let slot=start;slot<end;slot++) {
      const entry=q.items[slot]
      const pair = entry?.attributes?.playParams
      const id = entry?.id || pair?.id
      if (!id) continue
      const r = row({id:String(id),type:String(id).startsWith('i.')?'library-songs':'songs',
        attributes:entry.attributes})
      if (r) rows.push({...r,slot,available:true})
    }
    const plan = cache.plan
    return {...state('ok'),rows:expose(rows),more:end<total?end:0,position,total,
      extending:!!(plan?.loading || plan?.work),stalled:!!plan?.stalled,
      shuffle:kit.shuffleMode,repeat:kit.repeatMode}
  }
  // Web MusicKit owns audio buffering. Overlap only the next metadata page
  // with an explicit playback command. extend() alone may write to the queue.
  function preparePage(plan,slot) {
    if (!plan?.next || plan.read || plan.loading || plan.stalled || plan.following.length ||
        performance.now()<plan.retry || !kit.queue?.items?.[slot] ||
        kit.queue.items.length-slot>4 || !current()) return
    plan.read=collection(plan.next,true)
  }
  // The SDK can replace the queue while a metadata request is in flight.
  // Compare committed slots, including duplicates, before each write.
  function matchesTail(plan) {
    const {start,songs}=plan.tail
    const q=kit.queue
    return q?.items?.length===start+songs.length && Number.isSafeInteger(q.position) &&
      !!q.items[q.position] && (kit.shuffleMode || songs.every((s,i)=>isSong(q.items[start+i],s)))
  }
  // Fill at most one batch at a time inside the player, including while the
  // clock is on screen. Only explicitly selected contexts can keep playing.
  function extend() {
    const plan=cache.plan
    const q=kit.queue
    if (plan?.loading) return plan.task
    if (!plan || !current() || cache.write || plan.stalled || !kit.isPlaying ||
        !Number.isSafeInteger(q?.position) || !q.items?.[q.position] || q.items.length-q.position>4 ||
        (!plan.next && !plan.following.length) || performance.now()<plan.retry) return
    plan.loading=true
    return plan.task=(async()=>{
      try {
        while (!plan.following.length) {
          const source=plan.next
          plan.read ??= collection(source,true)
          const result=await plan.read
          if (plan!==cache.plan || !current()) return
          plan.read=null
          if (result.code!=='ok') {
            if (['limited','network','timeout'].includes(result.code) && ++plan.failures<=2)
              plan.retry=performance.now()+plan.failures*4500
            else plan.stalled=true
            return
          }
          plan.failures=0
          const next=result.more>source.offset ? {...source,offset:result.more} : null
          plan.following=result.rows.filter(s=>s.available && ['library-songs','songs'].includes(s.type) && appendable(s))
          if (!plan.following.length) {
            // A filtered page is not a failed read. Bound each burst and
            // let the next playback tick continue at the advanced cursor.
            plan.next=next
            if (!next || !kit.isPlaying) return
            if (++plan.empty>=4) {
              plan.empty=0
              plan.retry=performance.now()+1500
              return
            }
            continue
          }
          plan.empty=0
          plan.batch={start:kit.queue.items.length,songs:plan.following,next}
        }
        // Advance only over a proven prefix, including repeated recordings.
        // A rejected, reordered or ambiguous write must not be replayed.
        while (plan.following.length) {
          if (cache.plan!==plan || !current() || !kit.isPlaying || cache.write) return
          const pending=plan.following
          const before=kit.queue.items.length
          if (!matchesTail(plan) || !pending.every(appendable) ||
              (plan.batch && before!==plan.batch.start+plan.batch.songs.length-pending.length)) {
            plan.stalled=true
            return
          }
          const items=storedItems(pending)
          plan.work=writing(kit.playLater(items ? {items} : {songs:pending.map(playableID)}))
          await plan.work
          if (cache.plan!==plan || !current()) return
          const queue=kit.queue.items
          const added=queue.length-before
          if (added<=0 || added>pending.length ||
              !pending.slice(0,added).every((s,i)=>isSong(queue[before+i],s))) {
            plan.stalled=true
            return
          }
          plan.tail={start:before,songs:pending.slice(0,added)}
          plan.following=pending.slice(added)
        }
        if (plan.batch) {
          const {start,songs,next}=plan.batch
          plan.next=next
          rememberBatch(plan,start,songs)
          plan.batch=null
        }
      } catch { plan.stalled=true }
      finally { plan.loading=false; plan.work=null; plan.task=null }
    })()
  }

  function currentSong() {
    const now = kit.nowPlayingItem
    const title = s => clean(s, 240).replace(/\s+/g,' ')
    const length = kit.currentPlaybackDuration
    if (!now || !title(request.title) || title(now.attributes?.name) !== title(request.title) ||
        !Number.isFinite(length) || !Number.isFinite(request.duration) ||
        request.duration <= 0 || Math.abs(length - request.duration) > 2) return null
    return now
  }

  if (kind==='thumbs') {
    if (!Array.isArray(request.items) || request.items.length>6) return state('missing')
    const covers = await Promise.all(request.items.map(async entry => {
      const result = {image:cache.images.get(entry.type+'/'+entry.id)}
      await artwork(result,false,/^(?:library-)?(?:albums|artists|playlists)$/.test(entry.type))
      return result.cover || ''
    }))
    return contentCurrent() ? {...state('ok'),covers} : state('missing')
  }

  if (kind === 'artwork' || kind === 'lyrics') {
    const now = currentSong()
    if (!now) return state('missing')
    const a = now.attributes
    const id = lyricId(now)
    const stillPlaying = () => contentCurrent() && !!now.id && currentSong()?.id === now.id
    try {
      if (kind === 'artwork') {
        const result = {...state('ok'),album:clean(a.albumName,110),image:a.artwork?.url}
        if (typeof a.hasLyrics === 'boolean') result.hasLyrics = a.hasLyrics
        await artwork(result,true)
        return stillPlaying() ? result : state('missing')
      }
      if (!signed) return state('login')
      if (!id) return state('unavailable')
      const key = id+'/'+request.generation
      if (offset && cache.lyrics?.key!==key) return state('missing')
      if (!offset) {
        const ahead=cache.ahead
        let parsed=ahead?.id===id && ahead.item===now.id && ahead.parsed
        if (!parsed) {
          const result = await read(catalog+'songs/'+id+'/lyrics',{})
          if (!stillPlaying()) return state('missing')
          parsed = await transcript(result.data?.[0]?.attributes?.ttml,stillPlaying)
        }
        if (!stillPlaying()) return state('missing')
        if (!parsed) return state('unavailable')
        cache.lyrics = {key,parsed}
      }
      const {parsed} = cache.lyrics
      const lines = []
      let size = 0, i = offset || 0
      while (i<parsed.length && size<24000 && lines.length<192) {
        const line = parsed[i++]
        size += 32 + 4*line[1].length
        lines.push(line)
      }
      return {...state('ok'),lines,...(i<parsed.length ? {more:i} : {})}
    } catch (e) { return state(classify(e)) }
  }

  // MPRIS can acknowledge a seek on a segmented stream without moving its
  // playhead. Let the owning MusicKit instance load the requested segment.
  // Never toggle twice or replay a command on a replacement song.
  if (kind === 'transport') {
    if (!currentSong() || !!kit.isPlaying !== request.playing) return state('missing')
    const {action, value} = request
    const skipping=action==='next' || action==='previous'
    // A second command for the same still-pending origin must not skip twice.
    if (skipping && pendingSkip()) return state('missing')
    // Physical controls can arrive while the host is still awaiting a tap.
    // Transfer its continuation, but never let its late reply undo a skip or pause.
    if (action==='toggle' || skipping) {
      if (!cache.plan && cache.selection?.plan) cache.plan=cache.selection.plan
      select()
    }
    const intent=cache.selection
    const origin=skipping && {position:kit.queue?.position,id:kit.nowPlayingItem.id}
    let pending
    try {
      if (action === 'seek' && Number.isFinite(value) && value >= 0 && value <= 1) {
        pending = kit.seekToTime(Math.min(kit.currentPlaybackDuration - .05, value * kit.currentPlaybackDuration))
      } else if (action === 'toggle') pending = kit.isPlaying ? kit.pause() : kit.play()
      else if (action === 'previous') pending = kit.skipToPreviousItem()
      else if (action === 'next') {
        const next=kit.queue?.position+1
        if (next===kit.queue?.items?.length && !kit.shuffleMode && !kit.repeatMode && kit.isPlaying) {
          const plan=cache.plan
          if (plan && (plan.next || plan.following.length)) {
            const filling=extend()
            if (filling) await Promise.race([filling,wait(750)])
            if (!current() || intent!==cache.selection || plan!==cache.plan || !kit.isPlaying ||
                !currentSong() || kit.queue?.position!==next-1 || !kit.queue.items?.[next]) return state('missing')
          }
        }
        pending = kit.skipToNextItem()
        if (!kit.shuffleMode) preparePage(cache.plan,next)
      } else return state('unsupported')
      if (skipping) {
        cache.skip=origin
        const clear=()=>{if (cache.skip===origin) cache.skip=null}
        origin.done=Promise.resolve(pending).then(clear,clear)
      }
      // A cold fragment can arrive well after the command deadline. Only
      // subsequent media clock events confirm that playback reached it.
      await Promise.race([pending, wait(720)])
      if (!current() || intent!==cache.selection) return state('missing')
      if (kit.isPlaying && (skipping || action==='toggle')) {
        try { syncPosition() } catch {}
        extend()
      }
      return state('ok')
    } catch { return state(current() && intent===cache.selection ? 'unsupported' : 'missing') }
  }

  if (kind==='queue' || kind==='mode' || kind==='jump') {
    if (!currentSong() || !current()) return state('missing')
    if (kind==='queue') return queueView()
    if (kind==='mode') {
      const {key,value}=request
      try {
        if (key==='shuffle' && [0,1].includes(value) && [0,1].includes(kit.shuffleMode)) kit.shuffleMode=value
        else if (key==='repeat' && [0,1,2].includes(value) && [0,1,2].includes(kit.repeatMode)) kit.repeatMode=value
        else return state('unsupported')
        if (kit[key+'Mode']!==value) return state('unsupported')
        return queueView()
      } catch { return state('unsupported') }
    }
    const {slot} = request
    if (!Number.isSafeInteger(slot) || slot<0 || !isSong(kit.queue?.items?.[slot],item)) return state('missing')
    const selection=select()
    try {
      if ((cache.write || pendingSkip()) && !await drainWrites(selection)) return state('limited')
      if (cache.selection!==selection || !current() || !currentSong() || !isSong(kit.queue?.items?.[slot],item))
        return state('missing')
      await changeTrack(slot,selection,cache.plan)
      if (cache.selection!==selection || !atSong(slot,item)) return state('missing')
      if (!kit.isPlaying) await kit.play()
      if (cache.selection!==selection || !kit.isPlaying || !atSong(slot,item)) return state('unavailable')
      try { syncPosition() } catch {}
      extend()
      const d=kit.currentPlaybackDuration
      return {...state('ok'),preview:d>0 && d<=32 && item.duration>d+3}
    } catch { return state(cache.selection===selection ? 'playback' : 'missing') }
  }

  if (kind === 'play' || kind === 'all') {
    if (!item || !allowedId(item.id)) return state('missing')
    const group = item.type.replace(/^library-/, '')
    const field = names[group]
    if ((kind === 'play' && field !== 'song') || (kind === 'all' && !['album','playlist'].includes(field)))
      return state('missing')
    if (item.type.startsWith('library-') && !signed) return state('login')
    const single = field === 'song'
    // A known refusal must leave the current queue and its continuation intact.
    if (single && cache.ratedAccepted===false && rated(item)) return state('unavailable')
    const id = item.catalogId || item.id
    const match = media => isSong(media,item)
    const following = single ? (request.following || []).filter(s=>
      ['songs','library-songs'].includes(s.type) && allowedId(playableID(s)) &&
      (signed || !s.type.startsWith('library-'))) : []
    let songs=[item,...following]
    if (cache.ratedAccepted===false) songs=[item,...following.filter(appendable)]
    const selection=select()
    const selected=()=>current() && cache.selection===selection
    const replay=single && match(kit.nowPlayingItem)
    // A pending page read owns no queue slots. Detach the old extension,
    // sharing only its metadata promise if the same queue is verified again.
    const prior=cache.plan
    const old=prior?.loading && prior.read && !prior.work ? {...prior,loading:false,task:null} : prior
    cache.plan = null
    if ((cache.write || pendingSkip()) && !await drainWrites(selection)) {
      if (selected() && !prior?.work) cache.plan=prior
      return state('limited')
    }
    if (!selected()) return state('missing')
    let changed = false
    try {
      let slot=single ? reusableSlot(old,request.source,songs) : -1
      if (slot===kit.queue?.position) slot=-1 // Re-selecting the current song starts it over.
      if (slot>=0) {
        selection.plan=old
        try {
          await changeTrack(slot,selection,old)
          changed = true
          if (kit.queue?.position!==slot || reusableSlot(old,request.source,songs)!==slot) slot=-1
        } catch { slot=-1 }
        if (!selected()) return state('missing')
      }
      let plan=old
      if (slot<0) {
        selection.plan=null
        // The library already returned the full resources. MusicKit.MediaItem
        // accepts them without a second catalogue lookup on each tap.
        let local = single && storedItems(songs)
        // An evicted or malformed later resource must not force a fresh
        // catalogue lookup for a perfectly usable tapped MediaItem.
        if (!local && single && songs.length>1) local=storedItems([item])
        const targetOnly=local?.length===1 && songs.length>1
        // A new rated setQueue must prove acceptance again, even if it
        // rejects or returns an ambiguous result before the ID fallback.
        if (cache.ratedAccepted===true && single && (local && !targetOnly ? songs.some(rated) : rated(item)))
          delete cache.ratedAccepted
        if (local) {
          try {
            await writing(kit.setQueue({items:local}))
            changed = true
            if (!selected()) return state('missing')
            const accepted=acceptedBatch(targetOnly ? [item] : songs,kit.queue?.items)
            if (accepted) songs=accepted
            else if (rated(item) && !match(kit.queue?.items?.[0])) {
              // A filtered first slot must not start a different recording.
              return state('unavailable')
            } else local=null
          } catch { local=null }
          if (!selected()) return state('missing')
        }
        if (!local) {
          await writing(kit.setQueue({[field]: id}))
          changed = true
          if (!selected()) return state('missing')
          if (single) acceptedBatch([item],kit.queue?.items)
        }
        if (!kit.queue?.items?.length || (single && !match(kit.queue.items[0]))) return state('unavailable')
        plan=null
        if (single && (following.length || request.source)) {
          plan={following:local && !targetOnly ? [] : following.filter(appendable),next:request.source,failures:0,empty:0,retry:0}
          plan.tail={start:0,songs:local ? songs : [item]}
          if (request.source) {
            plan.family=familyOf(request.source)
            plan.batches=[]
            rememberBatch(plan,0,local && !targetOnly ? songs : [item,...plan.following])
          }
        }
      }
      const target=slot<0 ? 0 : slot
      selection.plan=plan
      if (slot<0 || !kit.isPlaying) {
        const pending=single && !replay ? confirmStart(target,selection,()=>kit.play()) : kit.play()
        preparePage(plan,target)
        await pending
      }
      for (let i=0; i<28 && selected() && !kit.isPlaying; i++) await wait(125)
      if (!selected()) return state('missing')
      const verified=!single || (slot<0 && kit.queue?.position==null ? match(kit.nowPlayingItem) : atSong(target,item))
      if (!kit.isPlaying || !verified) {
        await kit.pause()
        return state('unavailable')
      }
      try { syncPosition() } catch { /* a missing media clock must not cancel playback */ }
      if (plan) {
        cache.plan=plan
        extend()
      }
      const duration = Number(kit.currentPlaybackDuration || 0)
      return {...state('ok'), preview: single && duration > 0 && duration <= 32 && item.duration > duration + 3}
    } catch (e) {
      if (!selected()) return state('missing')
      if (changed) { try { await kit.pause() } catch {} }
      const code = classify(e)
      return state(code === 'network' ? 'playback' : code)
    } finally { selection.plan=null }
  }

  try {
    const query = {limit, offset}
    const family = familyOf(request)
    const key = family + '/' + offset
    if (request.refresh) {
      if (cache.plan?.family===family) cache.plan.batches=null
      for (const [id,entry] of cache.pages)
        if (entry.family===family) cache.pages.delete(id)
    }
    const cached = cache.pages.get(key)
    if (cached && performance.now()-cached.at < (kind==='history' ? 15000 : 600000)) {
      keep(cache.pages,key,cached,48)
      return cached.value
    }
    let page
    if (Object.hasOwn(types, kind)) {
      if (kind === 'mine' && !signed) return state('login')
      const type = types[kind]
      const data = await read((kind === 'mine' ? library : catalog) + 'search', {...query, types: type, term})
      if (!data.results) return state('network')
      page = data.results[type] ?? {data: []}
    } else if (kind === 'charts') {
      page = (await read(catalog + 'charts', {...query, types: 'songs'})).results?.songs?.[0]
    } else if (kind === 'children') {
      if (!item || !allowedId(item.id)) return state('missing')
      const mine = item.type.startsWith('library-')
      if (mine && !signed) return state('login')
      const group = item.type.replace(/^library-/, '')
      if (!['artists','playlists','albums'].includes(group)) return state('missing')
      page = await read((mine ? library : catalog) + group + '/' + item.id +
        (group === 'artists' ? '/albums' : '/tracks'), query)
    } else {
      if (!signed) return state('login')
      if (kind === 'history') page = await read('/v1/me/recent/played/tracks', query)
      else if (kind === 'recent') page = await read(library + 'recently-added', query)
      else if (Object.hasOwn(names, kind)) page = await read(library + kind, query)
      else return state('missing')
    }
    if (!contentCurrent()) return state('missing')
    if (!Array.isArray(page?.data)) return state('network')
    const rows = []
    for (const raw of page.data.slice(0,limit)) {
      const card=row(raw)
      if (!card) continue
      if (card.available && ['songs','library-songs'].includes(card.type)) {
        const mediaKey=card.type+'/'+card.id
        keep(cache.media,mediaKey,raw,384)
        keep(cache.rated,mediaKey,raw.attributes.contentRating==='explicit' || rated(card),2048)
      }
      rows.push(card)
    }
    let more = 0
    if (page.next && page.data.length) {
      const next = Number(new URL(page.next, location.origin).searchParams.get('offset'))
      more = Number.isSafeInteger(next) && next > offset ? next : offset + page.data.length
    }
    expose(rows)
    const value = {...state('ok'), rows, more}
    if (rows.length && current()) keep(cache.pages,key,{value,at:performance.now(),family},48)
    return value
  } catch (e) {
    const code = classify(e)
    if (['login','denied','subscription'].includes(code) && cache===collection.cache) {
      if (continuation && current()) {
        // A late refusal still evicts personal data. Do not tear down an
        // unrelated playback command or its write barrier in the same session.
        delete cache.lyrics
        delete cache.ahead
        cache.access={}
        for (const map of [cache.pages,cache.media,cache.rated,cache.images,cache.small,cache.large])
          map.clear()
        delete cache.lastWarm
        delete cache.ratedAccepted
      } else delete collection.cache
    }
    // Only a foreground request needs the optional account explanation.
    return code === 'subscription' && !continuation ? denied() : state(code)
  }
})
