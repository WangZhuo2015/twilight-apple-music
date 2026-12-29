import {createLyrics, groupLines} from './lyrics.js'
import {stamp} from './player.js'

const validArt = src => typeof src==='string' && src.length<=96032 &&
  /^data:image\/jpeg;base64,\/9j\/[A-Za-z0-9+/]+={0,2}$/.test(src)
const issues = {
  unavailable:'这首歌暂无歌词', missing:'这首歌暂无可用歌词',
  login:'登录 Apple Music 后可查看歌词', denied:'Apple 暂未提供这首歌的歌词',
  subscription:'当前账户暂不可用', limited:'请求较多，请稍后重试',
}

// Hold one song in this mounted view. No lyrics cache or artwork URLs are
// persisted. A stale response can never overwrite a new selection.
export function listening(view,nodes,host,signal,stopList,onArt,seek,panelChanged,motion) {
  let state, song, panel = '', busy = false, pending = null
  let seekTimer, retryTimer, artTimer, stopTimer
  const verses = createLyrics(nodes,signal,ms=>{
    if (busy || !state.canSeek || !state.length) return false
    seek(Math.min(1,ms/(1000*state.length)))
    return true
  })
  function endSeek() {
    clearTimeout(seekTimer)
    pending = null
    nodes.locating.hidden = true
    view.classList.remove('mu-locating')
  }
  function waitForSeek(fraction) {
    endSeek()
    if (!song || !state.canSeek) return
    const seconds = fraction*state.length
    nodes.locating.hidden = false
    nodes.locating.textContent = '定位到 '+stamp(seconds)
    view.classList.add('mu-locating')
    pending = {seconds,at:performance.now(),song}
    seekTimer = setTimeout(()=>{
      endSeek()
      if (!signal.aborted) host.toast('未能确认跳转，请再点一次')
    },14500)
  }
  function message(code) {
    view.classList.toggle('mu-instrumental',code==='unavailable')
    nodes.verseNotice.hidden = false
    nodes.verseMessage.textContent = code==='loading' ? '正在载入歌词…' :
      issues[code] || '暂时无法载入歌词'
    nodes.retryLines.hidden = ['loading','unavailable','subscription','login','denied'].includes(code)
    nodes.verseNotice.classList.toggle('waiting',code==='loading')
  }
  let palette
  function tone(colors) {
    const ok = Array.isArray(colors) && colors.length===3 &&
      colors.every(s=>typeof s==='string' && /^[a-f0-9]{6}$/i.test(s))
    const tones = ok ? colors : ['712c54','2e3568','473a6d']
    const key = tones.join('')
    if (key===palette) return
    const ctx = nodes.wash.getContext('2d',{alpha:false})
    if (!ctx) return
    palette = key
    const player = nodes.deck.parentElement
    if (ok) player.style.setProperty('--mu-tone0','#'+tones[0])
    else player.style.removeProperty('--mu-tone0')
    const {width:w,height:h} = nodes.wash
    ctx.fillStyle = '#'+tones[0]
    ctx.fillRect(0,0,w,h)
    function bloom(color,x,y,rx,ry) {
      ctx.save()
      ctx.translate(x*w,y*h)
      ctx.scale(rx*w,ry*h)
      const wash = ctx.createRadialGradient(0,0,0,0,0,1)
      wash.addColorStop(0,'#'+color)
      wash.addColorStop(1,'#'+color+'00')
      ctx.fillStyle = wash
      ctx.fillRect(-1,-1,2,2)
      ctx.restore()
    }
    bloom(tones[1],.84,.24,.565,.82)
    bloom(tones[2],.1,.89,.69,.89)
    const shadow = ctx.createLinearGradient(0,0,w,h)
    shadow.addColorStop(0,'#12102262')
    shadow.addColorStop(.69,'#08071797')
    shadow.addColorStop(1,'#070b1acc')
    ctx.fillStyle = shadow
    ctx.fillRect(0,0,w,h)
  }
  tone(null)
  function setMode(next) {
    if (next===panel || (next && !song)) return
    stopList()
    if (song && motion?.travel?.(panel,next,()=>apply(next,true),()=>setMode(''))) return
    apply(next,false)
  }
  function apply(next,moved) {
    if (next && !song) return
    clearTimeout(stopTimer)
    stopTimer = null
    const before = moved ? null : motion?.capture(), was = panel
    panel = next
    const open = !!panel
    const lyrics = panel==='lyrics'
    const queue = panel==='queue'
    view.classList.remove('mu-instrumental')
    view.classList.toggle('mu-focus',open)
    view.classList.toggle('mu-center',panel==='art')
    nodes.browser.inert = open
    nodes.stopPlayer.hidden = nodes.closeLyrics.hidden = nodes.focusTools.hidden = !open
    nodes.verses.hidden = !lyrics
    nodes.queuePanel.hidden = !queue
    nodes.lyrics.setAttribute('aria-pressed',String(lyrics))
    nodes.verseToggle.setAttribute('aria-pressed',String(lyrics))
    nodes.queueToggle.setAttribute('aria-pressed',String(queue))
    nodes.verseToggle.setAttribute('aria-label',lyrics?'收起歌词':'显示歌词')
    nodes.queueToggle.setAttribute('aria-label',queue?'收起待播列表':'显示待播列表')
    nodes.deck.setAttribute('aria-label',open?'返回音乐列表':'全屏播放')
    panelChanged(panel)
    motion?.present(before,was,panel)
    if (!lyrics) return verses.clear()
    if (song?.lines) {
      nodes.verseNotice.hidden = true
      verses.present(song.lines,state)
      if (song.offset) {
        song.issue = ''
        void fetchDetails()
      }
    } else {
      message(song?.issue || 'loading')
      void fetchDetails()
    }
  }
  async function fetchDetails() {
    const item = song
    if (busy || !item || !item.generation || item.active || signal.aborted || retryTimer) return
    const needLines = panel==='lyrics' && (!item.lines || item.offset) && !item.issue
    if (item.loaded && !needLines && !item.retryArt) return
    const kind = item.loaded && needLines ? 'lyrics' : 'artwork'
    item.active = true
    let result
    try {
      const query = {kind,generation:item.generation}
      if (kind==='lyrics' && item.offset) query.offset=item.offset
      result = await host.call('music.collection',query)
    }
    catch { result = {code:'network'} }
    if (signal.aborted || song!==item) return
    item.active = false
    if ((kind==='lyrics' || !item.loaded) && ['limited','missing'].includes(result?.code) && item.retries<3) {
      retryTimer = setTimeout(()=>{ retryTimer = null; void fetchDetails() },350*(++item.retries))
      return
    }
    item.retries = 0
    if (kind==='artwork') {
      if (!item.loaded && (result?.retryJacket || ['network','timeout'].includes(result?.code))) {
        artTimer = setTimeout(()=>{
          if (signal.aborted || song!==item) return
          item.retryArt = true
          void fetchDetails()
        },3500)
      }
      item.loaded = true
      item.retryArt = false
      if (result?.code==='ok') {
        if (validArt(result.jacket)) {
          item.art = result.jacket
          tone(result.tones)
          onArt()
        }
        if (typeof result.album==='string') {
          nodes.album.textContent = result.album ? ' · '+result.album : ''
        }
      }
      if (panel==='lyrics' && item.issue && !item.lines) message(item.issue)
      else if (panel==='lyrics') void fetchDetails()
      return
    }
    const lines = result?.code==='ok' ? groupLines(result.lines,state.length) : []
    const extending=!!item.lines
    if (lines.length) {
      if (extending) {
        const last=item.lines.at(-1)
        if (last.ms>=0 && last.ms===lines[0].ms && last.text.length<4096)
          last.text+='\n'+lines.shift().text
        item.lines.push(...lines)
      } else item.lines=lines
      item.offset=Number.isSafeInteger(result.more) && result.more>(item.offset||0) ? result.more : 0
    } else item.issue = result?.code==='ok'?'unavailable':(result?.code || 'network')
    if (panel!=='lyrics') return
    if (item.issue) {
      if (!extending) return message(item.issue)
      // Keep the loaded prefix readable. Reopening resumes this exact offset.
      host.toast('部分歌词尚未加载，重新打开歌词可继续')
      return
    }
    nodes.verseNotice.hidden = true
    if (extending) verses.extend(item.lines,state)
    else verses.present(item.lines,state)
    if (item.offset) retryTimer=setTimeout(()=>{retryTimer=null;void fetchDetails()},20)
    else if (item.retryArt) void fetchDetails()
  }
  function update(next,blocked,picking,jumping=false) {
    const fresh = state!==next
    const samePlayer = next.playerId && next.playerId===state?.playerId
    state = next
    busy = blocked || !!picking || jumping
    const available = !!(next.hasTrack && next.generation && next.length)
    const changed = available ? song?.generation!==next.generation || song?.playerId!==next.playerId : !!song
    if (changed) {
      motion?.cancelFlight?.()
      view.classList.remove('mu-instrumental')
      endSeek()
      verses.clear()
      clearTimeout(retryTimer)
      clearTimeout(artTimer)
      retryTimer = null
      song = available ? {playerId:next.playerId,generation:next.generation,retries:0} : null
      nodes.album.textContent = ''
      if (!available) tone(null)
      if (panel==='lyrics') message('loading')
    }
    // MusicKit can report Stopped between tracks. Keep only the panel open
    // through a jump and its status refresh, never the old track or clock.
    if (next.hasTrack || jumping || !samePlayer) {
      clearTimeout(stopTimer)
      stopTimer = null
    }
    if (panel && !next.hasTrack) {
      if (!samePlayer) setMode('')
      else if (!jumping && !stopTimer) stopTimer = setTimeout(()=>setMode(''),2000)
    }
    nodes.showQueue.hidden = nodes.lyrics.hidden = !available
    nodes.deck.disabled = !available || !!picking
    nodes.showQueue.disabled = nodes.lyrics.disabled = !!picking
    // The new title sometimes precedes actual playback by several seconds.
    // Leave that interval to the player instead of decoding a large jacket.
    if (available && !picking && !jumping) void fetchDetails()
    if (pending && fresh) {
      const dt = (performance.now()-pending.at)/1000
      const delta = state.positionMs/1000-pending.seconds
      if (delta>=-1.1 && delta<=Math.min(4,1.4+dt)) {
        endSeek()
        if (panel==='lyrics') verses.follow()
      }
    }
    if (panel==='lyrics' && song?.lines && fresh) verses.tick(next)
  }
  function toggle() { setMode(panel ? '' : 'art') }
  function lyrics() { setMode(panel==='lyrics' ? 'art' : 'lyrics') }
  nodes.closeLyrics.addEventListener('click',()=>setMode(''),{signal})
  nodes.verseToggle.addEventListener('click',lyrics,{signal})
  function queue() { setMode(panel==='queue'?'art':'queue') }
  nodes.queueToggle.addEventListener('click',queue,{signal})
  // The top grabber and cover both respond to a vertical pull. A release
  // must not also activate the artwork now under the finger.
  for (const handle of [nodes.closeLyrics,nodes.deck,nodes.info].filter(Boolean)) {
    let touch, consumed=false
    handle.addEventListener('pointerdown',e=>{
      if ((!panel && !song) || touch || e.button || e.isPrimary===false) return
      touch={id:e.pointerId,x:e.clientX,y:e.clientY,start:panel}
      consumed=false
      handle.setPointerCapture?.(e.pointerId)
    },{signal})
    handle.addEventListener('pointermove',e=>{
      if (e.pointerId!==touch?.id || touch.start!==panel) return
      const dx=Math.abs(e.clientX-touch.x), dy=e.clientY-touch.y
      if (Math.abs(dy)>Math.max(8,dx) && (panel ? dy>0 : dy<0)) {
        motion?.pull(dy)
        consumed=true
      }
    },{signal})
    handle.addEventListener('pointerup',e=>{
      if (e.pointerId!==touch?.id) return
      const dx=Math.abs(e.clientX-touch.x), dy=e.clientY-touch.y
      const same = touch.start===panel
      touch=null
      consumed=consumed || !same || dx>12 || Math.abs(dy)>12
      if (same && (panel ? dy : -dy)>=64 && Math.abs(dy)>dx*1.4) toggle()
      motion?.release()
    },{signal})
    for (const event of ['pointercancel','lostpointercapture']) {
      handle.addEventListener(event,()=>{ if (touch) motion?.release(); touch=null },{signal})
    }
    handle.addEventListener('click',e=>{
      if (consumed && e.detail) {e.preventDefault();e.stopImmediatePropagation()}
      consumed=false
    },{capture:true,signal})
  }
  nodes.retryLines.addEventListener('click',()=>{
    if (!song || song.active) return
    song.issue = ''
    message('loading')
    void fetchDetails()
  },{signal})
  view.addEventListener('keydown',e=>{
    if (panel && e.key==='Escape') {
      e.stopPropagation()
      setMode('')
    }
  },{signal})
  signal.addEventListener('abort',()=>{
    clearTimeout(retryTimer)
    clearTimeout(artTimer)
    clearTimeout(seekTimer)
    clearTimeout(stopTimer)
    song = null
  },{once:true})
  return {update,toggle,lyrics,queue,waitForSeek,endSeek,resize:verses.resize,get art(){return song?.art || ''},
    get expanded(){return !!panel},get panel(){return panel}}
}
