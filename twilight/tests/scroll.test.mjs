import {test} from 'node:test'
import assert from 'node:assert/strict'
import {scrollArea,windowFor} from '../web/music/scroll.js'

test('rebalance the decoded window after a gesture, but keep it stable during a drag',()=>{
  assert.deepEqual(windowFor(1060,48,0),[0,19])
  assert.deepEqual(windowFor(1060,48,null),[5,24])
  assert.deepEqual(windowFor(1060,20,null),[1,20])
})

test('a sliding window keeps overscan and remains bounded through append and reverse',()=>{
  let start=0, updates=0
  for (const count of [12,24,36,78,600,24,12]) {
    const ys=Array.from({length:Math.ceil((count-5)*100/37)},(_,i)=>i*37)
    for (const top of [...ys,...ys.reverse()]) {
      const [a,b]=windowFor(top,count,start)
      assert.ok(a>=0 && b<=count && b-a<=19)
      assert.ok(a<=Math.floor(top/100))
      assert.ok(b>=Math.min(count,Math.ceil((top+560)/100)))
      if (a!==start) updates++
      start=a
    }
  }
  assert.ok(updates<400)
})

test('gallery keeps complete rows during a reverse, page append and partial last line',()=>{
  let start=0
  for (const count of [1,5,12,24,37,80,600,23,7]) {
    const bottom=Math.max(0,Math.ceil(count/3)*300-604+82)
    const ys=[...Array.from({length:Math.ceil(bottom/41)},(_,i)=>i*41),bottom]
    for (const top of [...ys,...ys.reverse()]) {
      const [a,b]=windowFor(top,count,start,300,3,684)
      assert.ok(a>=0 && b<=count && b-a<=18)
      assert.ok(a%3===0 && (b===count || b%3===0))
      assert.ok(a<=Math.floor(top/300)*3)
      assert.ok(b>=Math.min(count,Math.ceil((top+684)/300)*3))
      start=a
    }
  }
})

test('coalesce pointer motion, stop on interruption, and suppress the release click only',()=>{
  let frame, did=0, drop=false
  const screen = {style:{}}, events = {}
  const box = {
    addEventListener:(name,fn)=>{events[name]=fn},
    setPointerCapture(){},hasPointerCapture(){return false},
  }
  const schedule = globalThis.requestAnimationFrame
  const cancel = globalThis.cancelAnimationFrame
  globalThis.requestAnimationFrame = cb=>{assert.equal(frame,undefined);frame=cb;return 1}
  globalThis.cancelAnimationFrame = ()=>{frame=undefined}
  try {
    const controller=new AbortController()
    const s=scrollArea(box,screen,controller.signal,()=>did++)
    s.resize(750)
    const classes=new Set()
    const row={classList:{add:name=>classes.add(name),remove:name=>classes.delete(name)}}
    const target={closest:()=>row}
    const evt=(y,timeStamp)=>({pointerId:7,clientY:y,timeStamp,target})
    const click=()=>{drop=false;events.click({detail:1,preventDefault(){drop=true},stopImmediatePropagation(){}})}
    events.pointerdown(evt(700,0))
    assert.ok(classes.has('pressed'))
    events.pointermove(evt(694,4))
    assert.ok(classes.has('pressed'))
    for(let i=1;i<25;i++) events.pointermove(evt(700-i*10,i*5))
    assert.equal(classes.size,0)
    assert.equal(did,0)
    const tick=frame
    frame=undefined
    tick(125)
    assert.equal(did,1)
    assert.equal(s.top,240)
    events.pointerup(evt(460,125))
    click()
    assert.ok(drop)
    events.pointerdown(evt(500,136))
    assert.equal(classes.size,0)
    assert.equal(frame,undefined)
    events.pointerup(evt(500,176))
    click()
    assert.ok(drop)
    events.pointerdown(evt(500,206))
    assert.ok(classes.has('pressed'))
    events.pointerup(evt(500,250))
    assert.equal(classes.size,0)
    click()
    assert.equal(drop,false)
    events.pointerdown(evt(500,300))
    events.pointercancel()
    assert.equal(classes.size,0)
    s.to(924)
    assert.equal(s.top,750)
    s.resize(0)
    assert.equal(s.top,0)
    controller.abort()
    assert.equal(frame,undefined)
  } finally {
    globalThis.requestAnimationFrame=schedule
    globalThis.cancelAnimationFrame=cancel
  }
})

test('rotating and large viewports retain complete visible rows for every gallery density',()=>{
  for(const [count,cols,pitch,height] of [[19,4,278,584],[183,5,285,800],[300,6,296,1000],[80,2,232,650],[400,1,96,1280]]) {
    let start=null
    for(let top=0;top<Math.ceil(count/cols)*pitch-height;top+=47) {
      const [a,b]=windowFor(top,count,start,pitch,cols,height)
      assert.equal(a%cols,0)
      assert.ok(a<=Math.floor(top/pitch)*cols && b>=Math.min(count,Math.ceil((top+height)/pitch)*cols))
      assert.ok(b-a<=Math.max(22,(Math.ceil(height/pitch)+3)*cols))
      start=a
    }
  }
})

test('coast to rest in either direction and never rebalance during the glide',()=>{
  const schedule = globalThis.requestAnimationFrame
  const cancel = globalThis.cancelAnimationFrame
  try {
    for (const sign of [-1,1]) {
      const ac = new AbortController()
      const handlers = {}
      let frame, releases=0, rests=0
      globalThis.requestAnimationFrame = fn=>{ assert.ok(!frame); frame=fn; return 1 }
      globalThis.cancelAnimationFrame = ()=>{ frame=undefined }
      const box = {addEventListener:(k,fn)=>{handlers[k]=fn},setPointerCapture(){}}
      const s=scrollArea(box,{style:{}},ac.signal,()=>{},undefined,()=>releases++,()=>rests++)
      s.resize(3000)
      s.to(1500)
      const pointer=(y,t)=>({clientY:y,pointerId:1,timeStamp:t})
      handlers.pointerdown(pointer(400,0))
      handlers.pointermove(pointer(400-38*sign,102))
      handlers.pointerup(pointer(400-38*sign,103))
      assert.equal(releases,1)
      assert.ok(s.moving && !s.dragging)
      let prev=s.top
      const start=performance.now()
      for (let i=1;frame && i<=28;i++) {
        const run=frame
        frame=undefined
        assert.equal(rests,0)
        run(start+i*18)
        assert.ok(sign*(s.top-prev)>=0)
        prev=s.top
      }
      assert.ok(!s.moving && !frame && sign*(s.top-1500)>85)
      assert.equal(rests,1)
      ac.abort()
    }
  } finally {
    globalThis.requestAnimationFrame=schedule
    globalThis.cancelAnimationFrame=cancel
  }
})

test('a full dense swipe and coast fit in the same bounded set of song rows',()=>{
  const pitch=80, height=590
  for (let y=0;y<50*pitch;y+=17) {
    const [from,to]=windowFor(y,200,null,pitch,1,height)
    assert.ok(to-from<=19)
    assert.ok(from*pitch<=y && y+520+height<=to*pitch)
  }
})

test('release the fixed highlight and show the first drag without waiting for another frame',()=>{
  const events={}, highlights=[], layer={style:{}}, row={}
  const box={addEventListener:(key,fn)=>{events[key]=fn},setPointerCapture(){}}
  const original=globalThis.cancelAnimationFrame
  globalThis.cancelAnimationFrame=()=>{}
  try {
    const controller=new AbortController()
    const s=scrollArea(box,layer,controller.signal,()=>{},undefined,undefined,undefined,
      (entry,y)=>{highlights.push([entry,y]);return true})
    s.resize(500)
    const event=(clientY,timeStamp)=>({pointerId:3,clientY,timeStamp,target:{closest:()=>row}})
    events.pointerdown(event(500,1))
    events.pointermove(event(497,30))
    assert.deepEqual(highlights,[[row,0]])
    events.pointermove(event(490,46))
    assert.equal(s.top,10)
    events.pointermove(event(472,62))
    assert.equal(s.top,28)
    events.pointermove(event(452,79))
    assert.equal(s.top,48)
    events.pointercancel()
    events.pointerdown(event(500,100))
    events.pointerup(event(500,140))
    assert.deepEqual(highlights,[[row,0],[null,undefined],[row,48],[null,undefined]])
    controller.abort()
  } finally { globalThis.cancelAnimationFrame=original }
})
