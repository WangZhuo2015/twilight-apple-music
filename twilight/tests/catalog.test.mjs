import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'

const script = new vm.Script(readFileSync(new URL('../../apps/apple_catalog.js', import.meta.url), 'utf8'))
const song = {id:'1234',type:'songs',attributes:{name:'A / B',durationInMillis:115467,playParams:{id:'1234'}}}
const lib = {id:'i.L1',type:'library-songs',attributes:{...song.attributes,playParams:{catalogId:'1234'}}}
function setup(ops = {}, browser = {}) {
  const calls = []
  const kit = {api:{music:async (path,args) => {
    calls.push({path,...args})
    return ops.read ? ops.read(path,args) : {data:{data:[lib],next:'/v1/me/library/songs?offset=12'}}
  }},storefrontId:'us',isAuthorized:true, ...ops}
  const location = new URL('https://music.apple.com/library/albums?l=zh-Hans')
  const MusicKit={getInstance:()=>kit}
  const run = script.runInNewContext({window:{...browser,MusicKit},location,URL,
    document:browser.document,createImageBitmap:browser.createImageBitmap,
    performance:browser.performance ?? performance,AbortController,AbortSignal,fetch:browser.fetch,setTimeout,clearTimeout,TextEncoder,DOMParser:browser.DOMParser})
  return {run, kit, calls, location,setItem:Item=>{MusicKit.MediaItem=Item}}
}

test('restore existing session before queries, never treat refusal as empty library',async()=>{
  const {run,calls,kit,location}=setup({isAuthorized:false,read:()=>({data:{errors:[{status:'400',code:'40015'}]}})})
  assert.equal((await run({kind:'charts',restoring:true})).code,'starting')
  assert.equal((await run({kind:'songs'})).code,'login')
  assert.equal(calls.length,0)
  kit.isAuthorized=true
  const r=await run({kind:'songs'})
  assert.equal(r.code,'subscription')
  assert.equal(r.signed,true)
  assert.equal(r.rows,undefined)
  location.pathname='/login'
  assert.equal((await run({kind:'songs'})).code,'starting')
  assert.equal(calls.length,2)
})
test('only prepare the signed private library once, without starting audio or requiring DOM features',async()=>{
  const hints=[]
  const doc={body:{style:{}},head:{append:link=>hints.push(link)},createElement:name=>({name})}
  const {run,kit,location}=setup({isAuthorized:false},{document:doc})
  await run({kind:'songs',offset:0})
  kit.isAuthorized=true
  location.pathname='/login'
  await run({kind:'songs',offset:0})
  location.pathname='/us/library/songs'
  assert.equal((await run({kind:'songs',offset:0})).code,'starting')
  location.pathname='/us/library/albums'
  await run({kind:'songs',offset:12})
  assert.deepEqual(doc.body.style,{})
  assert.equal(hints.length,0)
  for (let i=0;i<2;i++) assert.equal((await run({kind:'songs',offset:0})).code,'ok')
  assert.equal(doc.body.style.contentVisibility,'hidden')
  assert.deepEqual(hints,[{name:'link',rel:'preconnect',href:'https://play.itunes.apple.com',crossOrigin:'anonymous'}])
  const fallback=setup({},{document:{body:{},head:{}}})
  assert.equal((await fallback.run({kind:'songs',offset:0})).code,'ok')
})
test('only ask for subscription state after a personal access refusal',async()=>{
  for (const active of [false,true,undefined,null,0,'false']) {
    const {run,calls}=setup({read:(path)=>{
      if (path==='/v1/me/account')
        return {data:{meta:{subscription:{active,owner:'private'}},data:[{private:true}]}}
      throw {errors:[{status:400,code:'40015'}]}
    }})
    const reply=await run({kind:'songs',offset:0})
    assert.equal(reply.code,'subscription')
    assert.equal(reply.subscriptionActive,typeof active==='boolean'?active:undefined)
    assert.equal(JSON.stringify(reply).includes('private'),false)
    assert.deepEqual(calls[1],{path:'/v1/me/account',meta:'subscription'})
    await run({kind:'charts',offset:0})
    assert.equal(calls.length,3)
  }
})
test('failed status read preserves refusal and a subsequent library read can recover directly',async()=>{
  let granted=false
  const {run,calls}=setup({read:path=>{
    if (path==='/v1/me/account')throw {response:{status:401}}
    if (!granted) throw {errors:[{status:400,code:'40015'}]}
    return {data:{data:[lib]}}
  }})
  const first=await run({kind:'songs',offset:0})
  assert.equal(first.code,'subscription')
  assert.equal(first.signed,true)
  assert.equal('subscriptionActive' in first,false)
  granted=true
  assert.equal((await run({kind:'songs',offset:0})).rows[0].id,lib.id)
  assert.equal(calls.length,3)
})
test('library paging, metadata normalization, region-bound catalog and drilldown',async()=>{
  const {run,calls}=setup()
  const first=await run({kind:'songs',offset:0})
  assert.deepEqual(calls[0],{path:'/v1/me/library/songs',limit:12,offset:0})
  assert.equal(first.more,12)
  assert.equal(first.rows[0].catalogId,'1234')
  assert.equal(first.rows[0].duration,115)
  assert.equal(first.rows[0].available,true)
  for(const [type,end] of [['library-playlists','/v1/me/library/playlists/1/tracks'],
    ['library-artists','/v1/me/library/artists/1/albums'],['albums','/v1/catalog/us/albums/1/tracks']]){
    await run({kind:'children',offset:0,item:{id:'1',type}})
    assert.equal(calls.at(-1).path,end)
  }
  assert.equal((await run({kind:'children',item:{id:'../x',type:'albums'}})).code,'missing')
})
test('search stays in selected scope and passes terms as values',async()=>{
  const {run,calls}=setup({read:(_,q)=>({data:{results:{[q.types]:{data:[song]}}}})})
  for (const kind of ['find','findLists','findAlbums','mine']){
    const term='夜 & % <button> ()'
    const r=await run({kind,term,offset:12})
    assert.equal(calls.at(-1).path,kind==='mine'?'/v1/me/library/search':'/v1/catalog/us/search')
    assert.equal(calls.at(-1).term,term)
    assert.equal(calls.at(-1).offset,12)
    assert.equal(r.rows[0].title,'A / B')
  }
})
test('no automatic play, exact library match, distinguish preview and complete playback',async()=>{
  let plays=0
  const {run,kit}=setup({setQueue:async args=>{
    assert.equal(args.song,'1234')
    kit.queue={items:[song]}
  },play:async()=>{plays++;kit.isPlaying=true;kit.nowPlayingItem=song},currentPlaybackDuration:30})
  const item=(await run({kind:'songs',offset:0})).rows[0]
  assert.equal(plays,0)
  assert.equal((await run({kind:'play',item})).preview,true)
  kit.currentPlaybackDuration=115.467
  assert.equal((await run({kind:'play',item})).preview,false)
  kit.setQueue=async()=>{kit.queue={items:[{id:'999'}]}}
  assert.equal((await run({kind:'play',item})).code,'unavailable')
  assert.equal(plays,2)
})
function streaming(options={}) {
  const messages=[], listeners=new Map()
  const audio={tagName:'AUDIO',duration:Infinity,currentTime:1,paused:false,ended:false,playbackRate:1}
  const mediaSession={setPositionState:value=>messages.push(value)}
  function addEventListener(type, fn, {signal}) {
    assert.ok(!listeners.has(type),'duplicate listener: '+type)
    listeners.set(type,fn)
    signal.addEventListener('abort',()=>listeners.delete(type))
  }
  const browser={...options,navigator:{mediaSession},addEventListener,
    document:{...options.document,addEventListener,querySelectorAll:()=>[audio]}}
  const {run,kit}=setup({
    currentPlaybackDuration:115,
    async setQueue(){this.queue={items:[song]}},
    async play(){this.isPlaying=true;this.nowPlayingItem=song},
  },browser)
  const fire=(type,target=audio)=>listeners.get(type)({type,target})
  const play=()=>run({kind:'play',item:{type:'songs',id:song.id,duration:115}})
  return {play,run,kit,fire,messages,listeners,audio,mediaSession}
}
test('spare buffer warms at most one upcoming jacket, shares its request and allows a foreground retry',async()=>{
  const calls=[]
  let resolve, ahead=1
  const {kit,play,run,audio,fire}=streaming({fetch:(url,flags)=>{
    calls.push([url,flags.priority,flags.credentials])
    return new Promise(done=>{resolve=done})
  }})
  await play()
  const artwork={url:'https://art.mzstatic.com/image/thumb/{w}x{h}bb.jpg'}
  const next={...song,id:'321',attributes:{...song.attributes,name:'Next',artwork}}
  kit.queue={position:0,items:[song,next,{...song,id:'654',attributes:{...song.attributes,
    artwork:{url:artwork.url.replace('bb','cc')}}}]}
  audio.currentTime=185
  audio.buffered={length:1,start:()=>180,end:()=>audio.currentTime+ahead}
  const tick=t=>{kit.currentPlaybackTime=t;fire('timeupdate')}
  tick(5)
  ahead=5
  tick(2)
  tick(101)
  kit.shuffleMode=1
  tick(6)
  kit.shuffleMode=0
  kit.repeatMode=2
  tick(7)
  kit.repeatMode=0
  audio.seeking=true
  tick(8)
  audio.seeking=false
  assert.deepEqual(calls,[])
  tick(9)
  tick(10)
  assert.deepEqual(calls,[['https://art.mzstatic.com/image/thumb/640x640bb.jpg','low','omit']])
  kit.nowPlayingItem=next
  kit.queue.position=1
  const request={kind:'artwork',title:'Next',duration:115}
  const pending=run(request)
  assert.equal(calls.length,1,'foreground coalesces with the ongoing load')
  resolve({ok:false,status:503})
  assert.equal((await pending).retryJacket,true)
  const retry=run(request)
  assert.equal(calls[1][1],'auto')
  resolve({ok:false,status:404})
  assert.equal((await retry).code,'ok')
  tick(1)
  assert.equal(calls.length,2)
})

function upcoming() {
  class DOMParser {
    parseFromString(){
      const p={textContent:'line',getAttribute:()=> '0.5'}
      const body={getElementsByTagNameNS:()=>[p]}
      return {documentElement:{localName:'tt'},getElementsByTagNameNS:(_,n)=>n==='body'?[body]:[]}
    }
  }
  const stream=streaming({DOMParser})
  const {kit,run,fire,audio}=stream
  const next={...song,id:'777',attributes:{...song.attributes,name:'Next',playParams:{id:'777'}}}
  const calls=[]
  kit.api.music=async path=>{
    calls.push(path)
    return {data:{data:[{attributes:{ttml:'<tt/>'}}]}}
  }
  async function begin() {
    await stream.play()
    kit.queue={position:0,items:[song,next],nextPlayableItem:next}
    audio.preload='metadata'
    audio.buffered={length:1,start:()=>30,end:()=>audio.currentTime+10}
    audio.currentTime=35
  }
  const tick=async t=>{
    kit.currentPlaybackTime=t
    fire('timeupdate')
    await new Promise(resolve=>setImmediate(resolve))
  }
  const take=()=>{
    kit.nowPlayingItem=next
    kit.queue.position=1
    return run({kind:'lyrics',title:'Next',duration:115,generation:2})
  }
  return {...stream,calls,next,begin,tick,take}
}

test('only prepare the accepted successor with headroom, including a shared media timeline',async()=>{
  const {begin,kit,calls,next,tick,take,audio}=upcoming()
  await begin()
  kit.queue.nextPlayableItem=song
  await tick(9)
  assert.equal(audio.preload,'metadata')
  kit.queue.nextPlayableItem=next
  audio.buffered.end=()=>audio.currentTime+2
  await tick(10)
  assert.equal(audio.preload,'metadata')
  audio.buffered.end=()=>audio.currentTime+10
  await tick(2)
  assert.equal(audio.preload,'auto')
  audio.buffered.end=()=>audio.currentTime+6
  await tick(12)
  audio.buffered.end=()=>audio.currentTime+10
  for (const key of ['shuffleMode','repeatMode']) {
    kit[key]=1
    await tick(13)
    kit[key]=0
  }
  await tick(109)
  assert.equal(calls.length,0)
  await tick(14)
  kit.queue.items[1]={...next}
  await tick(15)
  assert.equal(kit.queue.position,0)
  assert.equal(kit.nowPlayingItem,song)
  assert.equal(audio.currentTime,35)
  const result=await take()
  assert.equal(result.lines[0][0],500)
  assert.deepEqual(calls,['/v1/catalog/us/songs/777/lyrics'])
})
test('preparation failure never poisons a current read or causes a retry loop',async()=>{
  const {begin,kit,calls,tick,take}=upcoming()
  await begin()
  const music=kit.api.music
  let failures=0
  kit.api.music=async()=>{failures++;throw Error('offline')}
  await tick(9)
  await tick(10)
  assert.equal(failures,1)
  kit.api.music=music
  assert.equal((await take()).code,'ok')
  assert.equal(calls.length,1)
})
test('queued data is discarded on replacement, logout and storefront change',async()=>{
  for (const change of ['slot','login','region']) {
    const {begin,kit,run,calls,tick,take}=upcoming()
    await begin()
    const music=kit.api.music
    let release
    kit.api.music=()=>new Promise(resolve=>{release=resolve})
    await tick(9)
    if (change==='slot') kit.queue.items[1]=song
    if (change==='region') kit.storefrontId='uk'
    if (change==='login') {
      kit.isAuthorized=false
      assert.equal((await run({kind:'songs'})).code,'login')
      kit.isAuthorized=true
    }
    release({data:{data:[{attributes:{ttml:'<tt/>'}}]}})
    await new Promise(resolve=>setImmediate(resolve))
    kit.api.music=music
    assert.equal((await take()).code,'ok')
    assert.equal(calls.length,1)
  }
})

test('a finished next-cover decode is reused at the cut and stays inside the signed-in player',async()=>{
  let reads=0, decodes=0, closed=0
  const jpeg='data:image/jpeg;base64,/9j/AA=='
  const {kit,run,play,audio,fire}=streaming({
    fetch:async()=>{
      reads++
      return {ok:true,status:200,headers:{get:k=>k==='content-type'?'image/jpeg':'23'},
        blob:async()=>({size:23})}
    },
    createImageBitmap:async(_,options)=>{
      assert.equal(options.resizeWidth,640)
      assert.equal(options.resizeHeight,640)
      decodes++
      return {close(){closed++}}
    },
    document:{createElement(){return {
      getContext(){return {canvas:this,drawImage(){},getImageData:()=>({data:new Uint8Array(12*12*4)})}},
      toDataURL:()=>jpeg,
    }}},
  })
  await play()
  kit.queue.position=0
  const artwork={url:'https://art.mzstatic.com/image/thumb/{w}x{h}bb.jpg'}
  const next={...song,id:'567',attributes:{...song.attributes,name:'D',artwork}}
  kit.queue.items.push(next)
  audio.currentTime=12
  audio.buffered={length:1,start:()=>0,end:()=>27}
  fire('timeupdate')
  await flush()
  assert.deepEqual([reads,decodes,closed],[1,1,1])
  kit.queue.position=1
  kit.nowPlayingItem=next
  const request={kind:'artwork',title:'D',duration:115}
  const result=await run(request)
  assert.equal(result.jacket,jpeg)
  assert.equal(result.tones.length,3)
  assert.equal(result.image,undefined)
  assert.deepEqual([reads,decodes,closed],[1,1,1])
  kit.isAuthorized=false
  await run({kind:'songs',offset:0})
  kit.isAuthorized=true
  await run(request)
  assert.deepEqual([reads,decodes,closed],[2,2,2])
})

test('no repeated background artwork after failure or account change',async()=>{
  let reads=0
  const {kit,play,audio,fire}=streaming({fetch:async()=>{ reads++; throw Error('no network') }})
  await play()
  kit.queue.position=0
  const artwork={url:'https://art.mzstatic.com/image/thumb/{w}x{h}bb.jpg'}
  kit.queue.items.push({...song,id:'567',attributes:{...song.attributes,artwork}})
  audio.currentTime=10
  audio.buffered={length:1,start:()=>0,end:()=>35}
  fire('timeupdate')
  await flush()
  fire('timeupdate')
  await flush()
  assert.equal(reads,1)
  kit.isAuthorized=false
  kit.queue.items[1]={...kit.queue.items[1],id:'987'}
  fire('timeupdate')
  await flush()
  assert.equal(reads,1)
})

test('MSE publishes the finite MusicKit clock, follows seeks and clears on end and page exit',async()=>{
  const {play,fire,messages,audio,listeners}=streaming()
  assert.equal((await play()).code,'ok')
  assert.deepEqual({...messages[0]},{duration:115,position:1,playbackRate:1})
  fire('timeupdate')
  assert.equal(messages.length,1)
  audio.currentTime=26.3
  fire('seeked')
  assert.equal(messages.at(-1).position,26.3)
  audio.currentTime=52
  fire('timeupdate')
  assert.equal(messages.at(-1).position,52)
  fire('seeked',{...audio,currentTime:78})
  assert.equal(messages.at(-1).position,52)
  audio.paused=true
  fire('pause')
  audio.paused=false
  audio.currentTime=52.1
  fire('playing')
  assert.equal(messages.at(-1).position,52.1)
  audio.ended=true
  fire('ended')
  assert.equal(messages.at(-1),undefined)
  audio.ended=false
  audio.currentTime=0
  assert.equal((await play()).code,'ok')
  assert.equal(messages.at(-1).position,0)
  fire('pagehide')
  assert.equal(listeners.size,0)
  assert.equal(messages.at(-1),undefined)
})
test('real previews, live audio, loading clocks and unsupported media sessions never get invented lengths',async()=>{
  const {play,kit,fire,messages,audio,mediaSession}=streaming()
  audio.duration=29.8
  kit.currentPlaybackDuration=29
  assert.equal((await play()).preview,true)
  assert.equal(messages.length,0)
  audio.duration=Infinity
  for (const invalid of [0,NaN,Infinity,-1,604800]) {
    kit.currentPlaybackDuration=invalid
    fire('playing')
  }
  assert.equal(messages.length,0)
  kit.currentPlaybackDuration=115
  fire('timeupdate')
  assert.equal(messages.at(-1).duration,115)
  audio.duration=29.98
  fire('durationchange')
  assert.equal(messages.at(-1),undefined)
  audio.duration=Infinity
  mediaSession.setPositionState=()=>{throw Error('unavailable')}
  assert.equal((await play()).code,'ok')
})
test('the last MSE fragment preserves the same clock only for the same item and source',async()=>{
  for (const changed of ['item','source','duration','media','end']) {
    const {play,kit,fire,messages,audio}=streaming()
    kit.currentPlaybackDuration=184
    await play()
    audio.currentTime=140
    audio.duration=183.92
    fire('durationchange')
    assert.deepEqual({...messages.at(-1)},{duration:184,position:140,playbackRate:1})
    audio.currentTime=181.42
    fire('timeupdate')
    assert.equal(messages.at(-1).position,181.42)
    if(changed==='item') kit.nowPlayingItem={...song,id:'other'}
    if(changed==='duration') kit.currentPlaybackDuration=183.7
    if(changed==='media') audio.duration=170
    if(changed==='end') fire('ended')
    else fire('playing',changed==='source'?{...audio}:audio)
    assert.equal(messages.at(-1),undefined,changed)
  }
})
test('a continuous MSE timeline publishes the second song clock, including seeks and its final fragment',async()=>{
  const {play,kit,fire,messages,audio}=streaming()
  kit.currentPlaybackDuration=184
  await play()
  kit.nowPlayingItem={...song,id:'second'}
  kit.queue={position:1,items:[song,kit.nowPlayingItem]}
  kit.currentPlaybackDuration=115
  for (const t of [2,5,12,19,72,8,114.2]) {
    audio.currentTime=184+t
    kit.currentPlaybackTime=t
    if(t>100) audio.duration=298.98
    fire(t===8?'seeked':'timeupdate')
    assert.equal(messages.at(-1).duration,115)
    assert.equal(messages.at(-1).position,t)
  }
  audio.duration=29
  fire('durationchange')
  assert.equal(messages.at(-1),undefined)
})
test('lyrics are a foreground, signed, current catalogue request with bounded plain lines',async()=>{
  const paragraphs=[['00:01:03.450','Line  2'],['7.2','Line 1'],['250ms','A']]
  let parses=0
  class DOMParser {
    parseFromString(xml,kind){
      parses++
      assert.equal(kind,'application/xml')
      const body={getElementsByTagNameNS:()=>paragraphs.map(([start,textContent])=>({
        textContent,getAttribute:()=>start,querySelector:()=>null}))}
      return {documentElement:{localName:'tt'},getElementsByTagNameNS:(_,n)=>n==='body'?[body]:[]}
    }
  }
  let ttml='<tt/>'
  const {run,kit,calls}=setup({nowPlayingItem:lib,currentPlaybackDuration:115.4,
    read:()=>({data:{data:[{attributes:{ttml}}]}})},{DOMParser})
  const ask=(extra={})=>run({kind:'lyrics',title:'A / B',duration:115,...extra})
  const lines=async()=>JSON.parse(JSON.stringify((await ask()).lines))
  assert.equal((await ask({title:'stale'})).code,'missing')
  kit.isAuthorized=false
  assert.equal((await ask()).code,'login')
  kit.isAuthorized=true
  assert.equal(calls.length,0)
  assert.deepEqual(await lines(),[[250,'A'],[7200,'Line 1'],[63450,'Line 2']])
  assert.deepEqual(calls[0],{path:'/v1/catalog/us/songs/1234/lyrics'})
  paragraphs[1][0]='01:02.500'
  assert.equal((await lines())[1][0],62500)
  paragraphs[1][0]=null
  assert.deepEqual(await lines(),[[250,'A'],[63450,'Line 2'],[63450,'Line 1']])
  for(const xml of ['<!DOCTYPE tt><tt/>','<!ENTITY x>']) {
    ttml=xml
    assert.equal((await ask()).code,'unavailable')
  }
  assert.equal(parses,3)
  kit.nowPlayingItem={...song,attributes:{...song.attributes,hasLyrics:false}}
  ttml='<tt>'+' '.repeat(524289)+'</tt>'
  paragraphs.splice(0,paragraphs.length,...Array.from({length:701},(_,i)=>[i+'ms','甲'.repeat(520)]))
  const rows=[]
  let page=await ask()
  do {
    assert.equal(page.code,'ok')
    rows.push(...page.lines)
    if (!page.more) break
    page=await ask({offset:page.more})
  } while (rows.length<702)
  assert.equal(rows.length,701)
  assert.equal(rows.at(-1)[1].length,520)
  assert.equal(parses,4)
  assert.equal(calls.length,6)
})
test('artwork never exports source URLs, limits metadata, and rejects unsafe image origins',async()=>{
  const {run,kit,calls}=setup({currentPlaybackDuration:115})
  for (const url of ['https://example.org/image/thumb/{w}x{h}.jpg',
                     'http://a.mzstatic.com/image/thumb/{w}x{h}.jpg',
                     'data:image/jpeg;base64,/9j/AA']){
    kit.nowPlayingItem={...song,attributes:{...song.attributes,albumName:'B',hasLyrics:true,artwork:{url}}}
    const r=await run({kind:'artwork',title:'A / B',duration:115})
    assert.deepEqual({...r},{code:'ok',signed:true,region:'us',album:'B',hasLyrics:true})
  }
  assert.equal(calls.length,0)
})
test('only transient cover failures can schedule one foreground retry',async()=>{
  for (const status of [0,403,404,408,429,503]) {
    let count=0
    const {run,kit}=setup({currentPlaybackDuration:115},{fetch:async(url,opts)=>{
      count++
      assert.equal(url,'https://art.mzstatic.com/image/thumb/640x640bb.jpg')
      assert.equal(opts.credentials,'omit')
      if(!status)throw Error()
      return {ok:false,status}
    }})
    const artwork={url:'https://art.mzstatic.com/image/thumb/{w}x{h}bb.jpg'}
    kit.nowPlayingItem={...song,attributes:{...song.attributes,artwork,albumName:'Album'}}
    const r=await run({kind:'artwork',title:'A / B',duration:115})
    assert.equal(count,1)
    assert.equal(r.album,'Album')
    assert.equal(!!r.retryJacket,[0,408,503].includes(status))
    assert.ok(!r.jacket && !r.image)
  }
})
test('native transport uses MusicKit on the current item and never replays a stale command',async()=>{
  const called=[]
  const {run,kit}=setup({nowPlayingItem:song,currentPlaybackDuration:115.4,isPlaying:true,
    seekToTime:async n=>called.push(Math.round(n)),pause:()=>called.push('pause'),play:()=>called.push('resume'),
    skipToNextItem:()=>called.push('next'),skipToPreviousItem:()=>called.push('prev')})
  const action=(action,value,extra)=>run({kind:'transport',action,value,title:'A / B',duration:115,playing:true,...extra})
  for(const bad of [{title:'B'},{duration:0},{duration:121},{playing:false}]){
    assert.equal((await action('seek',.46,bad)).code,'missing')
  }
  for(const value of [NaN,'1',-1,2])assert.equal((await action('seek',value)).code,'unsupported')
  assert.equal((await action('seek',.46)).code,'ok')
  for(const a of ['toggle','next','previous'])assert.equal((await action(a)).code,'ok')
  kit.isPlaying=false
  await action('toggle',null,{playing:false})
  assert.deepEqual(called,[53,'pause','next','prev','resume'])
  kit.seekToTime=async()=>{throw Error()}
  assert.equal((await action('seek',.5,{playing:false})).code,'unsupported')
})
test('signed access failures do not ask for another login',async()=>{
  for(const [status,code] of [[401,'denied'],[403,'denied'],[404,'missing'],[429,'limited'],[500,'network']]){
    const {run}=setup({read:()=>{throw {response:{status}}}})
    assert.equal((await run({kind:'albums'})).code,code)
  }
})

test('album tiles share a larger request without blocking or replacing the small song cache',async()=>{
  const picture={url:'https://art.mzstatic.com/image/thumb/{w}x{h}bb.jpg'}
  const track={...lib,attributes:{...lib.attributes,artwork:picture}}
  const record={...track,id:'l.album',type:'library-albums'}
  const requests=[]
  const {run}=setup({read:path=>({data:{data:path.endsWith('/songs')?[track]:[record,{...record,id:'l.second'}]}})},
    {fetch:async(url,flags)=>{
      assert.equal(flags.credentials,'omit')
      assert.equal(flags.priority,'low')
      requests.push(url.split('/').at(-1))
      return {ok:false,status:404}
    }})
  const a=await run({kind:'albums',offset:0}),b=await run({kind:'songs',offset:0})
  assert.equal(a.rows.length,2)
  assert.equal(requests.length,0)
  await Promise.all([run({kind:'thumbs',items:a.rows}),run({kind:'thumbs',items:b.rows})])
  assert.deepEqual(requests.sort(),['112x112bb.jpg','224x224bb.jpg'])
})

test('metadata never waits for a thumbnail, duplicate art coalesces, a refresh and login transition invalidate pages', async()=>{
  const picture={url:'https://art.mzstatic.com/image/thumb/{w}x{h}bb.jpg'}
  const a={...lib,attributes:{...lib.attributes,artwork:picture}}
  const b={...a,id:'i.L2'}
  let finish,downloads=0
  const {run,kit,calls}=setup({read:()=>({data:{data:[a,b]}})},{fetch:(url,flags)=>{
    assert.match(url,/112x112bb.jpg$/)
    assert.equal(flags.credentials,'omit')
    assert.equal(flags.priority,'low')
    downloads++
    return new Promise(resolve=>{finish=resolve})
  }})
  const read=()=>run({kind:'songs',offset:0})
  const first=await read()
  assert.equal(first.rows[0].hasCover,true)
  assert.ok(!JSON.stringify(first).includes('mzstatic'))
  assert.equal(downloads,0)
  const thumbs=run({kind:'thumbs',items:first.rows})
  assert.equal(downloads,1)
  await read()
  assert.equal(calls.length,1)
  await run({kind:'songs',offset:0,refresh:true})
  assert.equal(calls.length,2)
  kit.isAuthorized=false
  assert.equal((await read()).code,'login')
  finish({ok:false,status:404})
  assert.equal((await thumbs).code,'missing')
  kit.isAuthorized=true
  await read()
  assert.equal(calls.length,3)
})

function lineup(browser,count=26) {
  const tracks=Array.from({length:count},(_,i)=>({type:'songs',id:String(i+1),attributes:{
    name:'Song '+i,durationInMillis:130000,playParams:{id:String(i+1),kind:'song'}
  }}))
  class MediaItem {constructor(resource){Object.assign(this,resource)}}
  const data=setup({currentPlaybackDuration:130,repeatMode:0,shuffleMode:0,
    read:(path,{offset,limit})=>({data:{data:tracks.slice(offset,offset+limit),
      next:offset+limit<tracks.length?'/library/songs?offset='+(offset+limit):null}}),
    async setQueue({items,song}) {
      this.queue={items:items || tracks.filter(t=>t.id===song),position:0}
      this.nowPlayingItem=this.queue.items[0]
      this.isPlaying=false
    },
    async play(){this.isPlaying=true},
    async playLater({items,songs}) {
      this.queue.items.push(...(items || songs.map(id=>tracks.find(x=>x.id===id))))
    },
    async changeToMediaAtIndex(slot) {this.queue.position=slot;this.nowPlayingItem=this.queue.items[slot]},
  },browser)
  // Same constructor surface as the browser, only with synthetic resources.
  data.setItem(MediaItem)
  const now=extra=>data.run({kind:'queue',title:data.kit.nowPlayingItem.attributes.name,duration:130,...extra})
  return {...data,tracks,now}
}
const flush=()=>new Promise(resolve=>setImmediate(resolve))
function tap(page,at,source={kind:'songs',offset:page.more}) {
  return {kind:'play',item:page.rows[at],following:page.rows.slice(at+1),source}
}
test('reuse anchors duplicate taps at the page boundary and keeps the next unread cursor',async()=>{
  const {kit,run,calls,tracks}=lineup()
  tracks[7]=tracks[9]=tracks[10]=tracks[12]=tracks[23]=tracks[24]=tracks[6]
  const first=await run({kind:'songs',offset:0})
  const events=[]
  for (const key of ['setQueue','play','changeToMediaAtIndex','playLater']) {
    const original=kit[key]
    kit[key]=async arg=>{events.push(key==='changeToMediaAtIndex'?arg:key);await original.call(kit,arg)}
  }
  assert.equal((await run(tap(first,3))).code,'ok')
  const queue=kit.queue
  assert.equal((await run(tap(first,10))).code,'ok')
  await flush()
  assert.equal(kit.queue,queue)
  assert.equal(queue.position,7)
  assert.deepEqual(events,['setQueue','play',7,'playLater'])
  assert.equal((await run(tap(first,7))).code,'ok')
  assert.equal(queue.position,4)
  const second=await run({kind:'songs',offset:12})
  kit.isPlaying=false
  assert.equal((await run(tap(second,11))).code,'ok')
  await flush()
  assert.equal(queue.position,20)
  assert.equal(kit.isPlaying,true)
  assert.deepEqual(events,['setQueue','play',7,'playLater',4,20,'play','playLater'])
  assert.deepEqual(calls.map(c=>c.offset),[0,12,24])
  assert.deepEqual(Array.from(queue.items,t=>t.id),tracks.slice(3).map(t=>t.id))
})
test('library and catalog IDs can describe one recording without merging different library entries',async()=>{
  const {kit,run,tracks}=lineup()
  tracks[1]=lib
  tracks[2]={...lib,id:'i.L2'}
  const page=await run({kind:'songs',offset:0})
  await run(tap(page,0))
  const queue=kit.queue
  queue.items[1]=queue.items[2]=song
  assert.equal((await run(tap(page,2))).code,'ok')
  assert.equal(kit.queue,queue)
  assert.equal(queue.position,2)
  const pick=tap(page,1)
  pick.item=page.rows[2]
  assert.equal((await run(pick)).code,'ok')
  assert.notEqual(kit.queue,queue)
  assert.equal(kit.nowPlayingItem.id,'i.L2')
})
test('rebuild when the source, cursor, selected suffix or actual queue cannot be proven',async()=>{
  for (const reason of ['other list','other type','other query','offset','no source','refresh','shuffle','repeat',
                        'current','same slot','wrong order','truncated','added','appended','region']) {
    const {kit,run,tracks}=lineup()
    const page=await run({kind:'songs',offset:0})
    const source={kind:'children',item:{id:'a',type:'playlists'},offset:page.more}
    if (reason==='other query') Object.assign(source,{kind:'find',item:undefined,term:'one'})
    const pick=tap(page,reason==='same slot'?8:9,structuredClone(source))
    await run(tap(page,8,source))
    await flush()
    const queue=kit.queue
    let changes=0
    kit.changeToMediaAtIndex=async()=>{changes++}
    if (reason==='other list') pick.source.item.id='b'
    if (reason==='other type') pick.source.item.type='albums'
    if (reason==='other query') pick.source.term='two'
    if (reason==='offset') pick.source.offset=13
    if (reason==='no source') delete pick.source
    if (reason==='refresh') await run({...source,offset:0,refresh:true})
    if (reason==='shuffle') kit.shuffleMode=1
    if (reason==='repeat') kit.repeatMode=2
    if (reason==='current') kit.nowPlayingItem=tracks[3]
    if (reason==='wrong order') pick.following.reverse()
    if (reason==='truncated') pick.following.pop()
    if (reason==='added') queue.items.push(tracks[1])
    if (reason==='appended') queue.items[6]={...queue.items[6],id:'wrong'}
    if (reason==='region') kit.storefrontId='cn'
    assert.equal((await run(pick)).code,'ok',reason)
    assert.equal(changes,0,reason)
    assert.notEqual(queue,kit.queue,reason)
    assert.equal(kit.nowPlayingItem.id,pick.item.id,reason)
  }
})
test('failed jumps or a different occurrence of the requested song cannot acknowledge a tap',async()=>{
  for (const fault of ['throw','wrong position','wrong song','lost tail']) {
    const {kit,run,tracks}=lineup()
    tracks[3]=tracks[5]
    const page=await run({kind:'songs',offset:0})
    await run(tap(page,1))
    const queue=kit.queue
    let calls=0
    kit.changeToMediaAtIndex=async slot=>{
      calls++
      if (fault==='throw') throw Error()
      queue.position=fault==='wrong position'?2:slot
      kit.nowPlayingItem=queue.items[fault==='wrong song'?1:slot]
      if (fault==='lost tail') queue.items.pop()
    }
    assert.equal((await run(tap(page,5))).code,'ok',fault)
    assert.equal(calls,1,fault)
    assert.notEqual(kit.queue,queue,fault)
    assert.equal(kit.queue.position,0)
    assert.deepEqual(Array.from(kit.queue.items,v=>v.id),tracks.slice(5,12).map(v=>v.id))
  }
})
test('an SDK that truncates local items still receives all following occurrences via playLater',async()=>{
  const {kit,run,tracks}=lineup()
  tracks[2]=tracks[1]
  const page=await run({kind:'songs',offset:0})
  const set=kit.setQueue.bind(kit)
  kit.setQueue=arg=>set(arg.items?{items:arg.items.slice(0,2)}:arg)
  assert.equal((await run(tap(page,0))).code,'ok')
  await flush()
  assert.deepEqual(Array.from(kit.queue.items,v=>v.id),tracks.slice(0,12).map(v=>v.id))
})
async function pendingPlay(route='play') {
  const audio={tagName:'AUDIO',paused:false,ended:false,currentTime:0}
  const active=[audio], listeners=new Map()
  const document={
    querySelectorAll:()=>active,
    addEventListener(type,fn,{signal}) {
      listeners.set(type,fn)
      signal.addEventListener('abort',()=>listeners.delete(type))
    },
  }
  const {kit,run,tracks,now,calls}=lineup({document})
  const page=await run({kind:'songs',offset:0})
  if (route!=='play') await run(tap(page,0))
  const original=kit.queue
  const sdk={}
  sdk.promise=new Promise((resolve,reject)=>{sdk.resolve=resolve;sdk.reject=reject})
  let result,starts=0
  function start() {
    starts++
    kit.isPlaying=true
    kit.currentPlaybackTime=0
    return sdk.promise
  }
  if (route==='play') kit.play=start
  else kit.changeToMediaAtIndex=slot=>{
    kit.queue.position=slot
    kit.nowPlayingItem=kit.queue.items[slot]
    return start()
  }
  const action=route==='jump' ? now({kind:'jump',slot:11,item:page.rows[11]}) : run(tap(page,route==='play'?0:11))
  const reply=action.then(r=>result=r)
  await flush()
  assert.equal(starts,1)
  function tick(type='timeupdate',target=audio,isTrusted=true) {
    target.currentTime+=.2
    kit.currentPlaybackTime+=.2
    listeners.get(type)?.({target,type,isTrusted})
  }
  return {kit,tracks,active,audio,sdk,listeners,tick,reply,result:()=>result,original,calls,run,now}
}
test('a stale clock or an interruption in the confirming tick cannot acknowledge playback',async()=>{
  for (const fault of ['old clock','wrong duration','waiting','pause','seeking','ended','emptied']) {
    const {kit,tick,result,sdk,reply}=await pendingPlay('jump')
    if (fault==='old clock') kit.currentPlaybackTime=56
    if (fault==='wrong duration') kit.currentPlaybackDuration=301
    tick('playing')
    tick()
    if (!fault.includes(' ')) tick(fault)
    await flush()
    assert.equal(result(),undefined,fault)
    sdk.reject(Error('not started'))
    assert.equal((await reply).code,'playback')
  }
})
test('an intervening hardware pause or skip wins against a pending play or jump',async()=>{
  for (const route of ['play','reuse','jump']) {
    for (const action of ['toggle','previous']) {
      const {kit,run,sdk,reply}=await pendingPlay(route)
      let pauses=0,restarts=0
      kit.pause=async()=>{pauses++;kit.isPlaying=false}
      kit.play=async()=>{restarts++;kit.isPlaying=true}
      kit.skipToPreviousItem=async()=>{
        kit.queue.position=route==='play'?1:10
        kit.nowPlayingItem=kit.queue.items[kit.queue.position]
      }
      const r=await run({kind:'transport',action,title:kit.nowPlayingItem.attributes.name,duration:130,playing:true})
      assert.equal(r.code,'ok')
      sdk.resolve()
      assert.equal((await reply).code,'missing',route+' '+action)
      assert.equal(pauses,action==='toggle'?1:0)
      assert.equal(restarts,0)
      assert.equal(kit.isPlaying,action!=='toggle')
      assert.equal(kit.queue.position,action==='toggle'?(route==='play'?0:11):(route==='play'?1:10))
    }
  }
})
test('rapid selections cannot leapfrog a detached append or an older setQueue',async()=>{
  for (const op of ['playLater','setQueue']) {
    const {run,kit}=lineup()
    const page=await run({kind:'songs',offset:0})
    const write=kit[op].bind(kit)
    let release
    kit[op]=arg=>new Promise(resolve=>{
      kit[op]=write
      release=()=>resolve(write(arg))
    })
    const first=run(tap(page,op==='playLater'?11:0))
    await flush()
    const second=run(tap(page,1))
    const third=run(tap(page,2))
    await flush()
    const before=kit.queue?.items[0]?.id
    release()
    const replies=await Promise.all([first,second,third])
    assert.equal(before,op==='playLater'?'12':undefined,op)
    assert.equal(replies[1].code,'missing')
    assert.equal(replies[2].code,'ok')
    assert.deepEqual(Array.from(kit.queue.items,t=>t.id),Array.from(page.rows.slice(2),t=>t.id))
  }
})
test('a Next tap at the page boundary waits for the pending append and skips only once',async()=>{
  const {run,kit,tracks}=lineup()
  const page=await run({kind:'songs',offset:0})
  let release,skips=0
  kit.api.music=()=>new Promise(resolve=>{release=()=>resolve({data:{data:tracks.slice(12)}})})
  kit.skipToNextItem=async()=>{
    skips++
    if (!kit.queue.items[1]) throw Error('empty tail')
    await kit.changeToMediaAtIndex(1)
  }
  await run(tap(page,11))
  const next=()=>run({kind:'transport',action:'next',title:kit.nowPlayingItem.attributes.name,duration:130,playing:true})
  const one=next(),two=next()
  await flush()
  release()
  const replies=await Promise.all([one,two])
  assert.deepEqual(replies.map(r=>r.code),['missing','ok'])
  assert.equal(skips,1)
  assert.equal(kit.nowPlayingItem.id,'13')
})
test('rapid transport retries share one origin until the playback position actually changes',async()=>{
  const {run,kit}=lineup()
  const page=await run({kind:'songs',offset:0})
  await run(tap(page,0))
  let release,skips=0
  kit.skipToNextItem=()=>{
    skips++
    return new Promise(resolve=>{release=()=>resolve(kit.changeToMediaAtIndex(kit.queue.position+1))})
  }
  const next=()=>run({kind:'transport',action:'next',title:kit.nowPlayingItem.attributes.name,duration:130,playing:true})
  const first=next()
  assert.equal((await next()).code,'missing')
  release()
  assert.equal((await first).code,'ok')
  assert.equal(skips,1)
  const second=next()
  release()
  assert.equal((await second).code,'ok')
  assert.equal(kit.queue.position,2)
})
test('a delayed hardware skip cannot land on a newer tap that replaces the queue',async()=>{
  const {run,kit}=lineup()
  const page=await run({kind:'songs',offset:0})
  await run(tap(page,4))
  let release
  kit.skipToNextItem=()=>new Promise(resolve=>{
    release=()=>resolve(kit.changeToMediaAtIndex(kit.queue.position+1))
  })
  const skip=run({kind:'transport',action:'next',title:kit.nowPlayingItem.attributes.name,duration:130,playing:true})
  const replacement=run(tap(page,0))
  await flush()
  release()
  await skip
  assert.equal((await replacement).code,'ok')
  assert.equal(kit.nowPlayingItem.id,'1')
  assert.equal(kit.queue.position,0)
})
test('same-queue taps and Up Next can finish on verified new audio and continue after a last-slot jump',async()=>{
  for (const route of ['reuse','jump']) {
    const {kit,calls,original,sdk,tick,result,listeners}=await pendingPlay(route)
    assert.equal(kit.queue,original)
    assert.deepEqual(calls.map(c=>c.offset),[0,12])
    assert.equal(kit.queue.items.length,12)
    kit.queue.position=10
    tick('playing')
    kit.queue.position=11
    tick()
    tick()
    await flush()
    assert.equal(result(),undefined)
    tick('playing')
    tick()
    await flush()
    assert.equal(result()?.code,'ok',route)
    assert.equal(listeners.size,0)
    assert.equal(kit.queue,original)
    assert.equal(kit.queue.position,11)
    assert.equal(kit.queue.items[12].id,'13')
    assert.equal(kit.queue.items.length,24)
    assert.deepEqual(calls.map(c=>c.offset),[0,12])
    sdk.reject(Error('late settlement'))
    await flush()
    assert.equal(kit.isPlaying,true)
  }
})
test('play starts before the metadata read and retapping reuses both the queue and pending read',async()=>{
  const {kit,run,tracks}=lineup()
  const first=await run({kind:'songs',offset:0})
  const events=[]
  let releasePage,releasePlay,reply
  kit.api.music=()=>{
    events.push('metadata')
    return new Promise(resolve=>{releasePage=()=>resolve({data:{data:tracks.slice(12,24)}})})
  }
  kit.play=()=>{
    events.push('play')
    return new Promise(resolve=>{releasePlay=()=>{kit.isPlaying=true;resolve()}})
  }
  const pending=run(tap(first,9)).then(r=>reply=r)
  await flush()
  assert.deepEqual(events,['play','metadata'])
  assert.equal(kit.queue.items.length,3)
  releasePlay()
  await flush()
  assert.equal(reply?.code,'ok')
  await pending
  const queue=kit.queue
  assert.equal((await run(tap(first,10))).code,'ok')
  assert.equal(kit.queue,queue)
  assert.equal(queue.position,1)
  assert.deepEqual(events,['play','metadata'])
  releasePage()
  await flush()
  assert.deepEqual(Array.from(queue.items,t=>t.id),tracks.slice(9,24).map(t=>t.id))
})
test('unusable later metadata does not force an ID lookup for the selected resource',async()=>{
  const {run,kit,setItem,tracks}=lineup()
  const first=await run({kind:'songs',offset:0})
  setItem(class MediaItem {
    constructor(raw) {
      if (raw.id==='8') throw Error('unusable later item')
      Object.assign(this,raw)
    }
  })
  const sets=[],appends=[]
  const set=kit.setQueue.bind(kit),later=kit.playLater.bind(kit)
  kit.setQueue=arg=>{sets.push(Array.from(arg.items,t=>t.id));return set(arg)}
  kit.playLater=arg=>{appends.push({playing:kit.isPlaying,ids:Array.from(arg.songs)});return later(arg)}
  assert.equal((await run(tap(first,1))).code,'ok')
  await flush()
  assert.equal(sets.length,1)
  assert.deepEqual(sets[0],['2'])
  assert.deepEqual(appends,[{playing:true,ids:tracks.slice(2,12).map(t=>t.id)}])
  assert.equal((await run(tap(first,5))).code,'ok')
  assert.equal(kit.queue.position,4)
  assert.equal(sets.length,1)
})
test('preparing a page never adds a subscription check or an append after a refusal',async()=>{
  const {run,kit}=lineup()
  const first=await run({kind:'songs',offset:0})
  const paths=[]
  kit.api.music=async path=>{paths.push(path);throw {errors:[{status:400,code:'40015'}]}}
  let writes=0
  kit.playLater=async()=>{writes++}
  assert.equal((await run(tap(first,11))).code,'ok')
  await flush()
  assert.deepEqual(paths,['/v1/me/library/songs'])
  assert.equal(writes,0)
})
test('a rejected old page evicts cached content without cancelling a newer verified selection',async()=>{
  const {run,kit}=lineup()
  const page=await run({kind:'songs',offset:0})
  let rejectPage,finish,late
  const read=kit.api.music
  kit.api.music=()=>new Promise((_,reject)=>{rejectPage=reject})
  await run(tap(page,11))
  kit.api.music=()=>new Promise(resolve=>{late=()=>resolve({data:{data:[lib]}})})
  const olderRead=run({kind:'history',offset:0})
  kit.play=()=>new Promise(resolve=>{finish=()=>{kit.isPlaying=true;resolve()}})
  const pending=run(tap(page,2))
  await flush()
  rejectPage({status:403})
  await flush()
  late()
  assert.equal((await olderRead).rows,undefined)
  finish()
  assert.equal((await pending).code,'ok')
  assert.equal(kit.nowPlayingItem.id,'3')
  let reads=0
  kit.api.music=(...args)=>{reads++;return read(...args)}
  await run({kind:'songs',offset:0})
  assert.equal(reads,1)
})
test('a slow page cannot append to an unrelated same-sized replacement queue',async()=>{
  const {run,kit,tracks}=lineup()
  const first=await run({kind:'songs',offset:0})
  let finish,writes=0
  kit.api.music=()=>new Promise(resolve=>{finish=()=>resolve({data:{data:tracks.slice(12,24)}})})
  kit.playLater=async()=>{writes++}
  await run(tap(first,10))
  kit.queue={position:0,items:tracks.slice(0,2)}
  kit.nowPlayingItem=kit.queue.items[0]
  finish()
  await flush()
  assert.equal(writes,0)
})
test('reading a future page cannot write anything if the requested playback never starts',async()=>{
  const {run,kit,calls}=lineup()
  const first=await run({kind:'songs',offset:0})
  kit.play=async()=>{throw {name:'NotAllowedError'}}
  let writes=0
  kit.playLater=async()=>{writes++}
  assert.equal((await run(tap(first,11))).code,'notAllowed')
  await flush()
  assert.equal(writes,0)
  assert.equal(kit.isPlaying,false)
  assert.deepEqual(calls.map(c=>c.offset),[0,12])
})
test('Next continues near the boundary even without a browser Media Session clock',async()=>{
  const {run,kit,calls}=lineup()
  const first=await run({kind:'songs',offset:0})
  await run(tap(first,7))
  assert.equal(kit.queue.items.length,5)
  let skips=0
  kit.skipToNextItem=async()=>{skips++;await kit.changeToMediaAtIndex(1)}
  const result=await run({kind:'transport',title:kit.nowPlayingItem.attributes.name,duration:130,
    playing:true,action:'next'})
  await flush()
  assert.equal(result.code,'ok')
  assert.equal(skips,1)
  assert.equal(kit.queue.position,1)
  assert.equal(kit.queue.items.length,17)
  assert.deepEqual(calls.map(c=>c.offset),[0,12])
})
test('fresh media and track progress can acknowledge a verified play before the SDK settles',async()=>{
  const {kit,sdk,tick,result,listeners}=await pendingPlay()
  kit.currentPlaybackDuration=30
  tick('playing')
  await flush()
  assert.equal(result(),undefined)
  tick()
  await flush()
  assert.equal(result()?.code,'ok')
  assert.equal(result()?.preview,true)
  assert.equal(listeners.size,0)
  sdk.reject(Error('late settlement'))
  await flush()
  assert.equal(kit.isPlaying,true)
})
test('a playing event cannot carry across a different song, interruption or seek',async()=>{
  for (const fault of ['old playing','position changed','paused','untrusted','pause','ended','emptied','seeking','waiting']) {
    const {kit,tracks,tick,result,listeners,audio}=await pendingPlay()
    if (fault==='old playing') kit.nowPlayingItem=tracks[1]
    tick('playing',audio,fault!=='untrusted')
    kit.nowPlayingItem=tracks[0]
    if (fault==='position changed') {
      kit.queue.position=1
      tick()
      kit.queue.position=0
    } else if (fault==='paused') {
      kit.isPlaying=false
      tick()
      kit.isPlaying=true
    } else if (listeners.has(fault)) tick(fault)
    tick()
    tick()
    await flush()
    assert.equal(result(),undefined,fault)
    tick('playing')
    tick()
    await flush()
    assert.equal(result()?.code,'ok',fault)
    assert.equal(listeners.size,0)
  }
})
test('old events, stale positions, ambiguous sources or stalled clocks never shorten play()',async()=>{
  for (const fault of ['no playing','old item','wrong position','wrong queue','paused','not playing',
                       'seeking','ended','other element','two sources','element clock','track clock','duration']) {
    const {kit,tracks,active,audio,sdk,tick,reply,result,listeners}=await pendingPlay()
    if (fault==='old item') kit.nowPlayingItem=tracks[1]
    if (fault==='wrong position') kit.queue.position=1
    if (fault==='wrong queue') kit.queue.items[0]=tracks[1]
    if (fault==='paused') audio.paused=true
    if (fault==='not playing') kit.isPlaying=false
    if (fault==='seeking') audio.seeking=true
    if (fault==='ended') audio.ended=true
    if (fault==='two sources') active.push({...audio})
    if (fault==='duration') kit.currentPlaybackDuration=Infinity
    if (fault!=='no playing') tick('playing')
    for (let i=0;i<2;i++) {
      if (fault==='element clock') audio.currentTime=0
      if (fault==='track clock') kit.currentPlaybackTime=0
      tick('timeupdate',fault==='other element'?{...audio}:audio)
    }
    await flush()
    assert.equal(result(),undefined,fault)
    sdk.reject({name:'NotAllowedError'})
    assert.equal((await reply).code,'notAllowed',fault)
    assert.equal(listeners.size,0)
  }
})
test('start from a tapped recording and append the next page without a second play call',async()=>{
  const {kit,run,calls,now}=lineup()
  let starts=0
  kit.play=async()=>{starts++;kit.isPlaying=true}
  const page=await run({kind:'songs',offset:0})
  const play=await run({kind:'play',item:page.rows[10],following:page.rows.slice(11),source:{kind:'songs',offset:page.more}})
  assert.equal(play.code,'ok')
  await new Promise(resolve=>setImmediate(resolve))
  const q=await now()
  assert.deepEqual([q.total,q.position,q.more,q.rows.length,starts],[14,0,12,12,1])
  assert.equal(q.rows[0].title,'Song 10')
  assert.equal(q.rows[2].slot,2)
  assert.equal(q.rows[2].title,'Song 12')
  assert.equal(calls.length,2)
  assert.equal((await now({offset:12})).rows.length,2)
  assert.equal((await now({kind:'jump',slot:2,item:q.rows[0]})).code,'missing')
  assert.equal((await now({kind:'jump',slot:2,item:q.rows[2]})).code,'ok')
  assert.equal((await now()).position,2)
  assert.equal((await now({kind:'mode',key:'shuffle',value:1})).shuffle,1)
  assert.equal((await now({kind:'mode',key:'repeat',value:2})).repeat,2)
  assert.equal((await now({kind:'mode',key:'repeat',value:1,title:'old'})).code,'missing')
  assert.equal(kit.repeatMode,2)
  assert.equal(starts,1)
})
test('delayed continuation cannot attach itself to a newer user selection',async()=>{
  const {run,kit}=lineup()
  const a=await run({kind:'songs',offset:0})
  let resolve
  kit.api.music=()=>new Promise(r=>{resolve=r})
  await run({kind:'play',item:a.rows[11],source:{kind:'songs',offset:12}})
  await run({kind:'play',item:a.rows[2],following:a.rows.slice(3,5)})
  resolve({data:{data:[song]}})
  await new Promise(r=>setImmediate(r))
  assert.equal(kit.queue.items.length,3)
  assert.equal(kit.queue.items[0].id,'3')
})
test('a failed lookahead never takes down the first track or loops endlessly',async()=>{
  const {run,kit,now}=lineup()
  const a=await run({kind:'songs',offset:0})
  kit.playLater=async()=>{throw Error()}
  const played=await run({kind:'play',item:a.rows[11],source:{kind:'songs',offset:12}})
  assert.equal(played.code,'ok')
  await new Promise(r=>setImmediate(r))
  const result=await now()
  assert.equal(result.stalled,true)
  assert.equal(result.total,1)
  assert.equal(kit.isPlaying,true)
})

test('preserve MusicKit content filtering across later batches and repeated taps',async()=>{
  for (const accepts of [true,false]) {
    const {kit,run,tracks}=lineup()
    for (const i of [11,12,15]) tracks[i].attributes.contentRating='explicit'
    const set=kit.setQueue.bind(kit)
    const eligible=track=>accepts || track.attributes.contentRating!=='explicit'
    kit.setQueue=arg=>set(arg.items?{items:arg.items.filter(eligible)}:arg)
    const page=await run({kind:'songs',offset:0})
    assert.equal((await run(tap(page,9))).code,'ok')
    await flush()
    const expected=tracks.slice(9,24).filter(eligible).map(t=>t.id)
    const ids=()=>Array.from(kit.queue.items,x=>x.id)
    assert.deepEqual(ids(),expected)
    assert.equal((await run(tap(page,10))).code,'ok')
    assert.deepEqual(ids(),expected)
    assert.equal(kit.queue.position,1)
    const result=await run(tap(page,11))
    assert.equal(result.code,accepts?'ok':'unavailable')
  }
})
test('a filtered direct request must not start the next title',async()=>{
  const {kit,run,tracks}=lineup()
  tracks[0].attributes.contentRating='explicit'
  const page=await run({kind:'songs',offset:0})
  const set=kit.setQueue.bind(kit)
  kit.setQueue=arg=>set({items:arg.items.slice(1)})
  assert.equal((await run(tap(page,0))).code,'unavailable')
  assert.equal(kit.isPlaying,false)
})
test('known content refusal preserves playback and the live continuation across filtered pages',async()=>{
  for (const empty of [3,5]) {
    let time=0,sets=0
    const listeners=new Map()
    const audio={tagName:'AUDIO',paused:false,ended:false,duration:130,currentTime:1,playbackRate:1}
    const document={querySelectorAll:()=>[audio],addEventListener(type,fn,{signal}){
      listeners.set(type,fn)
      signal.addEventListener('abort',()=>listeners.delete(type))
    }}
    const end=12*(empty+1)
    const {run,kit,tracks,now,calls}=lineup({document,performance:{now:()=>time},
      navigator:{mediaSession:{setPositionState(){}}},addEventListener(){}},end+2)
    for (const track of tracks.slice(11,end)) track.attributes.contentRating='explicit'
    const set=kit.setQueue.bind(kit)
    kit.setQueue=arg=>{
      sets++
      return set({items:arg.items.filter(t=>t.attributes.contentRating!=='explicit')})
    }
    const page=await run({kind:'songs',offset:0})
    await run(tap(page,0))
    const queue=kit.queue
    assert.equal((await run(tap(page,11))).code,'unavailable')
    assert.equal(kit.queue,queue)
    assert.equal(sets,1)
    assert.equal(kit.isPlaying,true)
    await kit.changeToMediaAtIndex(10)
    const tick=async()=>{listeners.get('timeupdate')({type:'timeupdate',target:audio});await flush()}
    await tick()
    if (empty===5) {
      await tick()
      assert.deepEqual(calls.map(c=>c.offset),[0,12,24,36,48])
      assert.equal((await now()).stalled,false)
      time+=1600
      await tick()
    }
    assert.deepEqual(calls.map(c=>c.offset),Array.from({length:empty+2},(_,i)=>i*12))
    assert.deepEqual(Array.from(queue.items.slice(11),v=>v.id),tracks.slice(end).map(v=>v.id))
    assert.equal((await now()).stalled,false)
  }
})
test('unknown permissions never probe with extra writes or playLater, normal user selection proves acceptance',async()=>{
  for (const local of [true,false]) {
    const {run,kit,tracks,setItem}=lineup()
    if (!local) setItem(undefined)
    for (const i of [12,24]) tracks[i].attributes.contentRating='explicit'
    const writes=[]
    const set=kit.setQueue.bind(kit),later=kit.playLater.bind(kit)
    kit.setQueue=arg=>{writes.push('set');return set(arg)}
    kit.playLater=arg=>{writes.push('append');return later(arg)}
    const first=await run({kind:'songs',offset:0})
    await run(tap(first,11))
    await flush()
    assert.deepEqual(writes,['set','append'])
    assert.deepEqual(Array.from(kit.queue.items,t=>t.id),['12',...tracks.slice(13,24).map(t=>t.id)])
    const second=await run({kind:'songs',offset:12})
    assert.equal((await run(tap(second,0))).code,'ok')
    await flush()
    assert.equal(kit.nowPlayingItem.id,'13')
    assert.equal((await run(tap(second,11))).code,'ok')
    await flush()
    assert.deepEqual(Array.from(kit.queue.items.slice(-2),t=>t.id),['25','26'])
    assert.equal(writes.filter(w=>w==='set').length,2)
  }
})
test('a partial append retries only the missing suffix and keeps the next cursor and duplicate slots',async()=>{
  const {run,kit,tracks,calls}=lineup()
  tracks[13]=tracks[14]=tracks[12]
  const starts=[]
  kit.playLater=async({items})=>{
    starts.push(items.length)
    kit.queue.items.push(...items.slice(0,2))
  }
  const first=await run({kind:'songs',offset:0})
  await run(tap(first,11))
  await flush()
  const queue=kit.queue
  assert.deepEqual(starts,[12,10,8,6,4,2])
  assert.deepEqual(Array.from(queue.items,t=>t.id),tracks.slice(11,24).map(t=>t.id))
  const second=await run({kind:'songs',offset:12})
  await run(tap(second,11))
  await flush()
  assert.equal(kit.queue,queue)
  assert.equal(queue.position,12)
  assert.deepEqual(Array.from(queue.items,t=>t.id),tracks.slice(11).map(t=>t.id))
  assert.deepEqual(calls.map(c=>c.offset),[0,12,24])
})
test('a replacement waits for a partial write and never receives its unfinished suffix',async()=>{
  const {run,kit}=lineup()
  const page=await run({kind:'songs',offset:0})
  let complete,writes=0
  kit.playLater=({items})=>new Promise(resolve=>{
    writes++
    complete=()=>{kit.queue.items.push(items[0]);resolve()}
  })
  await run(tap(page,11))
  await flush()
  const original=kit.queue
  const replacement=run(tap(page,2))
  await flush()
  assert.equal(kit.queue,original)
  complete()
  assert.equal((await replacement).code,'ok')
  await flush()
  assert.equal(writes,1)
  assert.deepEqual(Array.from(original.items,t=>t.id),['12','13'])
  assert.deepEqual(Array.from(kit.queue.items,t=>t.id),Array.from(page.rows.slice(2),t=>t.id))
})
test('a filtered selection invalidates an earlier allowance before the next continuation',async()=>{
  const {run,kit,tracks}=lineup()
  tracks[0].attributes.contentRating=tracks[12].attributes.contentRating='explicit'
  const first=await run({kind:'songs',offset:0})
  assert.equal((await run(tap(first,0))).code,'ok')
  const set=kit.setQueue.bind(kit)
  kit.setQueue=arg=>set({items:arg.items.filter(t=>t.attributes.contentRating!=='explicit')})
  assert.equal((await run(tap(first,0))).code,'unavailable')
  assert.equal((await run(tap(first,11))).code,'ok')
  await flush()
  assert.deepEqual(Array.from(kit.queue.items,t=>t.id),['12',...tracks.slice(13,24).map(t=>t.id)])
})
test('do not retry a zero, reordered, oversized or rejected append, even when it wrote something',async()=>{
  for (const fault of ['zero','reordered','extra','rejected']) {
    const {run,kit,now}=lineup()
    let writes=0
    kit.playLater=async({items})=>{
      writes++
      if (fault==='reordered') kit.queue.items.push(items[1])
      if (fault==='extra') kit.queue.items.push(...items,items[0])
      if (fault==='rejected') {kit.queue.items.push(items[0]);throw Error()}
    }
    const first=await run({kind:'songs',offset:0})
    await run(tap(first,11))
    await flush()
    assert.equal(writes,1,fault)
    assert.equal((await now()).stalled,true,fault)
    assert.equal(kit.isPlaying,true,fault)
  }
})
