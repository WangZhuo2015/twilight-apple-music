import assert from 'node:assert/strict'
import test from 'node:test'
import {snapshot, sameTrack, playingRow, stamp, slider} from '../web/music/player.js'
import {createSession} from '../web/music/session.js'
import {createQueue} from '../web/music/queue.js'
import {listening} from '../web/music/listening.js'

const empty = {available: true, active: false, status: 'Stopped'}
const active = {...empty, active: true, status: 'Playing', title: '测试', length: 100,
  position: 25, volume: 50, canPause: true, canSeek: true}

function fixture() {
  let event, current
  const calls = [], routes = [], toasts = []
  const session = createSession({
    call: (op, args) => new Promise((resolve, reject) => calls.push({op, args, resolve, reject})),
    on: (name, fn) => {
      assert.equal(name, 'music.status')
      event = fn
      return () => { event = null }
    },
    go: route => routes.push(route),
    toast: message => toasts.push(message),
  }, data => { current = data })
  function next(name, args) {
    const c = calls.shift()
    assert.equal(c?.op, 'music.' + name)
    assert.deepEqual(c.args, args)
    return c
  }
  return {session, next, calls, routes, toasts, emit: data => event(data),
    event: () => event, view: () => current}
}

test('unavailable, inactive, paused and live sessions respect distinct capabilities', () => {
  const a = snapshot(active)
  assert.ok(a.canToggle && a.canSeek && !a.canNext && !a.canPrevious)
  assert.equal(snapshot({...active, status: 'Paused'}).canToggle, false)
  assert.equal(snapshot({...active, status: 'Paused', canPlay: true}).canToggle, true)
  const live = snapshot({...active, length: 0, volume: null})
  assert.ok(live.hasTrack && !live.canSeek)
  assert.equal(live.volume, null)
  assert.equal(snapshot({...active, volume: 0}).volume, 0)
  for (const flag of ['available', 'active']) {
    const state = snapshot({...active, [flag]: false})
    assert.equal(state.title, '')
    assert.equal(state.volume, null)
    assert.ok(!state.canToggle && !state.canSeek && !state.hasTrack)
  }
})

test('track comparison ignores progress but invalidates seek on changed metadata or length', () => {
  assert.ok(sameTrack(active, {...active, position: 72}))
  for (const key of ['title', 'artist', 'length']) assert.ok(!sameTrack(active, {...active, [key]: null}))
  assert.equal(snapshot({...active, title:'甲\u202e乙\n'}).title, '甲 乙')
  assert.equal(snapshot({...active, position: 172}).position, 100)
  assert.equal(stamp(59.8), '0:59')
  assert.equal(stamp(3600), '1:00:00')
  assert.equal(stamp(604800), '168:00:00')
})

test('same artist and title choose the playing version by handle or unique media duration',()=>{
  const state=snapshot({...active,artist:'A',length:205})
  const a={title:'测试',subtitle:'A',type:'songs',duration:181,ref:'a'.repeat(24)}
  const b={...a,duration:206,ref:'b'.repeat(24)}
  const c={...b,ref:'c'.repeat(24)}
  assert.equal(playingRow(state,[a,b],a),b)
  assert.equal(playingRow(state,[a]),null)
  assert.equal(playingRow(state,[b,c]),null)
  assert.equal(playingRow({...state,ref:c.ref},[b,c]),c)
  assert.equal(playingRow({...state,ref:a.ref},[b,c]),null)
  assert.equal(playingRow({...state,ref:a.ref},[a,{...a}],a),a)
  assert.equal(playingRow({...state,length:0},[a,b]),null)
  assert.equal(playingRow({...state,length:30},[a,b]),null)
  assert.equal(playingRow({...state,length:30},[a]),a)
  assert.equal(playingRow({...state,length:30,ref:a.ref},[a,b]),a)
  assert.equal(playingRow(state,[{...a,duration:0},b]),b)
  assert.equal(playingRow(state,[{...b,type:'albums'},b]),b)
  assert.equal(playingRow(state,[b,c,{...a,duration:205}]).ref,a.ref)
})
test('only the native session can look up artwork for a known generation',()=>{
  const a=snapshot({...active,native:true,generation:3,positionMs:25777})
  assert.equal(a.generation,3)
  assert.equal(a.positionMs,25777)
  assert.equal(snapshot({...active,generation:3,positionMs:24001}).generation,0)
  assert.equal(snapshot({...active,generation:3,positionMs:24001}).positionMs,25000)
  assert.ok(!sameTrack(a,{...a,generation:4}))
})

// Exercise the actual queue and player controllers with no DOM or media.
function playerFixture(t) {
  t.mock.timers.enable({apis:['setTimeout']})
  const ac = new AbortController()
  const cancel = globalThis.cancelAnimationFrame
  globalThis.cancelAnimationFrame = ()=>{}
  t.after(()=>{
    ac.abort()
    if (cancel) globalThis.cancelAnimationFrame = cancel
    else delete globalThis.cancelAnimationFrame
  })
  const node = ()=>Object.assign(new EventTarget(),{
    style:{removeProperty(){}},classList:{toggle(){},remove(){}},setAttribute(k,v){this[k]=v},
    replaceChildren(){},append(){},dataset:{},clientHeight:480,
  })
  const n = new Proxy({}, {get:(obj,k)=>obj[k] ??= node()})
  n.wash.getContext = ()=>null
  const calls = []
  const host = {call:(_,args)=>new Promise(resolve=>calls.push({...args,resolve}))}
  const take = kind=>{
    const i = calls.findIndex(c=>c.kind===kind)
    assert.notEqual(i,-1,kind)
    return calls.splice(i,1)[0].resolve
  }
  const track = {...active,native:true,generation:1,playerId:'a'.repeat(24)}
  const stop = {...empty,native:true,active:true,playerId:track.playerId}
  let state,button
  function render(data) {
    if (data) state = snapshot(data)
    queue.update(state,focus.panel,false)
    focus.update(state,queue.changing,null,queue.jumping)
  }
  const noop = ()=>{}
  const queue = createQueue(n,host,ac.signal,{
    changed:render,refresh:()=>host.call('',{kind:'refresh'}),
    entry:(_,i)=>button=Object.assign(node(),{dataset:{position:String(i)}}),
  })
  const focus = listening(node(),n,host,ac.signal,noop,noop,noop,panel=>queue.update(state,panel,false))
  render(track)
  focus.toggle()
  n.queueToggle.dispatchEvent(new Event('click'))
  const result = {code:'ok',position:0,total:8,shuffle:0,repeat:0,
    rows:[{slot:1,type:'songs',ref:'1'.repeat(24),available:true}]}
  function jump() {
    n.queueStrip.closest = ()=>button
    n.queueStrip.dispatchEvent(new Event('click'))
    assert.ok(queue.jumping)
  }
  return {track,stop,n,focus,queue,render,take,result,jump,calls}
}

test('a jump retains its panel through Stopped, status refresh and recovery without retaining playback',async t=>{
  const {track,stop,n,focus,queue,render,take,result,jump} = playerFixture(t)
  take('artwork')({code:'ok',album:'A',jacket:'data:image/jpeg;base64,/9j/AAAA'})
  take('queue')(result)
  await Promise.resolve()
  assert.ok(focus.art)
  jump()
  render(stop)
  t.mock.timers.tick(5700)
  assert.equal(focus.panel,'queue')
  assert.equal(focus.art,'')
  assert.equal(n.album.textContent,'')
  assert.ok(n.shuffle.disabled)
  take('jump')({code:'ok'})
  await Promise.resolve()
  render(stop)
  t.mock.timers.tick(2500)
  assert.ok(queue.jumping)
  assert.equal(focus.panel,'queue')
  take('refresh')()
  await Promise.resolve()
  assert.ok(!queue.changing)
  t.mock.timers.tick(1000)
  render({...track,generation:2})
  take('queue')(result)
  await Promise.resolve()
  t.mock.timers.tick(2500)
  assert.equal(focus.panel,'queue')
  render(stop)
  t.mock.timers.tick(1200)
  render(stop)
  t.mock.timers.tick(900)
  assert.equal(focus.panel,'')
})

test('same generation in a different process discards details, mode replies and pending jumps',async t=>{
  const {track,n,focus,queue,render,take,result,jump,calls} = playerFixture(t)
  const replacement = {...track,playerId:'b'.repeat(24)}
  assert.ok(!sameTrack(snapshot(track),snapshot(replacement)))
  const late = take('artwork')
  take('queue')(result)
  await Promise.resolve()
  n.shuffle.dispatchEvent(new Event('click'))
  const mode = take('mode')
  render(replacement)
  assert.ok(!queue.changing && n.shuffle.disabled)
  take('artwork')({code:'ok',album:'B'})
  take('queue')(result)
  await Promise.resolve()
  late({code:'ok',album:'A',jacket:'data:image/jpeg;base64,/9j/AAAA'})
  mode({...result,shuffle:1})
  await Promise.resolve()
  assert.equal(n.album.textContent,' · B')
  assert.equal(focus.art,'')
  assert.equal(n.shuffle['aria-pressed'],'false')
  jump()
  render(empty)
  assert.equal(focus.panel,'')
  assert.ok(!queue.changing)
  take('jump')({code:'ok'})
  await Promise.resolve()
  assert.deepEqual(calls,[])
})

test('late status refresh from a replaced player cannot finish a newer jump',async t=>{
  const {track,queue,render,take,result,jump} = playerFixture(t)
  take('queue')(result)
  await Promise.resolve()
  jump()
  take('jump')({code:'ok'})
  await Promise.resolve()
  const refresh = take('refresh')
  render({...track,playerId:'c'.repeat(24)})
  take('queue')(result)
  await Promise.resolve()
  jump()
  refresh()
  await Promise.resolve()
  assert.ok(queue.jumping)
  render(empty)
  take('jump')({code:'ok'})
  await Promise.resolve()
  assert.ok(!queue.jumping)
})

test('entry never autoplays, late reads cannot revert a newer event or command', async () => {
  const {session, next, emit, calls, view} = fixture()
  const initial = session.refresh()
  const delayed = next('status')
  emit(active)
  delayed.resolve(empty)
  await initial
  assert.equal(view().state.title, active.title)
  const control = session.control('toggle')
  const paused = next('control', {action: 'toggle'})
  await session.control('toggle')
  await session.browse('home')
  emit({...active, status:'Paused'})
  paused.resolve(active)
  await control
  assert.ok(view().state.paused)
  assert.equal(view().phase, 'ready')
  assert.deepEqual(calls, [])
})

test('launch opens search, browser failure retries the same page and refreshes state on return', async () => {
  const {session, next, emit, view, calls} = fixture()
  emit(empty)
  for (const page of ['search', 'home', 'library', 'listen']) {
    const start = page === 'search' ? session.primary() : session.browse(page)
    next('browse', {page}).reject(Error('未连接网络'))
    await Promise.resolve()
    next('status').resolve(empty)
    await start
    assert.equal(view().error, '未连接网络')
    const retry = session.primary()
    next('browse', {page}).resolve()
    await Promise.resolve()
    next('status').resolve(active)
    await retry
    assert.equal(view().error, '')
    assert.ok(view().state.playing)
  }
  assert.deepEqual(calls, [])
})

test('a closed tab can be reopened and a live tab still retries in place', async () => {
  const {session, next, emit, view, calls} = fixture()
  const live = {...empty, active:true}
  for (const after of [empty, live]) {
    emit(live)
    const resume = session.primary()
    next('browse', {page:'resume'}).reject(Error('切换失败'))
    await Promise.resolve()
    next('status').resolve(after)
    await resume
    const retry = session.primary()
    next('browse', {page:after.active ? 'resume' : 'search'}).resolve(live)
    await retry
    assert.equal(view().phase, 'ready')
    assert.ok(view().state.active)
    assert.equal(view().error, '')
    assert.deepEqual(calls, [])
  }
})

test('return snapshot avoids a second IPC call without losing an intervening update', async () => {
  const {session, next, emit, view, calls} = fixture()
  const failed = {...empty, active:true, libraryError:true}
  emit(empty)
  const cold = session.browse('library')
  assert.equal(view().openingPage, 'library')
  next('browse', {page:'library'}).resolve(failed)
  await cold
  assert.ok(view().state.libraryError)
  assert.equal(view().openingPage, null)
  assert.deepEqual(calls, [])
  const retry = session.primary()
  emit(active)
  next('browse', {page:'library'}).resolve(failed)
  await Promise.resolve()
  assert.ok(view().state.playing)
  next('status').resolve(active)
  await retry
  assert.ok(view().state.playing)
  assert.deepEqual(calls, [])
})

test('cancel waits for browser return and ignores late errors from a previous launch', async () => {
  const {session, next, emit, calls, view, toasts} = fixture()
  emit(active)
  const first = session.browse('library')
  const start = next('browse', {page:'library'})
  const cancel = session.primary()
  const late = next('cancel')
  await session.primary()
  assert.equal(view().phase, 'cancelling')
  assert.deepEqual(calls, [])
  start.reject(Error('已取消'))
  await Promise.resolve()
  next('status').resolve(active)
  await first
  assert.equal(view().error, '')
  const second = session.browse('home')
  const home = next('browse', {page:'home'})
  const retry = session.primary()
  late.reject(Error('已结束'))
  await cancel
  assert.equal(view().phase, 'cancelling')
  assert.deepEqual(toasts, [])
  next('cancel').reject(Error('取消失败'))
  await retry
  assert.equal(view().phase, 'opening')
  assert.deepEqual(toasts, ['取消失败'])
  home.resolve()
  await Promise.resolve()
  next('status').resolve(empty)
  await second
})

test('failed status can be read again, control failure resyncs, only successful stop leaves', async () => {
  const {session, next, routes, view, toasts} = fixture()
  const initial = session.refresh()
  next('status').reject(Error('无法连接'))
  await initial
  assert.equal(view().error, '无法连接')
  const retry = session.primary()
  next('status').resolve(active)
  await retry
  const fail = session.control('stop')
  next('control', {action:'stop'}).reject(Error('操作失败'))
  await Promise.resolve()
  next('status').resolve(active)
  await fail
  assert.deepEqual(routes, [])
  assert.deepEqual(toasts, ['操作失败'])
  const stop = session.control('stop')
  next('control', {action:'stop'}).resolve(empty)
  await stop
  assert.deepEqual(routes, ['home'])
})

test('unmount unsubscribes, cancels opening once and discards late results', async () => {
  const {session, next, event, calls, view} = fixture()
  const stale = event()
  const launch = session.browse('home')
  const opening = next('browse', {page:'home'})
  const before = view()
  session.close()
  session.close()
  next('cancel').resolve()
  opening.resolve()
  await launch
  stale(active)
  assert.equal(view(), before)
  assert.equal(event(), null)
  assert.deepEqual(calls, [])
})

test('touch preview, release, vertical escape, track cancellation, multitouch and cleanup', () => {
  const screen = Object.assign(new EventTarget(), {innerWidth: 1280})
  const signal = new AbortController()
  let captured = false
  const el = Object.assign(new EventTarget(), {
    ownerDocument: {defaultView: screen},
    tabIndex: 0,
    classList: {add() {}, remove() {}},
    getBoundingClientRect: () => ({left:100, width:400, top:0, height:68}),
    setPointerCapture: () => {captured = true},
    releasePointerCapture: () => {captured = false},
    hasPointerCapture: () => captured,
  })
  const send = (name, x, y = 34, target = el) => target.dispatchEvent(Object.assign(new Event(name),
    {pointerId: target === el ? 1 : 2, isPrimary: true, button: 0, clientX: x, clientY: y}))
  let preview
  const actions = []
  const cancel = slider(el, 'seek', value => {preview = value}, (...args) => actions.push(args), signal.signal)
  send('pointerdown', 120)
  send('pointermove', 300)
  assert.equal(preview, .5)
  assert.deepEqual(actions, [])
  send('pointerup', 400)
  assert.deepEqual(actions, [['seek', .75]])
  for (const abort of [cancel, () => send('pointercancel', 230), () => send('pointermove', 230, 200),
    () => send('pointerdown', 200, 34, screen), () => screen.dispatchEvent(new Event('blur'))]) {
    send('pointerdown', 150)
    abort()
    send('pointerup', 310)
    assert.equal(preview, null)
    assert.equal(captured, false)
  }
  signal.abort()
  send('pointerdown', 350)
  send('pointerup', 350)
  assert.equal(actions.length, 1)
})

test('return preserves in-site navigation, inactive launch uses search', async () => {
  const {session, next, emit} = fixture()
  emit(empty)
  for (const [page, state] of [['library', {...empty, active:true}], ['resume', empty], ['search', empty]]) {
    const action = page === 'library' && state.active ? session.browse(page) : session.primary()
    next('browse', {page}).resolve()
    await Promise.resolve()
    next('status').resolve(state)
    await action
  }
})

test('only a failed idle library gets a retry, other routes and media still work', async () => {
  const {session, next, emit, view} = fixture()
  const failed = {...empty, active:true, libraryError:true}
  for (const data of [active, {...active, status:'Paused'}, empty])
    assert.equal(snapshot({...data, libraryError:true}).libraryError, false)
  assert.equal(snapshot({...failed, libraryError:'untrusted'}).libraryError, false)
  emit(failed)
  assert.ok(view().state.libraryError)
  for (const [target, result] of [['library', failed], ['search', {...failed, libraryError:false}], ['resume', active]]) {
    const open = target === 'search' ? session.browse(target) : session.primary()
    next('browse', {page:target}).resolve()
    await Promise.resolve()
    next('status').resolve(result)
    await open
    assert.equal(view().state.libraryError, target === 'library')
  }
  assert.ok(view().state.playing)
})

test('ephemeral verified cover and preview only follow an active playback reference', () => {
  const media = {...active,ref:'a'.repeat(24),cover:'data:image/jpeg;base64,/9j/AA==',preview:true}
  const actual = snapshot(media)
  assert.equal(actual.cover,media.cover)
  assert.equal(actual.ref,media.ref)
  assert.equal(actual.preview,true)
  assert.equal(sameTrack(actual,snapshot({...media,ref:'b'.repeat(24)})),false)
  for(const broken of [{ref:'1'}, {active:false}, {available:false}]) {
    const next = snapshot({...media,...broken})
    assert.equal(next.cover,'')
    assert.equal(next.preview,false)
  }
  for(const cover of ['https://example.test/image.jpg','data:image/svg+xml,XXX']) {
    assert.equal(snapshot({...media,cover}).cover,'')
  }
})

test('hardware level, fast screen taps and transport maintain independent ordering',async () => {
  const {session,next,emit,view,calls}=fixture()
  emit({...active,volumeAt:1})
  const write=session.control('volumeUp')
  const first=next('control',{action:'volumeUp'})
  session.control('volumeUp')
  assert.equal(view().state.volume,60)
  const skip=session.control('next')
  const transport=next('control',{action:'next'})
  first.resolve({...active,volume:55,volumeAt:2})
  await Promise.resolve()
  const second=next('control',{action:'volumeUp'})
  emit({...active,title:'下一首',volume:45,volumeAt:4})
  second.resolve({...active,volume:60,volumeAt:3})
  await write
  transport.resolve({...active,volumeAt:1})
  await skip
  assert.equal(view().state.title,'下一首')
  assert.equal(view().state.volume,45)
  emit({...active,title:'下一首',volumeAt:2,position:10})
  assert.equal(view().state.volume,45)
  assert.equal(view().state.position,10)
  assert.deepEqual(calls,[])
})

test('slider release supersedes queued volume steps and keeps zero after a track change',async () => {
  const {session,next,emit,view,calls}=fixture()
  emit(active)
  const write=session.control('volumeDown')
  const first=next('control',{action:'volumeDown'})
  session.control('volumeUp')
  session.control('volume',0)
  assert.equal(view().state.volume,0)
  first.resolve({...active,volume:45,volumeAt:1})
  await Promise.resolve()
  const last=next('control',{action:'volume',value:0})
  emit({...active,title:'下一首',volume:45,volumeAt:1})
  last.resolve({...active,volume:0,volumeAt:2})
  await write
  assert.equal(view().state.volume,0)
  assert.equal(view().state.title,'下一首')
  assert.deepEqual(calls,[])
})

test('the system level is live while the shelf opens, even before the media process exists',async()=>{
  const {session,emit,next,view,calls}=fixture()
  emit({...empty,volume:20,volumeAt:10})
  assert.equal(view().state.volume,20)
  assert.equal(view().state.canToggle,false)
  const absolute=session.control('volume',39)
  const cmd=next('control',{action:'volume',value:39})
  assert.equal(view().state.volume,39)
  emit({...active,volume:20,volumeAt:10})
  cmd.resolve({...empty,volume:39,volumeAt:12})
  await absolute
  assert.equal(view().state.volume,39)
  assert.equal(view().state.active,true)
  emit({...active,volume:20,volumeAt:11})
  assert.equal(view().state.volume,39)
  emit({...empty,volume:44,volumeAt:13})
  assert.equal(view().state.volume,44)
  assert.equal(view().state.active,false)
  assert.equal(snapshot({...empty,volume:93}).volume,null)
  assert.equal(snapshot({...empty,available:false,volume:93,volumeAt:14}).volume,null)
  assert.deepEqual(calls,[])
  session.close()
})
