// Start on the already painted jacket. Bring the real player into the
// same timeline once the cover is moving, so layout and the last part
// of the flight overlap instead of serializing two frames of work.
export function playerMotion(view, nodes, signal) {
  const prefersLess = matchMedia('(prefers-reduced-motion: reduce)')
  const active = new Map()
  const deck = nodes.deck
  const player = deck.parentElement
  const translate = (x,y) => 'translate3d('+x+'px,'+y+'px,0)'
  let flight, dock, intercepted = false

  function cancelFlight(commit=false) {
    if (!flight) return
    const f=flight
    flight=null
    clearTimeout(f.handoff)
    f.column?.cancel()
    f.animation.cancel()
    deck.classList.remove('mu-travel')
    if (commit && !f.back && !f.column && !signal.aborted) f.apply()
  }
  function stop() {
    cancelFlight()
    for (const animation of active.values()) animation.cancel()
    active.clear()
    deck.style.removeProperty('transform')
  }
  function play(el,frames,duration) {
    if (prefersLess.matches || signal.aborted || !el.animate) return
    active.get(el)?.cancel()
    const a = el.animate(frames,{duration,easing:'cubic-bezier(.31,.12,.26,1)'})
    active.set(el,a)
    const release = ()=>{
      if (active.get(el)===a) active.delete(el)
    }
    a.onfinish = a.oncancel = release
    return a
  }
  function pull(amount) {
    if (prefersLess.matches) return
    const distance = Math.sign(amount)*Math.min(90,Math.abs(amount)*.6)
    if (!flight) deck.style.transform = translate(0,distance)
  }
  function release() {
    const transform = deck.style.transform
    if (!transform) return
    deck.style.removeProperty('transform')
    play(deck,[{transform},{transform:'none'}],190)
  }
  function capture() {
    // Read the current pose before cancelling a spring or reversing a flight.
    const before = prefersLess.matches ? null : deck.getBoundingClientRect()
    stop()
    return before
  }
  function reverse() {
    if (flight.column) {
      // Close from the visible pose even if the column is still moving.
      const previous=flight
      previous.close()
      if (flight===previous) cancelFlight()
      return
    }
    flight.back=!flight.back
    flight.animation.reverse()
  }
  function travel(was,now,apply,close) {
    let interrupted
    if (flight) {
      if (!flight.column && now===flight.target) { reverse(); return true }
      interrupted=deck.getBoundingClientRect()
      cancelFlight()
    }
    if (prefersLess.matches || signal.aborted || !deck.animate || nodes.jacket.hidden ||
        !nodes.jacket.naturalWidth) return false
    const opening=!was && now==='art'
    if (!opening && !(was==='art' && !now && dock)) return false
    const before=interrupted || capture()
    const base=deck.getBoundingClientRect()
    if (!was) dock=base
    const end=was ? dock : nodes.centerPose.getBoundingClientRect()
    if (!base.width || !end.width) return false
    function pose(rect,origin=base,offset=0) {
      const x=(rect.left+rect.right-origin.left-origin.right)/2
      const y=(rect.top+rect.bottom-origin.top-origin.bottom)/2-offset
      return {transform:translate(x,y)+' scale('+rect.width/origin.width+')'}
    }
    if (!nodes.status.parentElement.hidden) deck.classList.add('mu-travel')
    const timing={duration:340,easing:'cubic-bezier(.36,.25,.34,.94)',fill:'both'}
    const animation=deck.animate([pose(before),pose(end)],timing)
    const f={animation,apply,close,before,target:now,opening,back:false}
    flight=f
    if (opening && close && animation.effect?.setKeyframes) {
      // Use WebKit's clock, not a guessed finish time. A paused, interrupted
      // or backgrounded animation can always use the normal finish path.
      f.handoff=setTimeout(()=>{
        if (flight!==f || f.back || animation.playState!=='running' ||
            animation.startTime==null || animation.currentTime<135) return
        apply()
        if (flight!==f) return
        const lift=before.bottom-end.bottom
        animation.effect.setKeyframes([pose(before,end,lift),pose(end,end)])
        f.column=player.animate([{transform:translate(0,lift)},{transform:translate(0,0)}],timing)
        f.column.startTime=animation.startTime
      },190)
    }
    animation.finished.then(
      ()=>{if (flight?.animation===animation) cancelFlight(true)},
      ()=>{if (flight?.animation===animation) cancelFlight()}
    )
    return true
  }
  function present(before,was,now) {
    if (!before?.width || signal.aborted || !deck.animate) return
    const end=deck.getBoundingClientRect()
    if (!end.width) return
    const dx=(before.left+before.right-end.left-end.right)/2
    const dy=(before.top+before.bottom-end.top-end.bottom)/2
    const ratio=before.width/end.width
    if (Math.abs(dx)+Math.abs(dy)<.5 && Math.abs(ratio-1)<.01) return
    if (was && now && Math.abs(ratio-1)<.01) {
      play(player,[{transform:translate(dx,dy)},{transform:'none'}],235)
      return
    }
    const transform=translate(dx,dy)+' scale('+ratio+')'
    play(deck,[{transform},{transform:translate(0,0)+' scale(1)'}],290)
  }
  // Reverse a second press on the moving cover or its original position.
  view.addEventListener('pointerdown',event=>{
    intercepted=false
    if (!flight || event.button || event.isPrimary===false || flight.animation.playState==='finished') return
    const {before} = flight
    const original = event.clientX>=before.left && event.clientX<=before.right &&
      event.clientY>=before.top && event.clientY<=before.bottom
    if (!original && !deck.contains(event.target) && !nodes.closeLyrics.contains(event.target) &&
        !nodes.info.contains(event.target)) return
    intercepted=true
    event.preventDefault()
    event.stopImmediatePropagation()
    reverse()
  },{capture:true,signal})
  view.addEventListener('click',event=>{
    if (event.detail && intercepted) {
      intercepted=false
      event.preventDefault()
      event.stopImmediatePropagation()
    }
  },{capture:true,signal})
  view.addEventListener('keydown',event=>{
    if (event.key==='Escape' && flight?.opening && !flight.back) {
      event.preventDefault()
      event.stopImmediatePropagation()
      reverse()
    }
  },{capture:true,signal})
  function browse(direction) {
    play(nodes.list,[{transform:translate(direction ? 12 : 0,direction ? 0 : 6)},
      {transform:'none'}],170)
  }
  function jacket() {
    if (!flight && !active.has(deck)) play(nodes.jacket,[{opacity:.55},{opacity:1}],160)
  }
  function settle() {
    dock=null
    cancelFlight(true)
    stop()
  }
  window.addEventListener('resize',settle,{signal})
  prefersLess.addEventListener('change',settle,{signal})
  signal.addEventListener('abort',stop,{once:true})
  return {travel,cancelFlight,capture,present,browse,jacket,pull,release,stop}
}
