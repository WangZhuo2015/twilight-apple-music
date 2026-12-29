import test from 'node:test'
import assert from 'node:assert/strict'
import {createShelf} from '../web/music/shelf.js'

const song = {type:'songs',ref:'0'.repeat(24),title:'A',duration:164,available:true}
const list = {type:'playlists',ref:'1'.repeat(24),title:'B',available:true}
function fixture(retry) {
  const calls=[],notices=[],played=[]
  let current
  const host={
    call(op,args){return new Promise((resolve,reject)=>calls.push({op,args,resolve,reject}))},
    toast:t=>notices.push(t),
  }
  const shelf=createShelf(host,view=>{current=view},(...data)=>played.push(data),retry)
  async function reply(kind,result={},q={}) {
    const cmd=calls.shift()
    assert.equal(cmd.op,'music.collection')
    assert.deepEqual(cmd.args,{kind,...(!['play','all'].includes(kind)?{offset:0}:{}),...q})
    cmd.resolve({code:'ok',signed:true,region:'us',rows:[song],...result})
    await Promise.resolve()
  }
  return {shelf,view:()=>current,reply,played,notices,calls}
}
function timed() {
  let visible=true
  const jobs=new Map()
  const data=fixture({
    foreground:()=>visible,
    after(fn,delay){jobs.set(fn,delay);return fn},
    cancel(fn){jobs.delete(fn)},
  })
  function run(expected){
    assert.equal(jobs.size,1)
    const [[fn,delay]]=jobs
    assert.equal(delay,expected)
    jobs.delete(fn)
    fn()
  }
  return {...data,run,jobs,hide(){visible=false}}
}
test('a family entitlement restored while on the blocked library brings back songs without login or audio',async()=>{
  const {shelf,reply,view,jobs,calls,played,run}=timed()
  const denied={code:'subscription',subscriptionActive:false}
  shelf.start()
  await reply('songs',denied)
  await reply('charts')
  assert.equal(view().subscriptionActive,false)
  assert.equal(jobs.size,0)
  shelf.open('songs')
  await reply('songs',denied)
  assert.equal(view().checkingAgain,true)
  run(30000)
  assert.equal(view().page.rechecking,true)
  shelf.retry()
  assert.equal(calls.length,1)
  await reply('songs',{code:'subscription',subscriptionActive:true})
  assert.equal(view().subscriptionActive,true)
  assert.equal(view().rights,'subscription')
  run(90000)
  await reply('songs')
  assert.equal(view().page.rows[0],song)
  assert.equal(view().subscriptionActive,undefined)
  assert.equal(view().rights,'ok')
  assert.equal(jobs.size+calls.length+played.length,0)
})
test('a temporary outage during membership recovery does not strand the library or retry rate limits',async()=>{
  for (const code of ['network','timeout','limited','login']) {
    const {shelf,reply,view,jobs,calls,run}=timed()
    shelf.open('songs')
    await reply('songs',{code:'subscription',subscriptionActive:false})
    run(30000)
    await reply('songs',{code,message:'Interrupted'})
    if (code==='network' || code==='timeout') {
      run(90000)
      await reply('songs',{rows:[]})
      assert.equal(view().page.message,'')
      assert.equal(view().rights,'ok')
    }
    assert.equal(jobs.size+calls.length,0)
  }
})
test('no idle polling on the clock, other tabs, covered screens, or a different account',async()=>{
  for(const action of ['reset','close','tab','hidden']){
    const {shelf,reply,view,jobs,calls,run,hide}=timed()
    shelf.open('albums')
    await reply('albums',{code:'subscription',subscriptionActive:false})
    assert.equal(jobs.size,1)
    const delayed=[...jobs.keys()][0]
    if(action==='tab'){
      shelf.open('find','B')
      await reply('find',{}, {term:'B'})
    }else if(action==='hidden'){
      hide();run(30000);run(90000);run(180000)
    }else shelf[action]()
    delayed()
    assert.equal(jobs.size+calls.length,0)
    if(action==='reset')assert.equal(view().subscriptionActive,undefined)
  }
})
test('checks remain bounded, preserve an unknown membership and never change the selected list',async()=>{
  const {shelf,reply,view,jobs,calls,run}=timed()
  const denied={code:'subscription',subscriptionActive:'false'}
  shelf.open('playlists')
  await reply('playlists',denied)
  for(const delay of [30000,90000,180000]){
    run(delay)
    await reply('playlists',denied)
  }
  assert.equal(view().subscriptionActive,undefined)
  assert.equal(view().checkingAgain,false)
  assert.equal(jobs.size+calls.length,0)
  shelf.retry()
  await reply('playlists',{rows:[list]})
  assert.equal(view().page.rows[0],list)
})
test('cold subscription refusal routes to a distinct tab without logging out',async()=>{
  const {shelf,reply,calls,view}=fixture()
  shelf.start()
  await reply('songs',{code:'subscription'})
  assert.equal(view().page.tab,'charts')
  await reply('charts')
  assert.equal(view().rights,'subscription')
  assert.equal(view().signed,true)
  shelf.open('playlists')
  await reply('playlists',{code:'subscription'})
  assert.equal(view().page.code,'subscription')
  assert.equal(view().page.rows.length,0)
  shelf.retry()
  await reply('playlists',{rows:[]})
  assert.equal(view().rights,'ok')
  assert.equal(calls.length,0)
})
test('latest navigation wins while first connection is busy',async()=>{
  const {shelf,reply,calls,view}=fixture()
  shelf.start()
  shelf.open('history')
  shelf.open('find',' A ')
  assert.equal(calls.length,1)
  await reply('songs',{code:'subscription'})
  await reply('find',{}, {term:'A'})
  assert.equal(view().page.tab,'search')
  assert.equal(view().query,'A')
  assert.equal(view().page.rows[0],song)
  assert.equal(calls.length,0)
})
test('page requests do not duplicate and returning from an album keeps the original page',async()=>{
  const {shelf,reply,calls,view}=fixture()
  shelf.open('playlists')
  await reply('playlists',{rows:[list],more:12})
  shelf.more();shelf.more()
  assert.equal(calls.length,1)
  await reply('playlists',{rows:[list],more:12},{offset:12})
  assert.equal(view().page.more,0)
  const frame=view().page
  shelf.enter(list)
  await reply('children',{}, {ref:list.ref})
  shelf.back()
  assert.equal(view().page,frame)
  assert.equal(view().page.rows.length,2)
  assert.equal(calls.length,0)
})
test('history opens during playback startup without a duplicate command',async()=>{
  const {shelf,reply,calls,played}=fixture()
  shelf.open('songs')
  await reply('songs')
  shelf.enter(song);shelf.enter(song);shelf.open('history')
  assert.equal(calls.length,2)
  await reply('play',{preview:true},{ref:song.ref})
  await reply('history')
  assert.deepEqual(played,[[song,true]])
  assert.equal(calls.length,0)
})
test('a new album page can finish before playback without changing the selected context',async()=>{
  const {shelf,calls,played,view,reply}=fixture()
  const second={...song,title:'D',ref:'f'.repeat(24)}
  shelf.start()
  await reply('songs',{rows:[song,second],more:17})
  shelf.enter(song)
  const play=calls.shift()
  shelf.open('playlists')
  await reply('playlists',{rows:[list]})
  shelf.enter(list)
  await reply('children',{rows:[second]},{ref:list.ref})
  assert.equal(view().selection,song)
  assert.equal(view().page.item,list)
  shelf.enter(second)
  assert.equal(calls.length,0)
  shelf.back()
  assert.equal(view().page.kind,'playlists')
  calls.push(play)
  await reply('play',{}, {ref:song.ref,following:[second.ref],source:{kind:'songs',offset:17}})
  assert.equal(view().page.kind,'playlists')
  assert.equal(view().selection,null)
  assert.deepEqual(played,[[song,false]])
  shelf.close()
})
test('a tap passes a slow next page and preserves the displayed suffix and cursor',async()=>{
  const {shelf,reply,calls,played,view}=fixture()
  const b={...song,ref:'b'.repeat(24)}
  shelf.start()
  await reply('songs',{rows:[song,b,b],more:17})
  shelf.more()
  const slow=calls.shift()
  shelf.enter(song)
  shelf.enter(b)
  assert.equal(calls.length,1)
  assert.equal(view().selection,song)
  await reply('play',{}, {ref:song.ref,following:[b.ref,b.ref],source:{kind:'songs',offset:17}})
  assert.deepEqual(played,[[song,false]])
  assert.equal(view().page.pending,true)
  assert.equal(view().selection,null)
  calls.push(slow)
  await reply('songs',{rows:[b]},{offset:17})
  assert.equal(view().page.pending,false)
  assert.deepEqual(view().page.rows,[song,b,b,b])
})
test('refresh can finish during playback without changing the pending choice',async()=>{
  const {shelf,reply,calls,played,view}=fixture()
  const b={...song,ref:'b'.repeat(24)}
  shelf.start()
  await reply('songs')
  shelf.retry()
  shelf.enter(song)
  assert.equal(calls.length,2)
  await reply('songs',{rows:[b]},{refresh:true})
  assert.deepEqual(view().page.rows,[b])
  assert.equal(view().selection,song)
  shelf.enter(b)
  await reply('play',{preview:true},{ref:song.ref})
  assert.deepEqual(played,[[song,true]])
  assert.equal(calls.length,0)
})
test('reset and close ignore both outstanding replies and only cancel reads on close',async()=>{
  for (const action of ['reset','close']) {
    const {shelf,reply,calls,played,view,notices}=fixture()
    shelf.start()
    await reply('songs',{more:12})
    shelf.more()
    shelf.enter(song)
    shelf[action]()
    await reply('songs',{code:'login',signed:false},{offset:12})
    await reply('play',{}, {ref:song.ref,source:{kind:'songs',offset:12}})
    if (action==='close') assert.equal(calls.shift().op,'music.cancel')
    else assert.equal(view().page,null)
    assert.equal(calls.length+played.length+notices.length,0)
  }
})
test('a concurrent sign-out wins over a late successful read or play',async()=>{
  for (const refused of ['play','songs']) {
    const {shelf,reply,calls,played,view}=fixture()
    shelf.start()
    await reply('songs')
    shelf.retry()
    shelf.enter(song)
    const request={play:{ref:song.ref},songs:{refresh:true}}
    if (refused==='play') calls.reverse()
    await reply(refused,{code:'login',signed:false},request[refused])
    const late=refused==='play'?'songs':'play'
    await reply(late,{},request[late])
    assert.equal(view().signed,false)
    assert.equal(view().page.code,'login')
    assert.equal(view().selection,null)
    assert.deepEqual(view().page.rows,[])
    assert.deepEqual(played,[])
  }
})
test('a page from a different storefront cannot append to the displayed songs',async()=>{
  const {shelf,reply,view}=fixture()
  shelf.start()
  await reply('songs',{more:12})
  shelf.more()
  await reply('songs',{region:'cn'},{offset:12})
  assert.equal(view().region,'cn')
  assert.equal(view().page.code,'missing')
  assert.deepEqual(view().page.rows,[])
})
test('a superseded page can revoke access, but cannot restore cached songs or a late selection',async()=>{
  for (const code of ['login','denied','subscription']) {
    const {shelf,reply,calls,view,played}=fixture()
    shelf.start()
    assert.equal(view().accessRevision,0)
    await reply('songs',{more:12})
    shelf.open('charts')
    await reply('charts')
    shelf.open('songs')
    shelf.more()
    shelf.open('charts')
    shelf.enter(song)
    await reply('songs',{code,signed:code!=='login'},{offset:12})
    assert.equal(view().accessRevision,1)
    assert.equal(view().page.kind,'charts')
    assert.equal(view().selection,null)
    await reply('play',{}, {ref:song.ref})
    assert.equal(view().signed,code!=='login')
    assert.deepEqual(played,[])
    shelf.open('songs')
    assert.deepEqual(view().page.rows,[])
    assert.equal(calls.length,1)
    await reply('songs',{rows:[]})
    assert.equal(view().accessRevision,code==='login'?2:1)
  }
})
test('a rejected first child has no route back to the old personal page',async()=>{
  for (const result of [{code:'login',signed:false},{code:'denied',region:undefined},
                        {code:'subscription'},{region:'cn'}]) {
    const {shelf,reply,view,calls}=fixture()
    shelf.open('playlists')
    await reply('playlists',{rows:[list]})
    shelf.enter(list)
    await reply('children',result,{ref:list.ref})
    shelf.back()
    assert.equal(view().accessRevision,1)
    assert.equal(view().page.parent,null)
    assert.equal(view().page.item,null)
    assert.deepEqual(view().page.rows,[])
    shelf.open('playlists')
    assert.equal(calls.length,1)
  }
})
test('revocation drops an unsent child reference and clears a cached personal destination',async()=>{
  for (const child of [true,false]) {
    const {shelf,reply,view,calls}=fixture()
    shelf.open('playlists')
    await reply('playlists',{rows:[list]})
    shelf.open('albums')
    shelf.open('playlists')
    if (child) shelf.enter(list)
    await reply('albums',{code:'login',signed:false})
    assert.equal(calls.length,0)
    assert.equal(view().page.pending,false)
    assert.equal(view().page.parent,null)
    assert.equal(view().page.code,'login')
    assert.deepEqual(view().page.rows,[])
  }
})
test('reset isolates new reads from an old refusal, including its access revision',async()=>{
  const {shelf,reply,view}=fixture()
  shelf.start()
  shelf.reset()
  assert.equal(view().accessRevision,1)
  shelf.start()
  await reply('songs',{code:'login',signed:false})
  assert.equal(view().accessRevision,1)
  await reply('songs')
  assert.equal(view().accessRevision,1)
  assert.equal(view().rights,'ok')
  shelf.reset()
  assert.equal(view().accessRevision,2)
})
test('cross-storefront play cannot publish an old selection or let a late refresh repopulate it',async()=>{
  const {shelf,reply,view,calls,played}=fixture()
  shelf.start()
  await reply('songs')
  shelf.retry()
  shelf.enter(song)
  calls.reverse()
  await reply('play',{region:'cn'},{ref:song.ref})
  await reply('songs',{}, {refresh:true})
  assert.equal(view().accessRevision,1)
  assert.equal(view().region,'cn')
  assert.equal(view().selection,null)
  assert.deepEqual(view().page.rows,[])
  assert.deepEqual(played,[])
})
test('back from a queued child does not issue a duplicate read of the same cursor',async()=>{
  const {shelf,reply,view,calls}=fixture()
  shelf.open('playlists')
  await reply('playlists',{rows:[list],more:12})
  shelf.more()
  shelf.enter(list)
  shelf.back()
  shelf.more()
  assert.equal(view().page.pending,true)
  await reply('playlists',{rows:[list]},{offset:12})
  assert.equal(calls.length,0)
  assert.equal(view().page.rows.length,2)
})
test('account reset and disposal discard outstanding results including cover art',async()=>{
  const {shelf,reply,calls,view}=fixture()
  shelf.start()
  shelf.reset()
  await reply('songs')
  assert.equal(view().page,null)
  assert.equal(view().signed,undefined)
  shelf.open('find','A')
  shelf.close()
  await reply('find',{}, {term:'A'})
  assert.equal(calls.shift().op,'music.cancel')
  assert.equal(view().page.rows.length,0)
})

test('returning to a warm category or album restores its prefix and position without fetching',async()=>{
  const {shelf,view,reply,calls}=fixture()
  shelf.start()
  await reply('songs',{more:12})
  const songs=view().page
  songs.scroll=488
  shelf.open('songs')
  shelf.open('playlists')
  await reply('playlists',{rows:[list]})
  shelf.enter(list)
  await reply('children',{}, {ref:list.ref})
  const album=view().page
  shelf.open('songs')
  assert.equal(view().page,songs)
  assert.equal(songs.scroll,488)
  shelf.open('playlists')
  shelf.enter(list)
  assert.equal(view().page,album)
  shelf.back()
  assert.equal(view().page.kind,'playlists')
  assert.equal(calls.length,0)
  shelf.reset()
  shelf.start()
  assert.equal(view().page.rows.length,0)
  await reply('songs')
})
test('refresh is explicit and atomic, offline retains songs but signed-out evicts them',async()=>{
  const {shelf,view,reply,notices}=fixture()
  shelf.start()
  await reply('songs',{more:12})
  shelf.retry()
  assert.deepEqual(view().page.rows,[song])
  await reply('songs',{code:'network'},{refresh:true})
  assert.deepEqual(view().page.rows,[song])
  assert.equal(notices.length,1)
  shelf.retry()
  await reply('songs',{rows:[{...song,title:'new'}]},{refresh:true})
  assert.deepEqual(view().page.rows.map(s=>s.title),['new'])
  shelf.retry()
  await reply('songs',{code:'login',signed:false},{refresh:true})
  assert.deepEqual(view().page.rows,[])
  shelf.open('songs')
  assert.equal(view().page.pending,true)
  await reply('songs')
})
test('queued navigation cannot steal the UI after returning to a cached page',async()=>{
  const {shelf,view,calls,reply}=fixture()
  shelf.start()
  await reply('songs')
  shelf.open('albums')
  shelf.open('history')
  shelf.open('songs')
  await reply('albums')
  assert.equal(calls.length,0)
  assert.equal(view().page.kind,'songs')
  assert.equal(view().page.pending,false)
})

test('a tap retains its exact suffix including repeats and the next API cursor, not a visible row number', async()=>{
  const {shelf,reply}=fixture()
  const b={...song,ref:'b'.repeat(24)}
  shelf.open('find','Piano')
  await reply('find',{rows:[song,b,{...song,available:false},{...song},{...song}],more:13},{term:'Piano'})
  shelf.more()
  await reply('find',{rows:[{...song}],more:0},{term:'Piano',offset:13})
  shelf.enter(b)
  await reply('play',{}, {ref:b.ref,following:[song.ref,song.ref],source:{kind:'find',offset:13,term:'Piano'}})
  shelf.open('playlists')
  await reply('playlists',{rows:[list]})
  shelf.enter(list)
  await reply('children',{rows:[song,b],more:17},{ref:list.ref})
  shelf.enter(b)
  await reply('play',{}, {ref:b.ref,source:{kind:'children',offset:17,ref:list.ref}})
})

test('a refusal from the new page cancels the in-flight selection and drops saved rows',async()=>{
  const {shelf,calls,played,view,reply}=fixture()
  shelf.start()
  await reply('songs')
  shelf.enter(song)
  const pending=calls.shift()
  shelf.open('playlists')
  await reply('playlists',{code:'login',signed:false,rows:[]})
  assert.equal(view().selection,null)
  assert.equal(view().page.kind,'playlists')
  assert.equal(view().signed,false)
  calls.push(pending)
  await reply('play',{}, {ref:song.ref})
  assert.deepEqual(played,[])
  assert.equal(view().signed,false)
  shelf.open('songs')
  assert.equal(view().page.rows.length,0)
  await reply('songs',{code:'login',signed:false,rows:[]})
  shelf.close()
})

function coldPage() {
  const {ref,...row} = song
  return {tag:'a'.repeat(32),region:'us',rows:[row]}
}
test('a cold tap uses the new live handle and continuation only after the batch matches',async()=>{
  const {shelf,reply,view,calls,played,jobs}=timed()
  const cached=coldPage()
  shelf.start(null,cached)
  assert.equal(view().page.rows[0].ref,undefined)
  assert.equal(view().signed,undefined)
  shelf.enter(cached.rows[0])
  assert.equal(view().page.choice,cached.rows[0])
  assert.equal(calls.length,1)
  await reply('songs',{tag:cached.tag,more:12})
  assert.equal(jobs.size,0)
  assert.equal(view().selection,song)
  assert.equal(view().page.rows.length,1)
  await reply('play',{}, {ref:song.ref,source:{kind:'songs',offset:12}})
  assert.deepEqual(played,[[song,false]])
  shelf.close()
})
test('two taps cancel and a different song replaces the cold selection',async()=>{
  const {shelf,reply,view,calls,jobs}=timed()
  const a=coldPage(), b={...song,title:'B',ref:'b'.repeat(24)}
  a.rows.push({...a.rows[0],title:'B'})
  shelf.start(null,a)
  for (const i of [0,0]) shelf.enter(a.rows[i])
  assert.equal(jobs.size,0)
  assert.equal(view().page.choice,null)
  for (const i of [0,1]) shelf.enter(a.rows[i])
  assert.equal(view().page.choice,a.rows[1])
  await reply('songs',{tag:a.tag,rows:[song,b]})
  assert.equal(calls[0].args.ref,b.ref)
  await reply('play',{}, {ref:b.ref})
  shelf.close()
})
test('a stale cold gesture never crosses a navigation, cover, suspension or access change',async()=>{
  for (const mode of ['new','hidden','titles','duration','unavailable','missing','region','logout',
                      'denied','nav','cancel','reset','dispose','network','nohandle']) {
    const {shelf,reply,view,calls,played,hide,run,jobs}=timed()
    const cached=coldPage()
    shelf.start(null,cached)
    shelf.enter(cached.rows[0])
    const response={tag:cached.tag}
    if (mode==='new') response.tag='b'.repeat(32)
    if (mode==='hidden') hide()
    if (mode==='titles') response.rows=[{...song,title:'C'}]
    if (mode==='duration') response.rows=[{...song,duration:300}]
    if (mode==='unavailable') response.rows=[{...song,available:false}]
    if (mode==='missing') response.rows=[]
    if (mode==='region') response.region='cn'
    if (mode==='logout') response.signed=false
    if (mode==='denied') response.code='denied'
    if (mode==='network') response.code='network'
    if (mode==='nohandle') response.rows=cached.rows
    if (mode==='nav') shelf.open('albums')
    if (mode==='reset') shelf.reset()
    if (mode==='dispose') shelf.close()
    if (mode==='cancel') shelf.cancelChoice()
    await reply('songs',response)
    assert.equal(jobs.size,0,mode)
    assert.deepEqual(played,[],mode)
    assert.equal(calls.some(c=>c.args?.kind==='play'),false,mode)
    if (mode!=='dispose') assert.ok(!view().page?.cached,mode)
    shelf.close()
  }
})
test('cold cache rejects reusable references and is never mixed with a warm page',async()=>{
  for (const invalid of [{tag:'bad'}, {rows:[song]}, {rows:[list]}, {region:'CN'}, {rows:[]}]) {
    const {shelf,reply,view}=timed()
    shelf.start(null,{...coldPage(),...invalid})
    assert.deepEqual(view().page.rows,[])
    await reply('songs')
    shelf.close()
  }
})
