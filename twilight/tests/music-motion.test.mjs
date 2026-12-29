import test from 'node:test'
import assert from 'node:assert/strict'
import {playerMotion} from '../web/music/motion.js'

function setup(t) {
  t.mock.timers.enable({apis:['setTimeout']})
  const ac=new AbortController()
  const media=new EventTarget(), view=new EventTarget()
  const env={window:new EventTarget(),matchMedia:()=>media}
  for (const [k,v] of Object.entries(env)) {
    const prior=Object.getOwnPropertyDescriptor(globalThis,k)
    globalThis[k]=v
    t.after(()=>prior ? Object.defineProperty(globalThis,k,prior) : delete globalThis[k])
  }
  t.after(()=>ac.abort())
  const dock={left:690,right:756,top:700,bottom:766,width:66}
  const full={left:424,right:856,top:54,bottom:486,width:432}
  const events=[], animations=[]
  function animate(frames,options) {
    let finish
    const a={frames,options,playState:'running',currentTime:190,startTime:20,
      effect:{setKeyframes:value=>{a.frames=value}},
      cancel(){a.playState='idle'},
      reverse(){a.reversed=true},
      finished:new Promise(resolve=>{finish=resolve})}
    a.finish=finish
    animations.push(a)
    return a
  }
  const deck={animate,parentElement:{animate},classList:{remove(){}},
    style:{removeProperty(){}},getBoundingClientRect:()=>dock}
  const motion=playerMotion(view,{deck,status:{parentElement:{hidden:true}},
    jacket:{naturalWidth:300},centerPose:{getBoundingClientRect:()=>full}},ac.signal)
  assert.ok(motion.travel('','art',()=>events.push('open'),()=>events.push('close')))
  const escape=()=>view.dispatchEvent(Object.assign(new Event('keydown'),{key:'Escape'}))
  return {motion,events,animations,escape}
}
test('handoff keeps the jacket and controls on the same clock and commits once',async t=>{
  const {animations,events}=setup(t)
  const [cover]=animations
  t.mock.timers.tick(190)
  const column=animations[1]
  assert.deepEqual(events,['open'])
  assert.equal(column.startTime,cover.startTime)
  assert.equal(column.options.duration,cover.options.duration)
  assert.equal(column.frames[0].transform,'translate3d(0px,280px,0)')
  assert.equal(cover.frames[1].transform,'translate3d(0px,0px,0) scale(1)')
  cover.finish()
  await Promise.resolve()
  assert.deepEqual(events,['open'])
  assert.equal(column.playState,'idle')
})
test('reversing before handoff never opens the player',async t=>{
  const {animations,events,escape}=setup(t)
  escape()
  assert.equal(animations[0].reversed,true)
  t.mock.timers.tick(340)
  animations[0].finish()
  await Promise.resolve()
  assert.deepEqual(events,[])
})
test('escape after handoff closes once and a stale finish cannot reopen',async t=>{
  const {animations,events,escape}=setup(t)
  t.mock.timers.tick(210)
  escape()
  animations[0].finish()
  await Promise.resolve()
  assert.deepEqual(events,['open','close'])
})
test('interruption cancels queued work and late completion',async t=>{
  const {motion,events,animations}=setup(t)
  motion.stop()
  t.mock.timers.tick(340)
  animations[0].finish()
  await Promise.resolve()
  assert.deepEqual(events,[])
})
