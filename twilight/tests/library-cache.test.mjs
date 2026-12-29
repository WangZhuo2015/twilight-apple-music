import test, {afterEach} from 'node:test'
import assert from 'node:assert/strict'
import {rememberLibrary, recallLibrary, forgetLibrary} from '../web/music/library-cache.js'
import {createShelf} from '../web/music/shelf.js'

const state = {native:true, active:true, playerId:'a'.repeat(24)}
const jpeg = 'data:image/jpeg;base64,/9j/AAAA'
const song = i => ({type:'songs', ref:i.toString(16).padStart(24,'0'), title:'T'+i,
  subtitle:'S', duration:120, available:i!==1, hasCover:true, color:'aBb012'})
function page() {
  return {kind:'songs', term:'', parent:null, item:null, tab:'library', rows:[song(0),song(1)],
    batches:[{end:2,next:13}], more:13, loaded:Date.now(), code:'ok', revision:1, scroll:0,
    pending:false, rechecking:false, attempts:0, message:''}
}
afterEach(forgetLibrary)

test('keep consecutive shelf batches and their API cursors, including repeated handles',async()=>{
  let settled
  const first = Array.from({length:12},(_,i)=>song(i%6))
  const host = {async call(op,{offset}) {
    assert.equal(op,'music.collection')
    return {code:'ok', signed:true, region:'us', rows:offset ? [song(12)] : first, more:offset ? 0 : 17}
  }}
  const shelf = createShelf(host,({page})=>{
    if (!page.pending) settled(page)
  },()=>{})
  const load = action => new Promise(resolve=>{ settled = resolve; action() })
  const view = await load(shelf.start)
  view.scroll = 352
  const initial = rememberLibrary(state,view)
  assert.deepEqual(initial,view)
  await load(shelf.more)
  assert.equal(view.rows.length,13)
  view.rows[0].cover = jpeg
  view.scroll = 1200
  rememberLibrary(state,view)
  shelf.close()
  const cached = recallLibrary(state)
  assert.equal(initial.rows.length,12)
  assert.equal(cached.scroll,1200)
  assert.equal(cached.rows.length,13)
  assert.equal(cached.rows[0].cover,jpeg)
  assert.deepEqual(cached.batches,[{end:12,next:17},{end:13,next:0}])
  assert.equal(cached.more,0)
})

test('resume a deep batch, queue only the right suffix and use its real cursor',async()=>{
  const p=page()
  Object.assign(p,{region:'us',rows:[song(0),song(1),song(3),song(3),song(4),song(5)],
    batches:[{end:2,next:13},{end:5,next:29},{end:6,next:32}],more:32,scroll:380})
  rememberLibrary({...state,region:'us'},p)
  const snapshot=recallLibrary(state)
  p.batches[1].next=90
  p.rows[3].title='changed'
  const calls=[]
  const shelf=createShelf({async call(_,args) {
    calls.push(args)
    return {code:'ok',signed:true,region:'us'}
  }},()=>{},()=>{})
  shelf.start(snapshot)
  await shelf.play(snapshot.rows[3])
  assert.deepEqual(calls,[{kind:'play',ref:song(3).ref,following:[song(4).ref],source:{kind:'songs',offset:29}}])
  assert.equal(snapshot.rows[3].title,'T3')
  assert.equal(snapshot.scroll,380)
  snapshot.batches[1].next=98
  assert.equal(recallLibrary(state).batches[1].next,29)
  shelf.close()
})

test('bound retained rows and covers, no skipped continuations or invented deep scroll',()=>{
  const source=page()
  source.rows=Array.from({length:132},(_,i)=>({...song(i),cover:jpeg}))
  source.batches=Array.from({length:11},(_,i)=>({end:(i+1)*12,next:i===10?0:(i+1)*15}))
  source.more=0
  source.scroll=12550
  const p=rememberLibrary(state,source)
  assert.equal(p.rows.length,120)
  assert.equal(p.rows[119].cover,jpeg)
  assert.equal(p.more,150)
  assert.equal(p.batches.length,10)
  assert.equal(p.scroll,0)
  for (const change of [{end:24,next:15},{end:25,next:30},{end:12,next:30},{end:24,next:0}]) {
    source.batches[1]=change
    assert.equal(rememberLibrary(state,source),null)
    assert.equal(recallLibrary(state),null)
  }
})

test('detach input and every returned page, strip transient and unrecognized fields',()=>{
  const source = page()
  const expected = page()
  expected.loaded = source.loaded
  Object.assign(source,{pending:true,rechecking:true,attempts:2,message:'temp',other:{}})
  source.rows[0].extra = {}
  source.batches[0].extra = {}
  for (const p of [source,rememberLibrary(state,source),recallLibrary(state)]) {
    p.rows[0].title = 'Changed'
    p.batches[0].next = 99
    p.rows.pop()
    p.batches.pop()
    p.scroll = 90
    assert.deepEqual(recallLibrary(state),expected)
  }
})

test('only an active native player can store or retrieve, and mismatch evicts permanently',()=>{
  for (const patch of [{native:1},{native:false},{active:1},{active:false},{available:false},
    {libraryError:true},{signed:false}, ...[null,undefined,'',123,'A'.repeat(24),'g'.repeat(24),
      'a'.repeat(23),'a'.repeat(25),[state.playerId]].map(playerId=>({playerId}))]) {
    const invalid = {...state,...patch}
    assert.equal(rememberLibrary(invalid,page()),null)
    assert.equal(recallLibrary(state),null)
    rememberLibrary(state,page())
    assert.equal(recallLibrary(invalid),null)
    assert.equal(recallLibrary(state),null)
  }
  const other = {...state,playerId:'b'.repeat(24)}
  const old = rememberLibrary(state,page())
  assert.equal(recallLibrary(other),null)
  assert.equal(recallLibrary(state),null)
  assert.equal(rememberLibrary(other,old),null)
  assert.ok(rememberLibrary(other,page()))
  forgetLibrary()
  assert.equal(recallLibrary(other),null)
})

test('logout, lost access and empty refresh clear songs, unrelated tabs never replace them',()=>{
  for (const code of ['login','denied','subscription','missing']) {
    const old = rememberLibrary(state,page())
    rememberLibrary(state,{...page(),kind:'charts'})
    assert.deepEqual(recallLibrary(state),old)
    rememberLibrary(state,{kind:'albums',code})
    assert.equal(rememberLibrary(state,old),null)
    assert.equal(recallLibrary(state),null)
  }
  rememberLibrary(state,page())
  rememberLibrary(state,{...page(),rows:[],batches:[{end:0,next:0}],more:0})
  assert.equal(recallLibrary(state),null)
})

test('ten minutes from first load, even after recall, artwork and append, reject clock rollback',t=>{
  let now = 1000000
  t.mock.method(Date,'now',()=>now)
  const source = page()
  now += 100000
  rememberLibrary(state,source)
  now += 499999
  const restored = recallLibrary(state)
  restored.rows[1].cover = jpeg
  restored.rows.push(song(2))
  restored.batches.push({end:3,next:0})
  restored.more = 0
  restored.loaded = now
  rememberLibrary(state,restored)
  assert.equal(recallLibrary(state).rows[1].cover,jpeg)
  now++
  assert.equal(recallLibrary(state),null)
  assert.equal(rememberLibrary(state,restored),null)
  assert.equal(rememberLibrary(state,{...page(),loaded:now-600000}),null)
  assert.equal(rememberLibrary(state,{...page(),loaded:now+1}),null)
  rememberLibrary(state,page())
  now--
  assert.equal(recallLibrary(state),null)
})

test('fresh refresh supersedes old thumbnail callbacks and keeps the last batch terminal',()=>{
  const stale = rememberLibrary(state,page())
  const next = page()
  next.rows[0] = song(8)
  next.batches[0].next = next.more = 0
  rememberLibrary(state,next)
  stale.rows[0].cover = jpeg
  assert.equal(rememberLibrary(state,stale),null)
  assert.deepEqual(recallLibrary(state),next)
})

test('reject invalid pages and handles, never skip a row or invent a continuation',()=>{
  for (const patch of [{kind:'mine'},{code:'network'},{tab:'search'},{parent:{}},{item:{}},{term:'Q'},
    {loaded:NaN},{rows:null},{rows:[]},{batches:null},{batches:[]},{batches:[{end:3,next:12}]},
    {rows:Array(13).fill(song(0)),batches:[{end:13,next:13}]},
    ...[-1,0.5,1000001,'12',NaN].map(next=>({batches:[{end:2,next}]})),
    ...[{ref:'x'},{ref:'A'.repeat(24)},{type:'albums'},{available:1},{title:' '},{title:'a'.repeat(111)},
      {subtitle:'\u202e'},{duration:-1},{duration:604801}].map(bad=>({rows:[song(0),{...song(1),...bad}]}))]) {
    assert.equal(rememberLibrary(state,{...page(),...patch}),null)
    assert.equal(recallLibrary(state),null)
  }
})

test('discard URLs, invalid or oversized covers, bad colors and out-of-range scroll',()=>{
  for (const cover of ['https://invalid.invalid/x','data:image/svg+xml;base64,AAAA',jpeg+'A'.repeat(6500),{}]) {
    const source = page()
    Object.assign(source.rows[0],{cover,color:'invalid'})
    source.scroll = Infinity
    const cached = rememberLibrary(state,source)
    assert.equal(cached.scroll,0)
    assert.equal(cached.rows[0].cover,undefined)
    assert.equal(cached.rows[0].color,undefined)
    assert.equal(cached.rows[0].hasCover,true)
  }
})
