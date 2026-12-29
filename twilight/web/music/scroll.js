// X08C sends absolute mouse coordinates. Drive one composited layer per
// animation frame, including inertia. No geometry queries in the drag loop.
const clamp = (n, max) => Math.min(Math.max(n,0),max)
// Keep complete tile rows, including one on either side of the viewport.
// Pitch is the pixel height of a line, not the number of covers in it.
export function windowFor(top, count, start = 0, height = 100, columns = 1, viewport = 600) {
  const row = Math.floor(top/height)
  const visible = Math.ceil(viewport/height)+1
  if (columns>1) {
    const rows = Math.max(visible+2,Math.floor(18/columns))
    const keep = start!==null && row>=start/columns+1 && row+visible<=start/columns+rows-1
    const first = keep ? start/columns : Math.max(0,row-1)
    const from = Math.min(first,Math.max(0,Math.ceil(count/columns)-rows))*columns
    return [from,Math.min(count,from+columns*rows)]
  }
  const capacity = Math.max(19,visible+7)
  const margin = visible>=9 ? 4 : 5
  const first = start===null || row<start+2 || row+visible+1>start+capacity ? Math.max(0,row-margin) : start
  const from = Math.min(first,Math.max(0,count-capacity))
  return [from,Math.min(count,from+capacity)]
}

export function scrollArea(box, layer, signal, moved, manual = () => {}, release = () => {}, rested = () => {}, highlight) {
  let frame = 0, last = 0, velocity = 0, target = 0, y = 0, maximum = 0
  let touch = null, suppress = false, smooth = null
  const opts = {signal}
  const request = () => { if (!frame) frame = requestAnimationFrame(draw) }
  function releasePress() {
    if (!touch?.pressed) return
    if (touch.overlay) highlight(null)
    else touch.pressed.classList.remove('pressed')
    touch.pressed = null
  }
  function stop() {
    releasePress()
    cancelAnimationFrame(frame)
    frame = velocity = 0
    target = y
    smooth = null
    const id = touch?.id
    touch = null
    if (id != null && box.hasPointerCapture?.(id)) box.releasePointerCapture(id)
  }
  function show(next) {
    y = Math.round(clamp(next,maximum))
    layer.style.transform = 'translate3d(0,'+(-y)+'px,0)'
    moved(y)
  }
  function draw(now) {
    frame = 0
    if (smooth) {
      const t = clamp((now-smooth.at)/smooth.ms,1)
      target = smooth.end + (smooth.start-smooth.end)*(1-t)**3
      if (t >= 1) smooth = null
    } else if (!touch && velocity) {
      const dt = clamp(now-last,55)
      // Keep long flings, then let a gentle release slow to a complete
      // stop. Integrate the last partial frame without reversing direction.
      const speed = Math.abs(velocity)
      if (speed < .24) {
        const next = Math.max(0,speed-dt*.0012)
        target += Math.sign(velocity)*(speed+next)*.5*Math.min(dt,speed/.0012)
        velocity = Math.sign(velocity)*next
      } else {
        const decay = Math.exp(-dt/280)
        target += velocity*280*(1-decay)
        velocity *= decay
      }
      if (target<=0 || target>=maximum) velocity = 0
    }
    last = now
    target = clamp(target,maximum)
    if (Math.round(target)!==y) show(target)
    if (velocity || smooth) request()
    else if (!touch) rested()
  }
  function to(next, ms = 0) {
    stop()
    target = clamp(next,maximum)
    if (ms && Math.abs(y-target)>2 && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      smooth = {at:performance.now(),start:y,end:target,ms}
      request()
    } else show(target)
  }
  function resize(value) {
    maximum = Math.max(0,value)
    if (y>maximum) to(maximum)
  }
  box.addEventListener('pointerdown', e=>{
    if (touch || e.button || e.isPrimary===false) return
    suppress = Math.abs(velocity)>.09
    stop()
    // Give immediate feedback without starting playback on a drag or the
    // first touch used only to stop inertia. Playback still requires click.
    const pressed = !suppress && e.target?.closest?.('.mu-entry:enabled')
    const overlay = pressed && highlight?.(pressed,y)
    if (pressed && !overlay) pressed.classList.add('pressed')
    touch = {pressed,overlay,id:e.pointerId, origin:y, start:e.clientY, prev:e.clientY, time:e.timeStamp, speed:0, moved:false}
  },opts)
  box.addEventListener('pointermove', e=>{
    if (e.pointerId!==touch?.id) return
    const delta = touch.start-e.clientY
    const first = !touch.moved
    if (first) {
      if (Math.abs(delta)<7) return
      releasePress()
      suppress = touch.moved = true
      box.setPointerCapture(e.pointerId)
      manual()
    }
    if (e.cancelable) e.preventDefault()
    const dt = e.timeStamp-touch.time
    if (dt>=5) {
      const v = Math.max(-3.5,Math.min(3.5,(touch.prev-e.clientY)/dt))
      touch.speed = dt>100 || touch.speed*v<0 ? v : .55*touch.speed+.45*v
      touch.prev = e.clientY
      touch.time = e.timeStamp
    }
    target = touch.origin+delta
    // A steady stream of LCD-rate samples already arrives once per frame.
    // Submit immediately instead of waiting for another WebKit tick. Faster
    // bursts still share one pending animation frame and use its latest y.
    if (!frame && dt>=16) {
      if (Math.round(clamp(target,maximum))!==y) show(target)
    } else request()
  },opts)
  box.addEventListener('pointerup', e=>{
    if (e.pointerId!==touch?.id) return
    releasePress()
    const drag = touch
    touch = null
    if (!drag.moved) { if (suppress) rested(); return }
    if (e.timeStamp-drag.time<90 && Math.abs(drag.speed)>.13) velocity = drag.speed
    last = performance.now()
    request()
    release(y)
  },opts)
  box.addEventListener('pointercancel',stop,opts)
  box.addEventListener('lostpointercapture',e=>{ if (touch?.id===e.pointerId) stop() },opts)
  box.addEventListener('click',e=>{
    if (suppress && e.detail) { e.preventDefault(); e.stopImmediatePropagation() }
    suppress = false
  },{signal,capture:true})
  box.addEventListener('wheel',e=>{
    e.preventDefault()
    const base = smooth || velocity ? y : target
    stop()
    manual()
    target = base + e.deltaY*(e.deltaMode===1 ? 40 : e.deltaMode===2 ? 430 : 1)
    request()
  },{signal,passive:false})
  box.addEventListener('keydown',e=>{
    const values = {Home:0,End:maximum,ArrowUp:y-100,ArrowDown:y+100,PageUp:y-420,PageDown:y+420}
    if (!Object.hasOwn(values,e.key)) return
    e.preventDefault()
    manual()
    to(values[e.key],230)
  },opts)
  signal.addEventListener('abort',stop,{once:true})
  return {
    to,stop,resize,
    get top(){return y},
    get dragging(){return !!touch},
    get moving(){return !!touch || !!velocity || !!smooth}
  }
}
