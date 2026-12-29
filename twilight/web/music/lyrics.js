import {scrollArea} from './scroll.js'

// Apple can time two singers to the same instant. Keep both visible together.
export function groupLines(lines, length) {
  if (!Array.isArray(lines) || !lines.length) return []
  const groups = []
  const valid = lines.filter(line=>Array.isArray(line) && line.length===2 &&
    Number.isInteger(line[0]) && line[0]>=-1 && typeof line[1]==='string' && line[1].trim())
  const timed = valid.every(([ms],i)=>ms>=0 && ms<=length*1000+1000 &&
    (!i || ms>=valid[i-1][0]))
  for (const [start,text] of valid) {
    const ms=timed ? start : -1
    const last = groups.at(-1)
    if (timed && last?.ms===ms && last.text.length<4096) last.text += '\n'+text
    else groups.push({ms,text})
  }
  return groups
}

export function lineAt(lines, ms) {
  if (!lines.length || lines[0].ms<0) return -1
  let lo = 0, hi = lines.length
  while (lo<hi) {
    const mid = (lo+hi)>>>1
    if (lines[mid].ms<=ms) lo = mid+1
    else hi = mid
  }
  return lo-1
}

export function createLyrics(nodes, signal, seek) {
  let lines = [], centers = [], current = -1
  const pageSize = 96
  let first = 0, rendered = 0, canSeek = false
  let manual = false, nextTimer = 0, mounted = false
  const timed = () => lines.length && lines[0].ms>=0
  const area = scrollArea(nodes.verseBox,nodes.lines,signal,()=>{},hold)
  function hold() {
    if (!timed()) return
    manual = true
    nodes.follow.hidden = false
  }
  function slot(i) { return i-first+Number(first>0) }
  function visible(i) { return i>=first && i<first+pageSize }
  function center(immediate = false) {
    if (manual || area.dragging || !timed()) return
    const index = Math.max(0,current)
    if (!visible(index)) return draw(index)
    const top = centers[slot(index)]
    if (Number.isFinite(top)) area.to(top,immediate ? 0 : 440)
  }
  function follow() {
    nodes.follow.hidden = true
    manual = false
    center()
  }
  function activate(index, snap) {
    if (current === index && !snap) return
    if (visible(current)) nodes.lines.children[slot(current)]?.removeAttribute('aria-current')
    current = index
    if (visible(index)) nodes.lines.children[slot(index)]?.setAttribute('aria-current','true')
    center(snap)
  }
  function tick(state, snap = false) {
    clearTimeout(nextTimer)
    if (!mounted || !timed()) return
    const index = lineAt(lines,state.positionMs)
    activate(index,snap)
    if (!state.playing) return
    // Never run a free clock past a stall. Only interpolate the remainder of
    // one sampled interval, then wait for another confirmed playback event.
    const start = performance.now()
    function schedule(i) {
      if (!lines[i] || lines[i].ms-state.positionMs>1100) return
      const delay = lines[i].ms-state.positionMs-(performance.now()-start)
      nextTimer = setTimeout(()=>{
        if (!mounted || signal.aborted || document.hidden || document.documentElement.matches('.covered,.dimmed')) return
        activate(i,false)
        schedule(i+1)
      },Math.max(0,delay))
    }
    schedule(index+1)
  }
  function clear() {
    mounted = manual = false
    clearTimeout(nextTimer)
    area.stop()
    nodes.follow.hidden = true
    nodes.verseBox.hidden = true
    nodes.lines.replaceChildren()
    lines = []
    centers = []
    current = -1
  }
  function present(data, state) {
    clear()
    lines = data
    const sync = timed()
    nodes.verseBox.hidden = false
    nodes.verseBox.classList.toggle('plain',!sync)
    canSeek = state.canSeek
    current = sync ? lineAt(lines,state.positionMs) : -1
    draw(Math.max(0,current))
    if (sync) tick(state,true)
  }
  function extend(data,state) {
    if (!mounted) return present(data,state)
    const previous = rendered
    const saved=area.top
    lines=data
    if (first+pageSize>=previous) {
      draw(first)
      if (manual || !timed()) area.to(saved)
    }
    tick(state)
  }
  function draw(index) {
    rendered = lines.length
    first = Math.floor(index/pageSize)*pageSize
    const sync = timed()
    const fragment = document.createDocumentFragment()
    function link(to,label) {
      const button = document.createElement('button')
      button.textContent = label
      button.addEventListener('click',()=>{ hold(); draw(to) })
      fragment.append(button)
    }
    if (first) link(first-1,'↑ 上一页')
    for (let i=first;i<Math.min(first+pageSize,lines.length);i++) {
      const row = lines[i]
      const b = document.createElement(sync && canSeek ? 'button' : 'div')
      b.textContent = row.text
      if (current===i) b.setAttribute('aria-current','true')
      b.dir = 'auto'
      if (b.tagName==='BUTTON') b.dataset.verse = i
      fragment.append(b)
    }
    if (first+pageSize<lines.length) link(first+pageSize,'↓ 下一页')
    area.stop()
    nodes.lines.replaceChildren(fragment)
    mounted = true
    resize()
    if (!sync || manual) area.to(0)
  }
  function resize() {
    if (!mounted) return
    const sync = timed()
    const height = nodes.verseBox.clientHeight
    const anchor = Math.round(height*.43)
    nodes.lines.style.padding = sync ? anchor+'px 0 '+(height-anchor)+'px' : '50px 0'
    centers = [...nodes.lines.children].map(el=>el.offsetTop+el.offsetHeight/2-anchor)
    area.resize(nodes.lines.offsetHeight-height)
    if (sync) center(true)
  }
  nodes.lines.addEventListener('click', e=>{
    const hit = e.target.closest('[data-verse]')
    if (!hit || !mounted) return
    const line = lines[Number(hit.dataset.verse)]
    if (!line || line.ms<0) return
    if (seek(line.ms)) {
      manual = false
      nodes.follow.hidden = true
    }
  },{signal})
  nodes.follow.addEventListener('click',follow,{signal})
  signal.addEventListener('abort',clear,{once:true})
  return {present,extend,tick,clear,follow,resize}
}
