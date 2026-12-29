import {stamp, sameTrack, playingRow, slider} from './player.js'
import {createSession} from './session.js'

import {createShelf, errors, groups} from './shelf.js'
import {scrollArea, windowFor} from './scroll.js'
import {playerMotion} from './motion.js'
import {listening} from './listening.js'
import {playerIcon} from './icons.js'
import {createQueue} from './queue.js'
import {rememberLibrary,recallLibrary,forgetLibrary} from './library-cache.js'

const paths = {
  charts: 'M2.5 9h3.8v11H2.5ZM10 3h4v17h-4Zm7.7 10h3.8v7h-3.8Z',
  history: 'M3 10a9 9 0 1 1 .7 6.1M2 4v6h6m4-3v5l3.8 2.6',
  songs: 'M9 17V5.3l12-2.5v12M9 8.6l12-2.5M9 17c0 4.5-6.8 5.4-6.8 1.9S9 15.5 9 17Zm12-2.4c0 4.5-6.8 5.4-6.8 1.9s6.8-3.4 6.8-1.9Z',
  albums: 'M5 7h14q2.2 0 2.2 2.2v9.3q0 2.1-2.2 2.1H5q-2.2 0-2.2-2.1V9.2Q2.8 7 5 7Zm1-2.8h12M8.4 1.5h7.2',
  playlists: 'M2.8 4h18M2.8 10H11M2.8 16H9m8.2 1V10l4-1.1m-4 8.1c0 3.8-5.8 5-5.8 1.9s5.8-3.3 5.8-1.9Z',
  artists: 'M11 5a5 5 0 1 1 7.9 6L8 20l-4-4ZM9 8l7 7M5.6 18.4l-3.1 3.1',
  recent: 'M12 2a10 10 0 1 1 0 20m0-20a10 10 0 1 0 0 20M12 7v10M7 12h10',
  sidebar: 'M4.5 4h15a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM9 4v16M5 8h1m-1 4h1',
  forward: 'M9 5l7 7-7 7',
  discs: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM14 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0M6 12a6 6 0 0 1 6-6',
  list: 'M3 5h18M3 11h10M3 17h7m5 3V10l6-2v4l-6 2M15 20c0 2-5 3-5 0s5-3 5 0Z',
  star: 'M12 3l2 7 7 2-7 2-2 7-2-7-7-2 7-2Z',
  back: 'M15 5l-7 7 7 7',
  note: 'M9 17V5l12-2v12M9 8l12-2M9 17c0 4-7 5-7 1s7-5 7-1Zm12-2c0 4-7 5-7 1s7-5 7-1Z',
  user: 'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21a8 7 0 0 1 16 0',
  exit: 'M10 3H4v18h6M9 12h12m-5-5 5 5-5 5',
  home: 'M3 10l9-7 9 7v10h-6v-7H9v7H3Z',
  search: 'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5',
  listen: 'M3 15v-3a9 9 0 0 1 18 0v3M3 14a2 2 0 0 1 2-2h2v9H5a2 2 0 0 1-2-2Zm18 0a2 2 0 0 0-2-2h-2v9h2a2 2 0 0 0 2-2Z',
  wave: 'M3 10v4m4.5-9v14M12 3v18m4.5-14v10M21 9v6',
  play: 'M7 4v16l13-8Z',
  retry: 'M20 4v6h-6m6 0a8.5 8.5 0 1 0 0 5',
  open: 'M5 19 19 5M6 5h13v13',
  cancel: 'M5 5l14 14M19 5 5 19',
  lyrics: 'M8 17l-3.5 3V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2ZM9 9h1v1q0 2-1 2.2M14.5 9h1v1q0 2-1 2.2',
  down: 'M5 9l7 7 7-7',
}
const icon = name => `<svg aria-hidden="true" viewBox="0 0 24 24" class="mu-${name}"><path d="${paths[name]}"/></svg>`
// A continuous CSS transform on this tiny icon sends the entire 1280x800
// surface through the GPU at vsync, just as Chrome needs it for its first frame.
function openingWave(path, signal) {
  const motion = matchMedia('(prefers-reduced-motion: no-preference)')
  const levels = [2, 4, 6, 8, 9, 8, 6, 4]
  const frames = levels.map((_, i) => [0, 2, 4, 6, 7].map((offset, bar) => {
    const height = levels[(i + offset) % levels.length]
    return `M${3 + 4.5 * bar} ${12 - height}v${height * 2}`
  }).join(''))
  let ticker = null
  let index = 0
  function stop() {
    if (ticker === null) return
    clearInterval(ticker)
    ticker = null
    path.setAttribute('d', paths.wave)
  }
  signal.addEventListener('abort', stop, {once: true})
  return active => {
    if (!active || signal.aborted || !motion.matches) return stop()
    if (ticker !== null) return
    ticker = setInterval(() => {
      if (!motion.matches) return stop()
      if (document.hidden || document.documentElement.matches('.covered,.dimmed')) return
      index = (index + 1) % frames.length
      path.setAttribute('d', frames[index])
    }, 160)
  }
}
const meter = (name, label) => `<div role="slider" aria-label="${label}" aria-valuemin="0" tabindex="-1" class="mu-meter" data-id="${name}"><i></i><b></b></div>`

// Only fixed, local markup goes into the template. The host supplies text only.
const layout = `
<section class="tw-music" aria-label="Apple Music">
  <canvas data-id="wash" class="mu-wash" width="160" height="100" aria-hidden="true"></canvas>
  <header data-id="navigation">
    <div class="mu-brand">
      <button data-id="back" aria-label="返回桌面">${icon('back')}</button>
      <strong>Apple Music</strong>
    </div>
    <nav aria-label="音乐分区">
      <div class="mu-find-row">
        <button data-id="search" aria-label="搜索歌曲、专辑或歌单">${icon('search')}<span>搜索</span></button>
        <button data-tab="search" hidden><bdi class="mu-clip" data-id="term"></bdi></button>
      </div>
      <button data-tab="charts">${icon('charts')}热门</button>
      <button data-tab="history">${icon('history')}最近播放</button>
      <button data-tab="library">资料库${icon('forward')}</button>
      <div data-id="scopes">
        ${Object.entries(groups.library).map(([key,title]) =>
          `<button data-scope="${key}">${icon(key)}${title}</button>`).join('')}
      </div>
    </nav>
    <button data-id="account" aria-labelledby="mu-account-region"><i>${icon('user')}</i><span data-id="region" id="mu-account-region">账户</span>${icon('forward')}</button>
  </header>
  <button data-id="shade" aria-label="隐藏侧栏" hidden></button>
  <div class="mu-main">
    <i data-id="centerPose" aria-hidden="true"></i>
    <section class="mu-player" aria-label="播放器">
      <button class="mu-deck" data-id="deck" aria-label="全屏播放" disabled>
        <span class="mu-disc"></span><span class="mu-arm"></span><img data-id="jacket" alt="" hidden>
        <span class="mu-state">${icon('wave')}<span data-id="status" role="status"></span><span data-id="preview" hidden>试听</span></span>
      </button>
      <div class="mu-caption">
        <button class="mu-track-info" data-id="info" aria-label="全屏播放">
          <bdi data-id="title" dir="auto"></bdi>
          <span class="mu-byline mu-clip"><bdi data-id="artist"></bdi><bdi data-id="album"></bdi></span>
          <i class="mu-clock" aria-hidden="true"><i data-id="played"></i></i>
        </button>
        <button data-id="levelToggle" aria-label="音量" aria-expanded="false"><span data-id="levelFlash" aria-hidden="true" hidden></span>${playerIcon.loud}</button>
        <button data-id="lyrics" aria-label="显示歌词" aria-pressed="false" hidden>${playerIcon.lyrics}</button>
        <button data-id="showQueue" aria-label="显示待播列表" hidden>${playerIcon.queue}</button>
      </div>
      <div data-id="transport">
        ${meter('seek','播放进度')}
        <div class="mu-times"><span data-id="position"></span><span data-id="locating" role="status" hidden></span><span data-id="duration"></span></div>
        <div class="mu-controls">
          <button data-id="shuffle" aria-label="随机播放" aria-pressed="false" disabled>${playerIcon.shuffle}</button>
          <button data-id="previous" aria-label="上一首">${playerIcon.rewind}</button>
          <button data-id="toggle" aria-label="播放">${playerIcon.start}${playerIcon.hold}</button>
          <button data-id="next" aria-label="下一首">${playerIcon.forward}</button>
          <button data-id="repeat" aria-label="循环播放" aria-pressed="false" disabled>${playerIcon.repeat}${playerIcon.one}</button>
        </div>
        <div class="mu-volume" data-id="volumePanel">
          <button data-id="softer" aria-label="减小音量">${playerIcon.soft}</button>
          ${meter('volume', '音量')}
          <button data-id="louder" aria-label="增大音量">${playerIcon.loud}</button>
          <span data-id="level"></span>
        </div>
      </div>
    </section>
    <section class="mu-browser" data-id="browser">
      <div class="mu-toolbar">
        <button data-id="menu" aria-label="显示侧栏" aria-expanded="false">${icon('sidebar')}</button>
        <h1 class="mu-clip" data-id="sectionTitle">歌曲</h1>
        <span class="mu-clip" data-id="cached" role="status" hidden></span>
        <div data-id="detail" hidden>
          <button data-id="parent" aria-label="上一级">${icon('back')}<bdi data-id="heading" class="mu-clip"></bdi></button>
        </div>
        <button data-id="all" hidden>${icon('play')}<span data-id="playLabel">播放</span></button>
        <button data-id="refresh" aria-label="刷新列表">${icon('retry')}</button>
      </div>
      <div class="mu-rail" data-id="bar" hidden>
        <div data-id="filters" hidden></div>
        <div data-id="notice" hidden><span data-id="reason"></span><button data-id="verify">重试资料库</button></div>
      </div>
      <div data-id="list" role="region" aria-label="音乐列表">
        <span class="mu-press" data-id="press" aria-hidden="true"></span>
        <div data-id="strip">
          <div data-id="rows"></div>
          <div data-id="footer" role="status" hidden>
            <span data-id="symbol">${icon('note')}</span>
            <strong data-id="summary"></strong><span data-id="hint"></span>
            <div class="mu-options">
              <button data-id="retry">${icon('retry')}<span data-id="retryLabel">重试</span></button>
              <button data-id="login">${icon('user')}登录 Apple Music</button>
              <button data-id="more">加载更多</button>
            </div>
          </div>
        </div>
      </div>
    </section>
    <button data-id="stopPlayer" hidden>停止并退出</button>
    <button data-id="closeLyrics" aria-label="返回音乐列表" hidden>${icon('down')}收起</button>
    <div data-id="focusTools" hidden>
      <button data-id="verseToggle" aria-label="显示歌词" aria-pressed="false">${playerIcon.lyrics}</button>
      <button data-id="queueToggle" aria-label="显示待播列表" aria-pressed="false">${playerIcon.queue}</button>
    </div>
    <section data-id="queuePanel" aria-label="待播列表" hidden>
      <div class="mu-up-head"><h2>待播列表</h2><button data-id="queueCount" aria-live="polite" disabled></button></div>
      <div data-id="queueBox" role="region" aria-label="播放队列" tabindex="0">
        <div data-id="queueStrip"></div>
      </div>
      <div data-id="queueNotice" role="status" hidden>
        <span data-id="queueMessage"></span>
        <button data-id="queueRetry" hidden>${icon('retry')}重试</button>
      </div>
    </section>
    <section data-id="verses" aria-label="歌词" hidden>
      <div data-id="verseBox" hidden><div data-id="lines"></div></div>
      <div data-id="verseNotice" role="status" hidden>
        ${icon('lyrics')}<span data-id="verseMessage"></span>
        <button data-id="retryLines" hidden>${icon('retry')}重试</button>
      </div>
      <button data-id="follow" hidden>${icon('wave')}回到当前</button>
    </section>
  </div>
  <div class="mu-overlay" data-id="overlay" hidden>
    <section role="dialog" aria-modal="true" aria-labelledby="accountTitle">
      <div class="mu-state">${icon('user')}Apple Music</div>
      <h2 id="accountTitle" data-id="accountTitle"></h2><p data-id="accountInfo"></p>
      <div class="mu-options">
        <button data-id="exit" aria-label="停止播放并退出音乐">${icon('exit')}停止并退出</button>
        <button data-id="dismiss">关闭</button>
        <button data-id="check">检查资料库</button>
        <button data-id="authorize">${icon('open')}<span data-id="authLabel">前往登录</span></button>
        <button data-id="cancel">取消打开</button>
      </div>
    </section>
  </div>
</section>`

// Parse constant SVGs while the shell imports the page. Only clone empty
// markup. Text, covers and transport state always come from the current visit.
const template = document.createElement('template')
template.innerHTML = layout
const entries = new Map()
const thumbIcons = {songs:'note',artists:'user',albums:'discs',playlists:'list'}
const kinds = {songs:'歌曲', artists:'艺人',albums:'专辑',playlists:'歌单'}
const validCover = (src,type='songs') => typeof src === 'string' && src.length < (type==='songs' ? 6500 : 15000) && /^data:image\/jpeg;base64,\/9j\/[a-zA-Z0-9+/]+={0,2}$/.test(src)
const market = code => ({us:'美区',cn:'国区',hk:'香港',jp:'日区',tw:'台湾'})[code] || code.toUpperCase()

function makeRow(row, n, reuse) {
  const b = reuse || document.createElement('button')
  b.className = 'mu-entry'
  b.dataset.position = n
  b.disabled = !row.available
  if (!reuse || b.dataset.media!==row.type) {
    b.dataset.media = row.type
    let entry = entries.get(row.type)
    if (!entry) {
      entry = document.createElement('template')
      entry.innerHTML = `<span class="mu-art">${icon(thumbIcons[row.type] || 'note')}</span>
    <span class="mu-copy"><bdi class="mu-clip"></bdi><bdi class="mu-clip"></bdi></span>
    <span class="mu-length"></span><span class="mu-go">${icon(row.type==='songs'?'play':'forward')}</span>`
      entries.set(row.type,entry)
    }
    b.replaceChildren(entry.content.cloneNode(true))
  }
  b.dataset.glyph = row.type==='songs'?'play':'forward'
  b.lastElementChild.firstElementChild.setAttribute('class','mu-'+b.dataset.glyph)
  b.lastElementChild.querySelector('path').setAttribute('d',paths[b.dataset.glyph])
  const [title, byline] = b.querySelectorAll('bdi')
  title.textContent = row.title
  byline.textContent = row.subtitle || kinds[row.type]
  b.querySelector('.mu-length').textContent = !row.available && !row.readOnly ? '不可用' : row.duration ? stamp(row.duration) : ''
  fillCover(b.firstElementChild,row)
  return b
}
function fillCover(art,row) {
  art.style.backgroundColor = /^[0-9a-f]{6}$/i.test(row.color) ? '#' + row.color : ''
  const cached = art.querySelector('img')
  if (validCover(row.cover,row.type)) {
    const image = cached || document.createElement('img')
    image.alt = ''
    image.decoding = 'async'
    if (image.getAttribute('src')!==row.cover) image.src = row.cover
    if (!cached) art.append(image)
  } else cached?.remove()
}
function label(node, text) {
  if (node.textContent !== text) node.textContent = text
}

function attr(node, key, value) {
  if (node.getAttribute(key) !== String(value)) node.setAttribute(key, value)
}

function displayMeter(element, value, max, text, supported, busy) {
  const enabled = supported && !busy
  element.classList.toggle('mu-readonly', !supported)
  attr(element, 'aria-disabled', !enabled)
  attr(element, 'tabindex', enabled ? 0 : -1)
  attr(element, 'aria-valuemax', max)
  attr(element, 'aria-valuenow', value)
  attr(element, 'aria-valuetext', text)
  const percent = (max ? value / max * 100 : 0) + '%'
  if (element.style.getPropertyValue('--mu-percent') !== percent) element.style.setProperty('--mu-percent', percent)
}

export function mount(root, host, params = {}) {
  const initial = host.call('music.status',{landing:true})
  root.replaceChildren(template.content.cloneNode(true))
  const view = root.firstElementChild
  const nodes = Object.fromEntries([...view.querySelectorAll('[data-id]')].map(el => [el.dataset.id, el]))
  const listeners = new AbortController()
  const {signal} = listeners
  const pulse = openingWave(view.querySelector('.mu-wave path'), signal)
  let state
  let pending = false
  let seek = null
  let volume = null

  const cancelSeek = slider(nodes.seek, 'seek', value => {
    seek = value
    progress()
  }, commit, signal)
  const cancelVolume = slider(nodes.volume, 'volume', value => {
    volume = value
    audioLevel()
  }, commit, signal)

  async function commit(action, value) {
    if (action==='seek') focus.waitForSeek(value)
    const done = await session.control(action, value)
    if (action==='seek' && !done) focus.endSeek()
  }

  function progress() {
    // A tapped title may already be visible above the previous media clock.
    // Neither its progress nor a seek may carry across that handoff.
    const length = requested() ? 0 : state.length
    const seconds = !length ? 0 : seek === null ? state.position : seek * length
    const elapsed = length ? stamp(seconds) : '-:--'
    const duration = length ? stamp(length) : '-:--'
    nodes.played.style.transform = 'scaleX(' + (length ? seconds/length : 0) + ')'
    label(nodes.position, elapsed)
    label(nodes.duration, (focus.expanded || length>32) && length ? '-'+stamp(Math.max(0,length-seconds)) : duration)
    displayMeter(nodes.seek, seconds, length, elapsed + ' / ' + duration, !!length && state.canSeek, transportBusy())
  }

  // A physical key press should be visible even when the compact
  // slider is closed. Reuse the speaker button's space, never cover a row.
  let levelTimer
  function showLevel(value) {
    clearTimeout(levelTimer)
    nodes.levelFlash.hidden = value===null
    if (value===null) return
    label(nodes.levelFlash,value+'%')
    levelTimer = setTimeout(()=>{ nodes.levelFlash.hidden=true },1350)
  }
  signal.addEventListener('abort',()=>clearTimeout(levelTimer),{once:true})

  function audioLevel() {
    const value = volume ?? state.volume
    const enabled = !opening && value !== null
    const text = value === null ? '—' : value + '%'
    label(nodes.level, text)
    attr(nodes.levelToggle,'aria-label','音量，'+text)
    nodes.levelToggle.disabled = !enabled
    nodes.levelToggle.classList.toggle('silent',value===0)
    displayMeter(nodes.volume, value ?? 0, 100, value === null ? '音量不可用' : text, value !== null, opening)
    nodes.softer.toggleAttribute('disabled', !enabled || value === 0)
    nodes.louder.toggleAttribute('disabled', !enabled || value === 100)
  }

  // Keep touch feedback on one small composited surface. Invalidating the
  // artwork layer on press and again on drag can delay the first scroll.
  function pressRow(row,y) {
    if (!row) {
      nodes.press.style.opacity = '0'
      return
    }
    if (columns!==1) return false
    nodes.press.style.transform = 'translate3d(0,'+(Number(row.dataset.position)*pitch-y)+'px,0)'
    nodes.press.style.opacity = '1'
    return true
  }
  const scroll = scrollArea(nodes.list,nodes.strip,signal,scrolled,undefined,released,rested,pressRow)
  const stopScroll = scroll.stop
  const queue = createQueue(nodes,host,signal,{
    entry:makeRow,fillCover,validCover,
    refresh:()=>session.refresh(),
    changed:()=>showPlay(),
  })
  function panelChanged(panel) {
    progress()
    popVolume(false)
    nodes.navigation.inert = !!panel
    attr(nodes.info,'aria-label',panel ? '返回音乐列表' : '全屏播放')
    queue.update(state,panel,queueBusy())
    if (!panel) prepareRows()
  }
  const motion = playerMotion(view,nodes,signal)
  const focus = listening(view,nodes,host,signal,stopScroll,showJacket,value=>commit('seek',value),panelChanged,motion)
  let viewport = 0, first = 0, last = 0, inherited = 0
  let loadingTail = false, dirtyTail = false, settle = 0
  const tabs = [...view.querySelectorAll('[data-tab]')]
  let shelfState = {accessRevision:0}, visible = null, phase = 'loading'
  let account = false, opening = false, lastError = '', authError = ''
  let chosen = null, sample = false, lastFocus = null
  // The SDK can accept a selection a few frames before Chrome publishes
  // a new, finite media clock. Keep the requested jacket and byline until
  // that happens. The old track never becomes the new playhead.
  let handoff = null
  const requested = () => shelfState.selection || visible?.choice || handoff?.row
  function clearHandoff() {
    if (!handoff) return
    clearTimeout(handoff.timer)
    handoff = null
  }
  function matches(row,next) {
    return next?.hasTrack && next.length>0 && !!playingRow(next,[row],row)
  }
  function waitForClock(row) {
    clearHandoff()
    if (row.type!=='songs' || matches(row,state)) return
    handoff = {row,timer:setTimeout(()=>{
      handoff = null
      if (!signal.aborted) showPlay()
    },2400)}
  }
  signal.addEventListener('abort',clearHandoff,{once:true})
  // MusicKit acknowledges a skip before it changes the recording. Keep
  // the current title and clock, and don't submit a duplicate skip during
  // that gap. A stop/start gap or an artwork update is not a new song.
  let skipping = null
  function clearSkip() {
    if (!skipping) return
    clearTimeout(skipping.timer)
    skipping = null
  }
  async function skip(action) {
    if (skipping) return
    if (!state.native || !state.hasTrack) return session.control(action)
    const task = skipping = {
      origin:state, label:action==='next' ? '正在切换到下一首' : '正在切换到上一首',
      timer:setTimeout(()=>{
        clearSkip()
        showPlay()
        if (!signal.aborted) host.toast('切歌尚未确认，请核对当前播放')
      },8000)
    }
    if (!await session.control(action) && skipping===task) {
      clearSkip()
      showPlay()
    }
  }
  async function toggle() {
    const task = skipping
    if (task && !state.playing) return
    if (await session.control('toggle') && task && skipping===task) {
      clearSkip()
      showPlay()
    }
  }
  function skipDone(next) {
    const old = skipping.origin
    if (next.playerId!==old.playerId || !next.active) return true
    // Chrome can publish the next title as Paused before the first
    // Playing clock. Do not reopen Next or seek on that intermediate item.
    if (!next.hasTrack || !next.title || !next.length || (old.playing && !next.playing)) return false
    return old.title!==next.title || old.artist!==next.artist || old.length!==next.length ||
      (next.position<2 && (old.position>=3 || old.generation!==next.generation))
  }
  signal.addEventListener('abort',clearSkip,{once:true})
  const isActive = () => !!shelfState.selection
  const controlsBusy = () => opening || phase === 'loading' || pending || isActive()
  // An acknowledged skip still owns the queue. Pause, volume and browsing
  // stay responsive while MusicKit changes the actual recording.
  const queueBusy = () => controlsBusy() || !!skipping || !!handoff
  const gated = () => controlsBusy() || queue.changing
  const transportBusy = () => queueBusy() || queue.changing
  const galleries = new Set(['albums','artists','playlists','findAlbums','findLists','recent'])
  let columns = 1, pitch = 80, listWidth = -1, listHeight = -1
  const extent = count => Math.ceil(count/columns)*pitch
  function layoutRows(page) {
    const width = listWidth = nodes.list.clientWidth
    const height = listHeight = view.clientHeight
    const tiles = galleries.has(page?.kind) || page?.item?.type==='artists'
    columns = tiles ? Math.max(2,Math.min(6,Math.floor(width/214))) : 1
    const cover = Math.max(80,Math.min(232,Math.floor(width/columns)-20))
    pitch = tiles ? cover+70 : Math.max(72,Math.min(98,Math.round(height*.1)))
    nodes.rows.classList.toggle('mu-gallery',tiles)
    nodes.rows.style.setProperty('--cols',columns)
    nodes.rows.style.setProperty('--pitch',pitch+'px')
    nodes.press.style.height = pitch+'px'
    nodes.rows.style.setProperty('--tile',cover+'px')
  }
  function positionRow(button,index) {
    button.style.top = Math.floor(index/columns)*pitch+'px'
    if (columns>1) button.style.setProperty('--col',index%columns)
    else button.style.removeProperty('--col')
  }
  function resizeList() {
    if (signal.aborted || !visible || !nodes.list.clientWidth) return
    const next = nodes.list.clientHeight
    if (listWidth===nodes.list.clientWidth && listHeight===view.clientHeight && viewport===next) return
    const anchor = Math.floor(scroll.top/pitch)*columns
    const offset = scroll.top/pitch%1
    motion.stop()
    queue.resize()
    focus.resize()
    drawer(false)
    stopScroll()
    layoutRows(visible)
    viewport = next
    dirtyTail = false
    for (const [i,el] of pool) positionRow(el,i)
    updateTail()
    scroll.resize(extent(visible.rows.length)+(nodes.footer.hidden ? 0 : nodes.footer.offsetHeight)-viewport)
    scroll.to(Math.round((Math.floor(anchor/columns)+offset)*pitch))
    prepareRows()
  }
  // Scale a small compositor texture instead of rasterizing a full-screen
  // canvas when WebKit changes layers at the start of a drag.
  function fitWash() {
    const {width,height}=nodes.wash
    nodes.wash.style.transform='scale3d('+view.clientWidth/width+','+view.clientHeight/height+',1)'
  }
  fitWash()
  const observer = new ResizeObserver(entries=>{
    if (entries.some(entry=>entry.target===view)) fitWash()
    resizeList()
  })
  observer.observe(view)
  observer.observe(nodes.list)
  window.addEventListener('resize',resizeList,{signal})
  signal.addEventListener('abort',()=>observer.disconnect(),{once:true})
  const pool = new Map()
  // Keep at most two detached row windows for back-and-forth browsing.
  // Only a return to the very same page object can reuse its DOM. A manual
  // refresh and a new player both create new library objects.
  const parked = new Map()
  function switchRows(page, revoked) {
    const saved = parked.get(page)
    parked.delete(page)
    if (!revoked && visible?.code==='ok' && pool.size && visible.rows.length<=360) {
      parked.set(visible,{first,last,revision:visible.revision,rows:[...pool]})
      if (parked.size>2) parked.delete(parked.keys().next().value)
    }
    pool.clear()
    first = last = 0
    if (saved && !revoked && saved.revision===page.revision) {
      first = saved.first
      last = saved.last
      for (const [i,node] of saved.rows) {
        const row = page.rows[i]
        if (row.cover && !node.firstElementChild.querySelector('img')) fillCover(node.firstElementChild,row)
        pool.set(i,node)
      }
    }
    layoutRows(page)
    for (const [i,el] of pool) positionRow(el,i)
    nodes.rows.replaceChildren(...pool.values())
    nodes.rows.style.height = extent(page?.rows.length || 0)+'px'
  }
  // The visible songs or tiles come first. Recycled rows are patched by identity,
  // never by a position captured before the user scrolled or changed accounts.
  let fetching = false, resumeCovers = false, coverTimer
  const attempts = new WeakMap()
  function scheduleCovers(delay=55) {
    if (fetching || signal.aborted || visible?.cached || !visible?.rows.length) return
    clearTimeout(coverTimer)
    coverTimer = setTimeout(loadCovers,delay)
  }
  async function loadCovers() {
    if (!visible || visible.cached || signal.aborted) return
    if (focus.expanded || account || scroll.moving) return
    if (transportBusy()) { resumeCovers = true; return }
    resumeCovers = false
    const page = visible
    const access = shelfState.accessRevision
    const start = Math.floor(scroll.top/pitch)*columns
    const scope = page.rows.slice(start,start+Math.max(9,columns*Math.ceil(viewport/pitch)))
    const batch = new Map()
    for (const row of scope) {
      if (!row.hasCover || row.cover || (attempts.get(row)||0)>=2) continue
      batch.set(row.ref,row)
      if (batch.size===(columns>1 ? 6 : 5)) break
    }
    if (!batch.size) return
    fetching = true
    let reply
    try { reply = await host.call('music.collection',{kind:'thumbs',refs:[...batch.keys()]}) }
    catch { /* keep text and retry only once */ }
    fetching = false
    if (signal.aborted) return
    if (access!==shelfState.accessRevision) return scheduleCovers()
    const images = reply?.code==='ok' ? reply.covers : null
    for (const row of scope) {
      if (!batch.has(row.ref)) continue
      if (validCover(images?.[row.ref],row.type)) row.cover = images[row.ref]
      else attempts.set(row,(attempts.get(row)||0)+1)
    }
    // A deep prefix is captured on tab change or on leaving the player.
    // Keep revalidating thumbnails out of the scroll and image hot paths.
    if (visible===page && images && page.batches.length===1) cacheSongs()
    if (visible===page && !scroll.moving && !focus.expanded && !isActive()) {
      for (const [i,node] of pool) {
        const row = page.rows[i]
        if (row?.cover && batch.has(row.ref)) fillCover(node.firstElementChild,row)
      }
    }
    scheduleCovers(images && Object.keys(images).length ? 32 : 1050)
  }
  // Resolve once per track or page revision, never once per recycled row.
  let match
  function selected() {
    if (!visible || !state.hasTrack) {
      match=null
      return null
    }
    if (match?.rows!==visible.rows || match.revision!==visible.revision ||
        match.chosen!==chosen || !sameTrack(match.state,state)) {
      const row = playingRow(state,visible.rows,chosen)
      match = {rows:visible.rows,revision:visible.revision,chosen,state,row}
    }
    if (match.row) return match.row
    return state.ref && chosen?.type==='songs' && chosen.ref===state.ref ? chosen : null
  }

  let displayed = ''
  function showJacket() {
    const picking = requested()
    const art = picking ?? selected()
    const source = (!picking && (focus.art || state.cover)) || (validCover(art?.cover,art?.type) ? art.cover : '')
    if (source === displayed || (skipping && !state.hasTrack && !picking)) return
    if (source && displayed && !picking) motion.jacket()
    displayed = source
    if (source) nodes.jacket.src = source
    else nodes.jacket.removeAttribute('src')
    nodes.jacket.hidden = !source
    view.classList.toggle('mu-jacket',!!source)
  }
  function showPlay() {
    const track = selected()
    const picking = requested()
    const has = state.hasTrack
    queue.update(state,focus.panel,queueBusy())
    const busy = gated()
    if (resumeCovers && !transportBusy()) {
      resumeCovers = false
      scheduleCovers()
    }
    view.classList.toggle('playing',state.playing)
    view.classList.toggle('mu-picking',!!picking)
    pulse(!!picking || !!skipping)
    label(nodes.status, picking ? '正在准备' : skipping ? skipping.label : state.playing ? '正在播放' : state.paused ? '已暂停' :
      visible?.pending && !state.active ? '正在连接' : '现在播放')
    const clip = has && state.length > 0 && state.length <= 32 &&
      (state.preview || (track === chosen && sample) || track?.duration > state.length+3 ||
       (!state.ref && shelfState.rights === 'subscription'))
    nodes.preview.hidden = !clip || !!picking
    nodes.status.parentElement.hidden = nodes.preview.hidden && !picking && !skipping
    label(nodes.title,picking?.title || state.title || skipping?.origin.title || (has ? 'Apple Music' : '还没选歌'))
    const byline = picking ? [visible?.choice ? '正在连接' : handoff ? '正在同步' : '正在载入',picking.subtitle].filter(Boolean).join(' · ') :
      state.artist || (has ? '' : '从列表选择，或搜索喜欢的音乐')
    label(nodes.artist,skipping?.label || byline)
    focus.update(state,busy || !!skipping,picking,queue.jumping || !!skipping)
    nodes.info.disabled = nodes.deck.disabled
    showJacket()
    attr(nodes.toggle,'aria-label',state.playing ? '暂停' : '播放')
    nodes.toggle.disabled = busy || !!handoff || (!!skipping && !state.playing) || !state.canToggle
    nodes.previous.disabled = transportBusy() || !state.canPrevious
    nodes.next.disabled = transportBusy() || !state.canNext
    nodes.account.disabled = busy
    nodes.search.disabled = opening
    nodes.stopPlayer.disabled = nodes.exit.disabled = busy || !state.active
    nodes.back.disabled = opening
    nodes.refresh.disabled = busy || !!(visible?.pending && !visible.rows.length)
    nodes.all.disabled = busy || !visible?.rows.some(row=>row.available)
    // A slow MusicKit start reserves the player, never the scroll surface.
    attr(nodes.deck,'aria-busy',!!picking || !!skipping)
    progress()
    audioLevel()
    highlight()
  }
  const highlights = new WeakMap()
  function highlight() {
    const track = handoff ? null : selected()
    const proposed = requested()
    for (const [i,b] of pool) {
      const row = visible.rows[i]
      const active = row === track
      const waiting = proposed === row
      const flags = (active ? 1 : 0) | (waiting ? 2 : 0) | (active && state.playing ? 4 : 0)
      if (highlights.get(b)===flags) continue
      highlights.set(b,flags)
      b.classList.toggle('now',active)
      b.classList.toggle('waiting',waiting)
      attr(b,'aria-current',active)
      const glyph = waiting || (active && state.playing) ? 'wave' : row.type==='songs'?'play':'forward'
      if (b.dataset.glyph !== glyph) {
        b.dataset.glyph = glyph
        const svg = b.lastElementChild.firstElementChild
        svg.setAttribute('class','mu-'+glyph)
        svg.firstElementChild.setAttribute('d',paths[glyph])
      }
    }
  }
  function cacheSongs(page=visible) {
    if (!state?.playerId || page?.kind!=='songs' || page.code!=='ok' ||
        !shelfState.signed || shelfState.rights!=='ok' || !shelfState.region) return
    rememberLibrary({...state,region:shelfState.region},page)
  }
  function render({state:next,phase:progressState,error,retryPage}) {
    const changedPlayer = state?.playerId!==next.playerId
    if (handoff && (matches(handoff.row,next) || (changedPlayer && state?.playerId) ||
        !next.available || error || progressState==='opening')) clearHandoff()
    if (state?.playerId && changedPlayer) {
      forgetLibrary()
      chosen=null
      sample=false
      if (visible) shelf.reset()
    }
    const arrived = skipping && (skipDone(next) || error || progressState==='opening')
    if (arrived) clearSkip()
    const changed = arrived || !state || !sameTrack(state,next)
    const levelChanged = state && state.volume!==next.volume
    if (!changedPlayer && levelChanged && state.volume!==null && !opening && !account &&
        !focus.expanded && volume===null && !view.classList.contains('mu-loudness')) showLevel(next.volume)
    else if (changedPlayer || next.volume===null) showLevel(null)
    // The one-second playhead updates must not touch rows or other buttons.
    if (!changed && !changedPlayer && progressState==='ready' && phase==='ready' && !error && !lastError &&
        !['active','playing','paused','preview','cover','canToggle','canSeek','hasTrack','canNext',
          'canPrevious','available'].some(k=>state[k]!==next[k])) {
      state = next
      if (levelChanged) {
        if (next.volume===null) cancelVolume()
        audioLevel()
      }
      focus.update(next,gated() || !!skipping,requested(),queue.jumping || !!skipping)
      progress()
      return
    }
    state = next
    if (changedPlayer && next.playerId) cacheSongs()
    phase = progressState
    pending = phase === 'control'
    opening = phase === 'opening' || phase === 'cancelling'
    if (changed || pending || opening || !state.canSeek) cancelSeek()
    if (changedPlayer || opening || state.volume === null) cancelVolume()
    if (error && error !== lastError && !retryPage) host.toast(error)
    authError = retryPage ? error : ''
    lastError = error
    showPlay()
    showAccount()
  }
  function showAccount() {
    const {signed,region,rights,subscriptionActive} = shelfState
    const place = market(region || '')
    label(nodes.region,signed === false ? '登录' : place ? place+'账户' : '账户')
    nodes.overlay.hidden = !opening && !account
    nodes.navigation.inert = !nodes.overlay.hidden || focus.expanded
    view.querySelector('.mu-main').inert = !nodes.overlay.hidden
    if (nodes.overlay.hidden) return
    nodes.exit.hidden = nodes.dismiss.hidden = nodes.check.hidden = nodes.authorize.hidden = opening
    nodes.cancel.hidden = !opening
    nodes.cancel.disabled = phase === 'cancelling'
    nodes.check.disabled = !!visible?.pending && visible.tab === 'library'
    label(nodes.authLabel,state.playing?'暂停并登录':signed ? '其他账户登录' : '前往登录')
    label(nodes.accountTitle,opening ? (phase === 'cancelling' ? '正在取消…' : '正在打开 Apple 登录页…') :
      signed ? (place ? place+' · 已登录' : '已登录') : signed === false ? '尚未登录' : 'Apple Music 账户')
    const detail = subscriptionActive === false ? 'Apple 未识别到有效订阅。请核对 iPhone 的家人共享和「媒体与购买项目」账户。' :
      subscriptionActive === true ? '订阅有效。请确认 iPhone 的「同步资料库」已开启，再检查一次。' :
      rights==='subscription' ? 'Apple 暂未允许本次访问。可保留当前登录，再检查一次。' :
      signed ? '音响会继续使用当前登录。只有更换账户时才需要打开登录页。' :
      signed === false ? '登录后，音响会在本机保留登录状态。' : '可先检查资料库，音响会自动沿用已有登录。'
    label(nodes.accountInfo, opening ? '在 Apple 官方页面完成登录后，点顶部的「播放面板」返回。' : authError || detail)
  }

  // Keep only a small window of decoded artwork in the DOM. The scrollable
  // extent includes every row, including while the next block is loading.
  function rows(prepare = false) {
    if (!visible) return
    // Keep the current row textures while they cover the next frame.
    // Rebalance the overscan at rest. A fling can still recycle rows
    // as soon as the viewport would leave the painted range.
    if (!prepare && scroll.moving && last>first &&
        scroll.top>=extent(first) && scroll.top+viewport<=extent(last)) return
    const [from,end] = windowFor(scroll.top,visible.rows.length,prepare ? null : first,pitch,columns,viewport)
    if (first===from && (last===end || (!prepare && last>=12 && scroll.top+viewport+200<extent(last)))) return
    first = from
    last = end
    const reuse = []
    for (const [i,b] of pool) {
      if (i>=first && i<end) continue
      reuse.push(b)
      pool.delete(i)
    }
    for (let i=first;i<end;i++) {
      if (pool.has(i)) continue
      const b = makeRow(visible.rows[i],i,reuse.pop())
      highlights.delete(b)
      positionRow(b,i)
      pool.set(i,b)
      if (!b.parentNode) nodes.rows.append(b)
    }
    for (const b of reuse) b.remove()
    highlight()
  }
  function updateTail() {
    nodes.rows.style.height = extent(visible.rows.length)+'px'
    footer(visible)
    dirtyTail = false
  }
  function scrolled(y) {
    if (!visible || signal.aborted) return
    if (dirtyTail && y+viewport+90 >= inherited) updateTail()
    rows()
    loadAhead(y)
    if (!scroll.moving) scheduleCovers(155)
  }
  function prepareRows(coverDelay=95) {
    if (!visible || signal.aborted || scroll.moving || focus.expanded || isActive()) return
    if (dirtyTail) updateTail()
    rows(true)
    for (const [i,node] of pool) {
      const row = visible.rows[i]
      if (row?.cover && !node.firstElementChild.querySelector('img')) fillCover(node.firstElementChild,row)
    }
    scheduleCovers(coverDelay)
  }
  function released(y) {
    loadAhead(y)
    clearTimeout(settle)
  }
  function rested() {
    clearTimeout(settle)
    settle = setTimeout(()=>prepareRows(0),32)
  }
  // Prime one extra page while the user reads the first. Playback has
  // its own lane. Never prime cached rows before Apple verifies them,
  // or walk the entire library.
  let warmTimer
  function primeRows(page) {
    clearTimeout(warmTimer)
    if (!page || page.cached || page.kind!=='songs' || page.parent || page.pending ||
        page.code!=='ok' || !page.more || page.batches.length!==1 || !page.rows.length) return
    warmTimer = setTimeout(()=>{
      if (signal.aborted || visible!==page || document.hidden || account || transportBusy() ||
          focus.expanded || scroll.moving || page.pending || page.batches.length!==1 ||
          document.documentElement.matches('.covered,.dimmed')) return
      shelf.more()
    },350)
  }
  signal.addEventListener('abort',()=>clearTimeout(warmTimer),{once:true})
  function loadAhead(y) {
    if (!visible || !y || visible.code!=='ok' || !visible.more || visible.pending || signal.aborted) return
    // A Tauri round trip can stall GTK while it processes the reply. Prefer
    // the end of the gesture unless the viewport would reach the footer first.
    const lead = scroll.dragging || isActive() ? 64 : 980
    if (y+viewport+lead >= extent(visible.rows.length)) shelf.more()
  }
  function table(data) {
    const {page,rights,signed,query} = data
    const switching = page !== visible
    const revoked = data.accessRevision!==shelfState.accessRevision || signed===false ||
      (shelfState.region && shelfState.region!==data.region) ||
      ['login','denied','subscription','missing'].includes(page?.code)
    const restored = switching && visible?.cached && visible.cached.tag===page?.tag
    if (switching && visible) {
      visible.scroll = scroll.top
      if (restored) page.scroll = visible.scroll
    }
    if (revoked) {
      parked.clear()
      forgetLibrary()
      chosen = null
      sample = false
    } else if (switching) cacheSongs()
    const selecting = !!(shelfState.selection || data.selection)
    const started = !shelfState.selection && data.selection
    if (started || revoked) {
      clearHandoff()
      clearSkip()
    }
    shelfState = data
    nodes.cached.hidden = !page?.cached
    nodes.refresh.hidden = !!page?.cached
    if (page?.cached) {
      label(nodes.cached,page.choice ? '连接后播放 · 再点取消' : '本机缓存 · 正在同步')
      if (!switching) { showPlay(); return }
    }
    // The selected row is already mounted. Publish its pending state
    // without synchronously laying out the footer and reading the viewport.
    if (started && !switching && !revoked && !account) {
      clearTimeout(settle)
      showPlay()
      return
    }
    // First reads fill the same page in place, even without any thumbnails.
    if (!revoked && (switching || (page?.revision===1 && !page.pending && !selecting))) cacheSongs(page)
    // A prefetch changes the scroll limit, not the visible page. Avoid
    // rebuilding controls, forcing layout or decoding a batch under a finger.
    if (!switching && !selecting && !account && page?.rows.length && (page.pending || loadingTail)) {
      loadingTail = page.pending
      if (!dirtyTail) inherited = parseInt(nodes.rows.style.height,10)
      dirtyTail = true
      const tail = !!(page.pending || page.more || page.code!=='ok')
      scroll.resize(extent(page.rows.length)+(tail?82:0)-viewport)
      if (!page.pending && !nodes.all.hidden && nodes.all.disabled && !gated() && page.rows.some(row=>row.available))
        nodes.all.disabled = false
      if (!page.pending && !scroll.moving) prepareRows()
      else if (scroll.top+viewport+90>=inherited) {
        updateTail()
        rows()
      }
      return
    }
    loadingTail = dirtyTail = false
    if (switching) {
      stopScroll()
      switchRows(page,revoked)
      visible = page
      nodes.filters.replaceChildren()
      if (page?.tab==='search' && !page.item) {
        for (const [key,text] of Object.entries(groups.search)) {
          const b = document.createElement('button')
          b.dataset.scope = key
          b.textContent = text
          attr(b,'aria-pressed',key === page.kind)
          nodes.filters.append(b)
        }
      }
      let top = page
      while (top?.parent) top = top.parent
      for (const b of nodes.scopes.children) attr(b,'aria-pressed',b.dataset.scope===top?.kind)
      const title = top?.tab==='search' ? query : groups[top?.tab]?.[top?.kind]
      label(nodes.sectionTitle,title || '资料库')
      nodes.sectionTitle.hidden = !!page?.item
      nodes.filters.hidden = !nodes.filters.childElementCount
      if (page && !restored && !focus.expanded) motion.browse(page.item && page.parent ? 1 : 0)
    }
    for (const tab of tabs) {
      attr(tab,'aria-pressed',tab.dataset.tab===page?.tab)
      if (tab.dataset.tab === 'search') tab.hidden = !query
    }
    label(nodes.term,query || '')
    nodes.search.classList.toggle('active',page?.tab==='search')
    if (page) {
      const detail = !!page.item
      const message = page.kind==='charts' && (rights==='subscription' || signed===false)
      nodes.detail.hidden = !detail
      const songs = page.rows.some(row=>row.available && row.type==='songs')
      nodes.all.hidden = !!page.cached || (detail ? page.item.type==='artists' : !songs)
      label(nodes.playLabel,detail ? '播放全部' : '播放')
      attr(nodes.all,'aria-label',detail ? '播放全部' : '从列表第一首开始播放')
      nodes.notice.hidden = !message
      nodes.bar.hidden = nodes.filters.hidden && !message
      if (detail) {
        label(nodes.heading,page.item.title)
      }
      if (message) {
        label(nodes.reason, signed===false ? '登录后可检查资料库' :
          data.subscriptionActive === false ? '未识别到订阅 · 当前仅可试听' :
          data.subscriptionActive === true ? '已订阅 · 资料库暂不可用' : '资料库暂未获授权')
        label(nodes.verify, signed===false ? '登录' : '重试资料库')
      }
      updateTail()
      viewport = nodes.list.clientHeight
      scroll.resize(extent(page.rows.length) + (nodes.footer.hidden ? 0 : nodes.footer.offsetHeight) - viewport)
      if (switching) scroll.to(page.scroll)
      else rows()
    } else nodes.footer.hidden = nodes.bar.hidden = true
    showPlay()
    showAccount()
    // A thumbnail reply can complete while play owns the first frame.
    // Apply any deferred images once the selection finishes, even on error.
    if (selecting && !data.selection) prepareRows()
    else scheduleCovers()
    primeRows(page)
  }
  function footer(page) {
    const empty = !page.rows.length
    let problem = errors[page.code]
    if (page.code === 'subscription') {
      const retry = shelfState.checkingAgain || page.rechecking ? '本页会自动重试。' : '可用当前登录重试。'
      if (shelfState.subscriptionActive === false)
        problem = ['Apple 未识别到有效订阅', '请核对 iPhone 的家人共享。' + retry]
      else if (shelfState.subscriptionActive === true)
        problem = page.tab === 'history' ?
          ['已订阅，播放记录暂不可用', 'Apple 暂未开放播放记录。'] :
          ['已订阅，资料库暂不可用', '请核对「同步资料库」。' + retry]
    }
    const waiting = page.pending && !page.rechecking
    const login = page.code==='login' && !waiting
    const more = !!page.more && !problem && !waiting
    const box = nodes.footer
    box.hidden = !(empty || waiting || more || problem)
    if (box.hidden) return
    box.classList.toggle('compact',!empty)
    box.classList.toggle('waiting',waiting)
    nodes.retry.hidden = waiting || more || login || (!problem && !empty)
    nodes.retry.disabled = page.pending
    nodes.login.hidden = !login
    nodes.more.hidden = !more
    nodes.symbol.hidden = !empty
    const heading = waiting ? (empty ? page.tab==='search' ? '正在搜索…' : page.tab==='library' ?
      '正在读取资料库…' : '正在载入…' : '正在加载更多…') : problem?.[0] || (more ? '' :
      page.tab==='search' ? '没有找到匹配的内容' : '这里还没有音乐')
    label(nodes.summary,heading)
    label(nodes.hint,!empty || waiting || more ? '' : page.message || problem?.[1] ||
      (page.tab==='search' ? '试试艺人名或换个关键词。' : '可以换个分类或搜索歌曲。'))
    label(nodes.retryLabel,page.rechecking ? '正在检查…' : problem ?
      (page.code==='subscription' ? '重新检查' : '重试') : '刷新')
  }

  const session = createSession(host,render)
  const shelf = createShelf(host,table,(item,preview) => {
    waitForClock(item)
    chosen = item
    sample = preview
    void session.refresh()
  }, {foreground:()=>!signal.aborted && !document.hidden && !account && !gated() && !state.playing &&
    !document.documentElement.matches('.covered,.dimmed')})
  function checkLibrary() {
    account = false
    showAccount()
    shelf.open('songs')
  }
  async function authorize() {
    if (gated()) return
    if (state.playing) {
      if (!account) { account=true; showAccount(); return }
      if (!state.canToggle || !await session.control('toggle') || state.playing) {
        if (!signal.aborted) host.toast('未确认暂停，请核对播放状态后再试')
        return
      }
      if (signal.aborted || !account) return
    }
    account = false
    chosen = null
    sample = false
    forgetLibrary()
    shelf.reset()
    await session.browse('home')
    if (signal.aborted) return
    if (authError) { account = true; showAccount() }
    if (!state.playing) shelf.start()
    else host.toast('网页正在播放。暂停后点资料库，即可在本机选歌。')
  }
  async function search() {
    if (signal.aborted || opening) return
    stopScroll()
    try {
      const phrase = await host.edit({mode:'music',title:'搜索 Apple Music',
        initial:shelfState.query || ''})
      if (!signal.aborted && phrase?.trim()) shelf.open('find',phrase.trim().replace(/\s+/g,' '))
    } catch (e) { if (!signal.aborted) host.toast(e.message) }
  }
  function tab(key) {
    if (key === 'search') shelf.open(shelfState.searchKind,shelfState.query)
    else shelf.open(key === 'library' ? shelfState.libraryKind : key)
  }
  function choose(i) {
    const row = visible?.rows[Number(i)]
    if (!row || opening) return
    if (row.type==='songs' && gated()) {
      if (isActive() && row!==shelfState.selection) host.toast('正在切歌，请稍候')
      return
    }
    if (handoff?.row===row) return
    if (!handoff && row.type === 'songs' && row===selected() && state.canToggle) return toggle()
    if (row.type === 'songs') { stopScroll(); cancelSeek(); cancelVolume() }
    shelf.enter(row)
  }
  function popVolume(open) {
    showLevel(null)
    view.classList.toggle('mu-loudness',open)
    attr(nodes.levelToggle,'aria-expanded',open)
    if (!open) cancelVolume()
  }
  function drawer(open) {
    nodes.shade.hidden = !open
    view.classList.toggle('mu-nav-open',open)
    attr(nodes.menu,'aria-expanded',open)
    if (open) popVolume(false)
  }
  view.addEventListener('pointerdown',event=>{
    if (view.classList.contains('mu-loudness') &&
        !event.target.closest('[data-id=volumePanel],[data-id=levelToggle]')) popVolume(false)
  },{signal,capture:true})
  view.addEventListener('keydown',event=>{
    if (event.key!=='Escape' || (nodes.shade.hidden && !view.classList.contains('mu-loudness'))) return
    event.stopPropagation()
    popVolume(false)
    drawer(false)
  },{signal})
  const actions = {
    menu:()=>drawer(true), shade:()=>drawer(false),
    info:focus.toggle,
    levelToggle:()=>popVolume(!view.classList.contains('mu-loudness')),
    deck:focus.toggle, lyrics:focus.lyrics, showQueue:focus.queue,
    back:()=>host.go('home'), stopPlayer:()=>actions.exit(), exit:()=>{forgetLibrary(); return session.control('stop')}, search,
    account:()=>{account = true; lastFocus = document.activeElement; showAccount(); nodes.dismiss.focus()},
    dismiss:()=>{account = false; showAccount(); lastFocus?.focus(); scheduleCovers()},
    check:checkLibrary, authorize, login:authorize, cancel:session.cancelOpen,
    refresh:()=>visible ? shelf.retry() : shelf.start(), retry:shelf.retry, more:shelf.more, parent:shelf.back,
    verify:()=>shelfState.signed===false ? authorize() : checkLibrary(),
    all:()=>{ if (!gated()) shelf.play(visible?.item || visible?.rows.find(r=>r.type==='songs' && r.available)) },
    previous:()=>skip('previous'), toggle, next:()=>skip('next'),
    softer:()=>session.control('volumeDown'),
    louder:()=>session.control('volumeUp'),
  }
  view.addEventListener('click', e => {
    if (e.target === nodes.overlay && account && !opening) return actions.dismiss()
    const b = e.target.closest('button')
    if (!b || b.disabled || b.closest('[hidden],[inert]') || b.closest('[data-id=queueStrip]')) return
    const {tab:key, scope, position, id} = b.dataset
    if (visible?.choice && position===undefined) shelf.cancelChoice()
    if (!nodes.shade.hidden && (key || scope || id==='account' || id==='search')) drawer(false)
    if (key) tab(key)
    else if (scope) shelf.open(scope,b.closest('[data-id=filters]') ? shelfState.query : '')
    else if (position !== undefined) choose(position)
    else if (Object.hasOwn(actions,id)) actions[id]()
  }, {signal})
  session.refresh(true,initial).then(landing=>{
    if (signal.aborted || visible) return
    if (state.available) shelf.start(recallLibrary(state),!state.active && landing)
    else if (host.local) {
      label(nodes.summary,'Mac 离线资料库')
      label(nodes.hint,state.hint)
      nodes.footer.hidden=false
    } else host.toast(state.hint || '暂时无法连接播放器')
  })
  return () => {
    if (visible && !opening && !pending) {
      visible.scroll=scroll.top
      cacheSongs()
    }
    clearTimeout(settle)
    clearTimeout(coverTimer)
    listeners.abort()
    parked.clear()
    shelf.close()
    session.close()
    cancelSeek()
    cancelVolume()
  }
}
