import {mount} from '../web/music/index.js'
import {recallLibrary} from '../web/music/library-cache.js'
function check(value, message) { if (!value) throw new Error(message) }
const settle = async () => {for(let i=0;i<20;i++) await Promise.resolve()}

export async function musicCases(root, inspect=()=>{}) {
  const requests=[], routes=[], errors=[]
  const state={available:true,active:false,status:'Stopped'}
  const veryLong='第一乐章「钢琴组曲」 · 变奏曲 Sonate pour piano et violon '.repeat(2)
  const song={type:'songs',title:veryLong,subtitle:'甲与乙',duration:122,available:true}
  const rows=Array.from({length:12},(_,n)=>({...song,title:n?'钢琴组曲 '+n:song.title,ref:String(n+1).padStart(24,'1')}))
  const list={...song,type:'playlists',title:'<img onerror=private()>'.repeat(4),duration:0,ref:'c'.repeat(24)}
  let next, finish, authorized=true, granted=false, subscriptionActive=false
  const dispose=mount(root,{
    on(key,fn){next=fn;return ()=>{next=null}},
    async call(op,args){
      requests.push([op,args])
      if(op==='music.browse') await new Promise(resolve=>{finish=resolve})
      if(op==='music.collection'){
        const base={code:'ok',signed:authorized,region:'us'}
        if(!authorized && args.kind==='songs')return {...base,code:'login'}
        if(!granted && ['songs','history','albums','playlists'].includes(args.kind))return {...base,code:'subscription',subscriptionActive}
        if(args.kind==='playlists')return {...base,rows:[list],more:0}
        if(args.kind==='play'||args.kind==='all')return {...base,preview:true}
        return {...base,rows,more:args.offset===0?12:0}
      }
      return {...state}
    },
    async edit(opts){check(opts.mode==='music'&&(opts.maxLength??Infinity)>96,'local IME');return '钢琴 / Piano'},
    toast(t){errors.push(t)},go(dest){routes.push(dest)}
  })
  const q=id=>root.querySelector('[data-id="'+id+'"]')
  const by=(key,value)=>root.querySelector('[data-'+key+'="'+value+'"]')
  const tap=async el=>{check(el&&!el.disabled&&!el.closest('[hidden]'),'action visible');el.click();await settle()}
  const web=()=>requests.filter(([op])=>op==='music.browse')
  const media=()=>requests.filter(([op])=>op==='music.collection').map(([,v])=>v)
  const fits=el=>{const b=el.getBoundingClientRect();return b.width>=63&&b.height>=63&&b.bottom<=800&&b.left>=0&&b.right<=1280}
  try {
    await settle()
    check(media().map(v=>v.kind).join(',')==='songs,charts'&&!web().length,'no autoplay or login on entry')
    check(!q('notice').hidden && !q('rows').hidden && q('reason').textContent.includes('试听'),'clearly separate charts')
    for (const id of ['search','back','account','verify','refresh']) check(fits(q(id)),id+' target')
    await inspect('charts')
    await tap(by('tab','library'))
    check(!q('retry').hidden&&q('login').hidden&&q('rows').childElementCount===0,'entitlement is not empty library or login')
    check(fits(q('retry'))&&q('footer').scrollHeight<=q('list').clientHeight+1,'error actions fit')
    check(q('summary').textContent.includes('未识别')&&q('hint').textContent.includes('自动重试'),'inactive account')
    await inspect('subscription')
    await tap(q('account'))
    check(q('accountTitle').textContent.includes('已登录')&&fits(q('authorize')),'account stays local')
    check(fits(q('exit')) && q('exit').closest('[data-id=overlay]'),'stop deliberately lives in account')
    check(q('accountInfo').textContent.includes('家人共享')&&fits(q('check')),'family guidance')
    await inspect('account')
    subscriptionActive=true
    await tap(q('check'))
    check(q('summary').textContent.includes('已订阅')&&q('hint').textContent.includes('同步资料库'),'library permission only')
    check(fits(q('retry'))&&!web().length,'no website required')
    await inspect('sync')
    subscriptionActive=undefined
    await tap(q('retry'))
    check(!q('summary').textContent.includes('已订阅')&&!q('summary').textContent.includes('未识别'),'unknown status')
    await inspect('unknown')
    await tap(q('search'))
    check(q('term').textContent==='钢琴 / Piano'&&media().at(-1).kind==='find','local search')
    check(q('list').scrollHeight>q('list').clientHeight&&q('rows').children.length===12,'continuous scrolling')
    for(const key of ['library','search','history','charts'])check(fits(by('tab',key)),'tabs fit')
    await inspect('search')
    await tap(q('more'))
    check(media().at(-1).offset===12&&q('rows').children.length<=19,'paging and bounded rows')
    await tap(by('position','0'))
    check(media().at(-1).kind==='play'&&media().at(-1).ref===rows[0].ref,'play uses local reference')
    next({...state,active:true,status:'Playing',title:song.title,artist:song.subtitle,length:29,
          position:8,canPause:true,canNext:true,canSeek:true,volume:28})
    check(!q('preview').hidden && q('duration').textContent==='0:29'&&q('toggle').ariaLabel==='暂停','preview and live controls')
    check(q('artist').getBoundingClientRect().bottom<=q('info').getBoundingClientRect().bottom+1,'artist fits in dock')
    check(fits(q('toggle'))&&fits(q('levelToggle'))&&fits(q('info')),'dock targets')
    const clock=root.querySelector('.mu-clock').getBoundingClientRect()
    const dock=root.querySelector('.mu-player').getBoundingClientRect()
    check(clock.top>=dock.top && clock.bottom<=dock.bottom+1,'progress inside player')
    const clipBox=q('preview').getBoundingClientRect(), jacketBox=q('deck').getBoundingClientRect()
    check(clipBox.left>=jacketBox.left && clipBox.right<=jacketBox.right && clipBox.bottom<=jacketBox.bottom,
      'preview badge stays inside the jacket')
    await inspect('playing')
    Object.assign(state,{active:true,status:'Paused',title:song.title,artist:song.subtitle,length:122,position:10,
      canPlay:true,canPrevious:true,canSeek:true,volume:28})
    next(state)
    check(q('preview').hidden&&!q('toggle').disabled&&q('toggle').ariaLabel==='播放','full playback labels')
    await inspect('paused')
    granted=true
    await tap(by('tab','library'))
    await tap(by('scope','playlists'))
    check(!q('rows').querySelector('img')&&q('rows').textContent.includes('<img'),'no server markup')
    await tap(by('position','0'))
    check(media().at(-1).kind==='children'&&q('heading').textContent===list.title&&fits(q('all')),'playlist drilldown')
    await inspect('playlist')
    await tap(q('all'))
    check(media().at(-1).kind==='all'&&media().at(-1).ref===list.ref,'album/playlist playback')
    await tap(q('parent'))
    check(q('rows').childElementCount===1,'returns to playlist list')
    check(web().length===0,'all ordinary operations stay native')
    await tap(q('account'))
    await tap(q('authorize'))
    check(web().length===1&&web()[0][1].page==='home'&&fits(q('cancel')),'only explicit login opens browser')
    await inspect('login')
    await tap(q('cancel'))
    check(q('cancel').disabled&&requests.at(-1)[0]==='music.cancel','cancel login safely')
    authorized=false
    finish()
    await settle()
    check(q('overlay').hidden&&q('region').textContent==='登录'&&!q('notice').hidden,'account change refreshes library')
    await tap(by('tab','library'))
    check(!q('login').hidden&&!web().slice(1).length,'signed out does not auto-launch a page')
    await inspect('signed-out')
    await tap(q('back'))
    check(routes[0]==='home'&&errors.length===0,'return home')
  } finally {dispose()}
  check(next===null,'release music event')
  await listeningCases(root,inspect)
  await returnFromClock(root)
  await coldStart(root,inspect)
  await queueHandoff(root)
  await alternateVersions(root,inspect)
  await skipFeedback(root)
}

// Synthetic layout fixtures stay under tests/ and out of the Tauri bundle.
function jacket(index,side,name) {
  const c=document.createElement('canvas')
  c.width=c.height=side
  const g=c.getContext('2d')
  g.scale(side/640,side/640)
  const palette=[['#143c4b','#67a6ad','#ffb086','#142a3d'],['#401a45','#ce5449','#eeb987','#411734'],
    ['#40285a','#a994cc','#fbb5b5','#292953'],['#c15230','#e59a2d','#f9e98e','#332a2a'],
    ['#085350','#659982','#d7c192','#172e40']][index%5]
  const sky=g.createLinearGradient(0,0,0,430)
  sky.addColorStop(0,palette[0]);sky.addColorStop(.53,palette[1]);sky.addColorStop(1,palette[2])
  g.fillStyle=sky;g.fillRect(0,0,640,640)
  g.fillStyle='#ffe0ae';g.beginPath();g.arc(362,330-index*22,98,0,Math.PI*2);g.fill()
  for(let n=0;n<19;n++){
    const y=366+n*16
    g.fillStyle=n>9?palette[3]:palette[0]
    g.globalAlpha=.28+n*.027
    g.beginPath();g.moveTo(0,640)
    for(let x=0;x<=640;x+=2)g.lineTo(x,y+Math.sin(x/79+n)*7+Math.cos(x/160+n*1.5)*n*2)
    g.lineTo(640,640);g.fill()
    g.fillStyle=palette[2];g.globalAlpha=.42
    for(let a=0;a<8;a++)g.fillRect(346+Math.sin(a*123+n)*(36+n*3),y+12+a*2,7+(a*17)%31,2)
  }
  g.globalAlpha=1;g.fillStyle=palette[3]
  g.beginPath();g.moveTo(0,210);g.lineTo(60,253);g.lineTo(100,324);g.lineTo(153,354)
  g.lineTo(172,405);g.lineTo(262,427);g.lineTo(0,478);g.fill()
  g.fillStyle='#ffefdb';g.font='bold 54px sans-serif';g.fillText(name || '潮 声 入 夜',47,95)
  g.font='20px sans-serif';if(!name)g.fillText('L I N   Y U      /      N I G H T   T I D E',49,133)
  if(side===208) {
    for(const quality of [.78,.64,.52]) {
      const data=c.toDataURL('image/jpeg',quality)
      if(data.length<14980)return data
    }
    return jacket(index,144,name)
  }
  return c.toDataURL('image/jpeg',.83)
}

async function listeningCases(root,inspect) {
  const art=jacket(0,640)
  const covers=Array.from({length:5},(_,i)=>jacket(i,96))
  const names=['海风寄来的信','棕榈与月光','等下一班车','静止的橘子','雾中花园']
  const rows=Array.from({length:12},(_,i)=>({type:'songs',title:names[i%5],subtitle:['林屿','夏遥','北岸乐团','岛上电台','方梨'][i%5],
    duration:216+i*9,ref:String(i+1).padStart(24,'0'),available:true,cover:covers[i%5]}))
  const groups=['潮声入夜','夏日飞行','星光漫游','在路上','薄雾之间','海岸线','沿着光的方向']
  const sleeve=Array.from({length:6},(_,i)=>jacket(i,208,groups[i]))
  const albums=Array.from({length:19},(_,i)=>({...rows[i%5],duration:0,type:'albums',
    title:groups[i%7],ref:String(i+100).padStart(24,'0'),cover:sleeve[i%6]}))
  const lines=['木窗开了一半','青苔藏在石阶下','我在傍晚出发','小路绕过灯塔','海风把信吹进了晚霞',
    '落在你停过船的地方','沿岸的灯一盏盏亮了','你听见了吗','我们走过的那片沙','还留着浅浅的脚印']
    .map((s,i)=>[i*8200+24000,s])
  const state={available:true,active:true,native:true,status:'Playing',generation:8,length:216,position:58,
    positionMs:58123,canSeek:true,canPause:true,canNext:true,canPrevious:true,volume:34,
    ref:rows[0].ref,title:rows[0].title,artist:rows[0].subtitle,cover:rows[0].cover}
  const offsets=[], notices=[]
  let notify,late,artAttempts=0,shuffle=0,repeat=0
  const calls=[]
  const dispose=mount(root,{
    on(k,fn){notify=fn;return ()=>{notify=null}},
    async call(op,args){
      if(op==='music.status')return {...state}
      calls.push([op,args])
      if(op==='music.control')return {...state}
      check(op==='music.collection','no website')
      if(args.kind==='songs' || args.kind==='children')return {code:'ok',signed:true,region:'us',rows,more:0}
      if(args.kind==='albums')return {code:'ok',signed:true,region:'us',rows:albums,more:0}
      if(args.kind==='artists')return {code:'ok',signed:true,region:'us',more:0,
        rows:albums.slice(0,6).map(r=>({...r,title:r.subtitle,subtitle:'',type:'artists'}))}
      check(args.generation===state.generation,'matching generation')
      if(args.kind==='queue' || args.kind==='mode') {
        if(args.key==='shuffle')shuffle=args.value
        if(args.key==='repeat')repeat=args.value
        return {code:'ok',position:0,total:rows.length,rows:rows.map((s,slot)=>({...s,slot})),shuffle,repeat}
      }
      if(args.kind==='jump')return {code:'ok'}
      if(args.kind==='artwork') {
        if(args.generation===9 || (args.generation===13 && ++artAttempts===1))
          return {code:'ok',album:'潮声入夜',retryJacket:true}
        return {code:'ok',album:'潮声入夜',tones:['245c68','c07957','346a72'],jacket:art}
      }
      if(args.generation===9)return new Promise(resolve=>{late=resolve})
      if(args.generation===10)return {code:'ok',lines:lines.map(([,s])=>[-1,s])}
      if(args.generation===11)return {code:'unavailable'}
      if(args.generation===14) {
        const start=args.offset||0
        offsets.push(start)
        if (offsets.length===2) return {code:'network'}
        return {code:'ok',lines:Array.from({length:180},(_,i)=>[(start+i)*100,String(start+i)]),
          more:start<720?start+180:0}
      }
      return {code:'ok',lines}
    },
    toast(message){
      if (state.generation!==14) throw Error('unexpected message')
      notices.push(message)
    },go(){throw Error('unexpected route')}
  })
  const q=id=>root.querySelector('[data-id="'+id+'"]')
  async function completeFlight() {
    // Drive the animation clock explicitly in offscreen WebKit.
    for (const el of [q('deck'),q('deck').parentElement])
      for (const a of el.getAnimations()) if (a.playState!=='finished') a.finish()
    await settle()
  }
  const tap=async node=>{node.click();await settle();await completeFlight()}
  const current=()=>q('lines').querySelector('[aria-current=true]')
  const count=k=>calls.filter(([,a])=>a.kind===k).length
  const song=async gen=>{state.generation=gen;notify({...state});await settle()}
  try {
    await settle()
    await q('jacket').decode()
    check(q('jacket').naturalWidth===640 && !q('lyrics').hidden,'large cover')
    check(count('artwork')===1 && count('lyrics')===0,'lyrics on demand')
    const rect=node=>node.getBoundingClientRect()
    const at=id=>rect(q(id))
    const main=at('deck'), list=at('list')
    check(at('navigation').right<=list.left && main.top>=list.bottom,'sidebar and mini player clear content')
    check(main.width>=60 && Math.abs(main.width-main.height)<1,'square mini jacket')
    check(at('toggle').right<main.left && at('info').left>=main.right && at('info').right<=at('levelToggle').left,
      'transport, cover, track and utilities occupy distinct dock positions')
    check([...q('rows').children].slice(0,7).every(b=>rect(b).bottom<=list.bottom),'seven complete library rows')
    check(q('rows').firstElementChild.ariaCurrent==='true' && q('duration').textContent==='-2:38','current song and time remaining')
    for (const id of ['lyrics','showQueue','shuffle','repeat','levelToggle','toggle','refresh','account']) {
      const box=at(id)
      check(!q(id).disabled && box.width>=63 && box.height>=63 && box.bottom<=800,id+' library target')
    }
    await tap(q('levelToggle'))
    check(at('volume').width>200 && at('volume').bottom<=main.top && q('level').textContent==='34%','master popover')
    notify({...state,volume:29,volumeAt:2})
    check(q('volume').getAttribute('aria-valuenow')==='29' && q('level').textContent==='29%','live hardware level')
    await tap(q('levelToggle'))
    check(at('volume').width===0,'volume closes')
    notify({...state,volume:24,volumeAt:3})
    check(at('levelFlash').width>0 && q('levelFlash').textContent==='24%' && at('volume').width===0,
      'closed dock reflects master key without covering the list')
    notify({...state,volume:34,volumeAt:1})
    check(q('levelFlash').textContent==='24%','stale level cannot roll back dock')
    await tap(q('levelToggle'))
    check(q('levelFlash').hidden && q('level').textContent==='24%','speaker switches to the same value')
    notify({...state,volume:29,volumeAt:4})
    await tap(q('levelToggle'))
    check(count('queue')===1 && q('queueStrip').childElementCount===0,'playback modes without mounting a second list')
    await inspect('library-live')
    // A panel allocation failure belongs to the native driver. All music
    // routes must also render in smaller web containers without that driver.
    const original = root.getAttribute('style')
    const geometryChecks = async (w,h,capture=false) => {
      root.style.width=w+'px'
      root.style.height=h+'px'
      window.dispatchEvent(new Event('resize'))
      await settle()
      const flush=()=>{
        root.getBoundingClientRect()
        for (const a of root.getAnimations({subtree:true}))
          if (Number.isFinite(a.effect.getTiming().iterations)) a.finish()
      }
      flush()
      const info=at('info'), contents=at('list')
      const name=w+'x'+h+' '
      check(info.width>=90 && info.right<=w && info.bottom<=h && at('toggle').right<=at('deck').left,
        name+'mini player controls fit')
      check(at('deck').top>=contents.bottom && contents.width>=w*.55 && at('refresh').right<=w,name+'list fits')
      check(at('menu').width ? contents.left<w*.1 : at('navigation').right<=contents.left,name+'navigation fits')
      if (at('menu').width) {
        await tap(q('menu'))
        flush()
        check(at('navigation').left>=0 && !q('shade').hidden,name+'drawer opens')
        await tap(q('shade'))
        flush()
      }
      const separated=(mode,keys)=>{
        // Check actual hit areas. The queue heading shares space with the
        // transparent edge of the drag handle, but contains no actions there.
        const targets=keys.map(key=>[key,at(key)]).filter(([,r])=>r.width && r.height)
        for (const [i,[key,r]] of targets.entries()) {
          check(r.left>=-1 && r.top>=-1 && r.right<=w+1 && r.bottom<=h+1,
            name+mode+' '+key+' inside player')
          for (const [other,s] of targets.slice(i+1)) {
            const width=Math.min(r.right,s.right)-Math.max(r.left,s.left)
            const height=Math.min(r.bottom,s.bottom)-Math.max(r.top,s.top)
            check(width<=1 || height<=1,name+mode+' '+key+' overlaps '+other)
          }
        }
      }
      const shared=['deck','info','shuffle','previous','toggle','next','repeat']
      const audio=['volume','softer','louder','level']
      const full=[...shared,...audio,'stopPlayer','closeLyrics','verseToggle','queueToggle','seek']
      const progress=root.querySelector('.mu-clock').getBoundingClientRect()
      const player=root.querySelector('.mu-player').getBoundingClientRect()
      check(progress.top>=player.top && progress.bottom<=player.bottom+4,name+' progress in player')
      separated('mini',[...shared,'levelToggle','lyrics','showQueue','list'])
      await tap(q('levelToggle'))
      flush()
      separated('gain',[...shared,...audio,'levelToggle'])
      await tap(q('levelToggle'))
      flush()
      if (capture) await inspect('dock-'+w)
      await tap(q('info'))
      flush()
      check(Math.abs(at('deck').left+at('deck').width/2-w/2)<1.5 && at('volume').bottom<=h &&
        at('queueToggle').right<=w && at('louder').right<=at('verseToggle').left+1,name+'center player fits')
      separated('center',full)
      const center=getComputedStyle(q('volume'),'::before')
      check(Math.abs(parseFloat(center.top)+parseFloat(center.height)/2-at('volume').height/2)<1,
        name+'volume track centered between hardware controls')
      await tap(q('queueToggle'))
      flush()
      check(at('deck').right<at('queuePanel').left && at('queueBox').width>280 && at('queueBox').bottom<=h,
        name+'split player fits')
      separated('queue',[...full,'queueCount','queueBox'])
      if (capture) await inspect('split-'+w)
      await tap(q('closeLyrics'))
      flush()
    }
    try {
      // Exercise both sides of the compact drawer/transport breakpoints,
      // the accidental 1091px allocation and landscape tablet sizes. Only
      // the four existing reference layouts need image captures.
      const sizes=[
        [620,480],[621,480],[640,480],[720,480],[768,600],[800,480],[812,560,true],
        [854,480],[884,600],[885,600],[886,600],[900,600],[960,640],[980,720],
        [1024,600,true],[1024,760],[1024,761],[1024,768],[1090,799],[1091,800,true],
        [1100,800],[1101,800],[1152,864],[1194,834],[1200,900],[1280,800],[1280,1024],
        [1366,1024],[1440,900,true],[1920,1080],[2560,1600],
      ]
      for (const size of sizes) await geometryChecks(...size)
    } finally {
      if (original===null) root.removeAttribute('style')
      else root.setAttribute('style',original)
      window.dispatchEvent(new Event('resize'))
    }
    const scope=key=>q('scopes').querySelector('[data-scope="'+key+'"]')
    const entry=i=>q('rows').querySelector('[data-position="'+i+'"]')
    await tap(scope('albums'))
    check(q('rows').children.length<=20 && at('rows').height===rect(entry(0)).height*5,'bounded gallery with a partial last row')
    check(rect(entry(0)).right<=rect(entry(1)).left+.1 && rect(entry(3)).top===rect(entry(0)).top &&
      rect(entry(7)).bottom<=list.bottom+1 && rect(entry(4)).top>=rect(entry(0)).bottom-.1,'eight visible album tiles')
    const image=entry(0).querySelector('img')
    check(image,'album artwork attached '+sleeve[0].length)
    await image.decode()
    check(image.naturalWidth===208 && rect(image).width>=200 && rect(image).height===rect(image).width,'large tile art '+image.naturalWidth)
    await inspect('gallery')
    q('list').dispatchEvent(new WheelEvent('wheel',{deltaY:1900,cancelable:true}))
    await new Promise(r=>requestAnimationFrame(r))
    check(rect(entry(18)).bottom<=list.bottom && Math.abs(rect(entry(18)).left-list.left-list.width/2)<1,'partial row reachable')
    const end=q('strip').style.transform
    await tap(entry(18))
    check(q('heading').textContent===albums[18].title && rect(entry(0)).width===list.width,'album opens tracks')
    await tap(q('parent'))
    check(q('strip').style.transform===end && Math.abs(rect(entry(18)).left-list.left-list.width/2)<1,'gallery restores its offset')
    await tap(scope('artists'))
    check(getComputedStyle(entry(0).firstElementChild).borderRadius==='50%','artist portraits')
    await inspect('artist')
    await tap(scope('songs'))
    check(q('strip').style.transform.includes('0px') && rect(entry(0)).width===list.width,'library returns to list')
    q('list').dispatchEvent(new WheelEvent('wheel',{deltaY:328,cancelable:true}))
    await new Promise(r=>requestAnimationFrame(r))
    const saved=q('strip').style.transform
    check(saved.includes('-328'),'scrolled before entering player')
    const deck=()=>q('deck').getBoundingClientRect()
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
      q('deck').click()
      const moving=q('deck').getAnimations()[0]
      check(moving && !q('browser').inert && q('closeLyrics').hidden,
        'keep the list visible until the artwork lands')
      let size=main.width
      for (const ms of [45,98,159,245]) {
        moving.pause()
        moving.currentTime=ms
        check(deck().width>size && +getComputedStyle(q('browser')).opacity===1,'artwork moves over the visible library at '+ms+'ms')
        for (const key of ['title','toggle','previous','levelToggle']) {
          const style=getComputedStyle(q(key))
          check(at(key).width>0 && +style.opacity>0 && style.visibility==='visible','visible '+key+' at '+ms)
        }
        check(!root.querySelector('.mu-curtain'),'no fullscreen foreground mask')
        if (ms===98) await inspect('opening')
        size=deck().width
      }
      q('deck').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,cancelable:true,isPrimary:true}))
      q('deck').dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,detail:1}))
      await completeFlight()
      check(!q('browser').inert && Math.abs(main.width-deck().width)<1 &&
        q('strip').style.transform===saved,'reverse mid-flight without leaking a tap')
    }
    await tap(q('deck'))
    const finish=async()=>{
      // Off-screen WebKit test views have no compositor clock. Seek to the
      // layout endpoint explicitly instead of asserting a timing accident.
      const player=q('deck').parentElement
      player.getBoundingClientRect()
      for (const a of root.getAnimations({subtree:true})) if (Number.isFinite(a.effect.getTiming().iterations)) a.finish()
      await settle()
    }
    await finish()
    check(at('seek').width===deck().width && at('louder').bottom<=800,'expanded scrub and volume controls')
    check(q('browser').inert && q('verses').hidden && q('queuePanel').hidden,'jacket-only player')
    check(Math.abs(deck().left+deck().width/2-640)<2 && deck().width===deck().height,'landscape centered jacket')
    check(q('duration').textContent==='-2:38'&&count('lyrics')===0,'remaining time and no unnecessary lyrics')
    const coverWidth=deck().width
    await inspect('art-only')
    await tap(q('queueToggle'))
    await finish()
    check(deck().right<q('queuePanel').getBoundingClientRect().left && deck().width===coverWidth,'translated deck')
    check(q('queueStrip').children.length===rows.length && q('verses').hidden,'actual up next list')
    check(q('queueStrip').children[0].disabled && q('queueStrip').children[1].dataset.slot==='1','current slot')
    await inspect('queue')
    await tap(q('shuffle'))
    check(shuffle===1 && q('shuffle').getAttribute('aria-pressed')==='true','enable shuffle')
    await tap(q('shuffle'))
    for(const mode of [2,1,0]) {
      await tap(q('repeat'))
      check(repeat===mode && q('repeat').classList.contains('single')===(mode===1),'repeat mode')
    }
    q('queueBox').dispatchEvent(new WheelEvent('wheel',{deltaY:184,cancelable:true}))
    await new Promise(r=>requestAnimationFrame(r))
    check(q('queueStrip').style.transform.includes('-184'),'draggable queue')
    await tap(q('queueStrip').querySelector('[data-slot="4"]'))
    check(calls.some(([,a])=>a.kind==='jump' && a.slot===4 && a.ref===rows[4].ref),'queue jumps by slot')
    await tap(q('queueToggle'))
    check(q('queuePanel').hidden && q('verses').hidden,'back to center')
    await tap(q('verseToggle'))
    await finish()
    check(current()?.textContent===lines[4][1] && q('browser').inert,'time synchronized on entry')
    check(q('artist').getBoundingClientRect().bottom<=q('seek').getBoundingClientRect().top+2,'expanded text avoids seek')
    check(q('closeLyrics').getBoundingClientRect().top>=0,'visible return')
    await inspect('full')
    state.status='Paused';state.canPlay=true;state.position=66;state.positionMs=66752;notify({...state})
    check(current()?.textContent===lines[5][1],'playhead advanced')
    await tap(q('lines').children[7])
    const [op,args]=calls.at(-1)
    check(op==='music.control'&&args.action==='seek'&&args.value===lines[7][0]/216000,'tap timed line')
    check(!q('locating').hidden && current()?.textContent===lines[5][1],'do not fake seek')
    state.position=81;state.positionMs=81420;notify({...state})
    check(q('locating').hidden && current()?.textContent===lines[7][1],'confirm seek')
    q('verseBox').dispatchEvent(new WheelEvent('wheel',{deltaY:-175,cancelable:true}))
    check(!q('follow').hidden,'manual browsing')
    await tap(q('follow'))
    check(q('follow').hidden,'return to current')
    await tap(q('closeLyrics'))
    check(q('strip').style.transform===saved && !q('browser').inert,'list position restored')
    await tap(q('showQueue'))
    await finish()
    check(!q('queuePanel').hidden && q('verses').hidden && at('deck').width===coverWidth,'queue shortcut')
    await tap(q('closeLyrics'))
    await finish()
    check(q('strip').style.transform===saved && Math.abs(at('deck').width-main.width)<1,'queue returns to library in place')
    await tap(q('shuffle'))
    check(shuffle===1 && q('shuffle').getAttribute('aria-pressed')==='true','shuffle from library')
    await tap(q('shuffle'))
    await tap(q('lyrics'))
    check(count('lyrics')===1&&count('artwork')===1,'no per-tick download')
    await song(9)
    await song(10)
    late({code:'ok',lines:[[0,'old track']]})
    await settle()
    check(!q('lines').querySelector('button')&&!current()&&!q('lines').textContent.includes('old track'),'safe untimed text and stale result')
    await inspect('plain')
    await song(11)
    check(!q('verseNotice').hidden && !q('lines').childElementCount,'missing lyrics')
    await inspect('unavailable')
    notify({...state, generation:12, status:'Playing', length:0})
    check(q('browser').inert && q('verseNotice').classList.contains('waiting'),'next track clock pending')
    notify({available:true,active:true,native:true,status:'Stopped'})
    check(!q('browser').inert && q('verses').hidden && q('lyrics').hidden,'queue end restores library')
    check(q('strip').style.transform===saved && q('jacket').hidden,'queue end clears cover and keeps scroll')
    await song(13)
    await tap(q('lyrics'))
    check(current() && artAttempts===1 && q('jacket').src===state.cover,'lyrics before cover retry')
    await new Promise(r=>setTimeout(r,3800))
    await q('jacket').decode()
    check(current() && q('jacket').naturalWidth===640 && artAttempts===2,'one cover retry preserves lyrics')
    check(count('artwork')===6,'cancel old track retry')
    await song(14)
    async function until(test) {
      for (let i=0;i<100 && !test();i++) await new Promise(r=>setTimeout(r,15))
    }
    await until(()=>notices.length)
    check(notices.length===1 && current()?.textContent==='179','keep partial lyrics after page failure')
    notify({...state})
    await settle()
    check(offsets.length===2,'no retry loop on player tick')
    await tap(q('closeLyrics'))
    await tap(q('lyrics'))
    await until(()=>current()?.textContent==='814')
    check(offsets.join(',')==='0,180,180,360,540,720','resume exact missing page')
    check(current()?.textContent==='814' && q('lines').childElementCount<=98,'follow across 640 lines with bounded DOM')
    await tap(q('lines').firstElementChild)
    check(!q('follow').hidden && q('lines').querySelector('[data-verse="700"]'),'browse previous page')
    await tap(q('follow'))
    check(current()?.textContent==='814','return to playhead across pages')
    q('closeLyrics').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))
    await completeFlight()
    check(q('verses').hidden && !q('browser').inert,'keyboard return to list')
  } finally {dispose()}
  check(notify===null,'release current track')
}

async function returnFromClock(root) {
  let reads=0,tailReads=0,notify,revoke
  const state={available:true,native:true,active:true,status:'Stopped',playerId:'1'.repeat(24)}
  const host={
    on(k,fn) { notify=fn; return ()=>{notify=null} },
    async call(op,args) {
      if (op==='music.status') return {...state}
      if (op==='music.collection' && args.kind==='charts')
        return {code:'ok',region:'us',signed:true,rows:[]}
      if (op==='music.collection' && args.kind==='albums')
        return new Promise(resolve=>{revoke=resolve})
      if (op==='music.collection' && args.kind==='songs') {
        if (args.offset) {
          check(args.offset===17,'real continuation offset')
          tailReads++
          return {code:'ok',region:'us',signed:true,more:0,rows:Array.from({length:12},(_,i)=>({
            title:'Tail '+i,subtitle:'A',available:true,type:'songs',duration:216,ref:String(i+50).padStart(24,'0')
          }))}
        }
        const prefix=++reads
        return {code:'ok',region:'us',signed:true,more:reads===1 ? 17 : 0,rows:Array.from({length:12},(_,i)=>({
          title:prefix+' / '+i,subtitle:'A',available:true,type:'songs',duration:216,ref:String(i+2).padStart(24,'0')
        }))}
      }
      throw Error('unexpected read')
    },toast(){throw Error('unexpected message')},go(){},
  }
  const row=()=>root.querySelector('[data-id=rows] button bdi')?.textContent
  const enter=async()=>{ const leave=mount(root,host); await settle(); return leave }
  let leave=await enter()
  try {
    check(reads===1 && row()==='1 / 0','library initial read')
    check(recallLibrary(state)?.rows.length===12,'initial batch cached before covers or unmount')
    root.querySelector('[data-id=list]').dispatchEvent(new WheelEvent('wheel',{deltaY:242,cancelable:true}))
    await new Promise(r=>requestAnimationFrame(r))
    root.querySelector('[data-tab=charts]').click()
    await settle()
    check(recallLibrary(state)?.scroll===242,'switching away captures the songs offset')
    leave()
    leave=await enter()
    check(reads===1 && row()==='1 / 0','clock returns from the live cache')
    check(root.querySelector('[data-id=strip]').style.transform.includes('-242'),'clock restores scroll')
    root.querySelector('[data-id=list]').dispatchEvent(new WheelEvent('wheel',{deltaY:895,cancelable:true}))
    await new Promise(r=>requestAnimationFrame(r))
    await settle()
    const before=root.querySelector('[data-id=strip]').style.transform
    check(before.includes('-1137') && tailReads===1,'scrolled into second batch')
    leave()
    leave=await enter()
    check(reads===1 && tailReads===1 && root.querySelector('[data-id=strip]').style.transform===before &&
      root.querySelector('[data-position="14"]').textContent.includes('Tail 2'),'clock restores visible second batch without a read')
    root.querySelector('[data-id=refresh]').click()
    await settle()
    check(reads===2 && row()==='2 / 0','manual reload replaces snapshot')
    leave()
    state.playerId='2'.repeat(24)
    leave=await enter()
    check(reads===3 && row()==='3 / 0','new process never reuses old handles')
    notify({available:true,active:false,status:'Stopped'})
    await settle()
    check(!row(),'disconnection forgets songs')
    state.playerId='3'.repeat(24)
    notify({...state})
    root.querySelector('[data-id=refresh]').click()
    await settle()
    check(reads===4 && row()==='4 / 0','refresh restarts an empty shelf after disconnect')
    const first=root.querySelector('[data-id=rows] button')
    const songs=root.querySelector('[data-scope=songs]')
    root.querySelector('[data-scope=albums]').click()
    check(!first.isConnected && songs.isConnected && songs.getAttribute('aria-pressed')==='false','switch only the row window')
    root.querySelector('[data-scope=songs]').click()
    check(row()==='4 / 0','cached songs while another read is pending')
    check(first===root.querySelector('[data-id=rows] button') && songs.getAttribute('aria-pressed')==='true','reuse the actual song buttons')
    revoke({code:'denied',signed:true,region:'us'})
    await settle()
    check(!first.isConnected && !row() && !recallLibrary(state),'late denial clears current and saved rows')
  } finally { leave() }
  check(!recallLibrary(state),'leaving after revocation cannot save the old page again')
}

async function skipFeedback(root) {
  const track={available:true,active:true,native:true,status:'Playing',playerId:'1'.repeat(24),
    title:'A',artist:'B',generation:4,length:181,position:42,canNext:true,canPrevious:true,
    volume:18,volumeAt:1,canPause:true,canSeek:true}
  let emit, pending, attempts=0, covers=0
  const reads=[]
  const rows=['A','D'].map((title,slot)=>({title,slot,type:'songs',ref:String(slot+1).repeat(24),
    subtitle:'B',duration:181,available:true}))
  const messages=[]
  const leave=mount(root,{
    on(_,fn){emit=fn;return ()=>{emit=null}},
    async call(op,args){
      if (op==='music.status') return {...track}
      if (op==='music.control') {
        attempts++
        return new Promise((resolve,reject)=>{pending={resolve,reject}})
      }
      if (args.kind==='songs') return {code:'ok',signed:true,region:'us',rows:[]}
      if (args.kind==='queue') {
        reads.push(args.generation)
        return {code:'ok',rows,position:args.generation===4?0:1,total:2,shuffle:0,repeat:0}
      }
      if (args.kind==='artwork') { covers++; return {code:'ok',album:'C'} }
      throw Error('unexpected request')
    },
    toast(t){messages.push(t)},go(){throw Error('unexpected route')},
  })
  const q=id=>root.querySelector('[data-id='+id+']')
  try {
    await settle()
    q('next').click()
    check(q('artist').textContent.includes('下一首') && q('next').disabled,'skip on first paint')
    pending.resolve({...track})
    await settle()
    emit({...track,volume:23,volumeAt:2,position:43,ref:'1'.repeat(24)})
    check(q('level').textContent==='23%' && !q('toggle').disabled,'volume and pause after transport ack')
    check(q('shuffle').disabled && q('repeat').disabled,'mode buttons wait for the new clock after skip ack')
    q('showQueue').click()
    await settle()
    check(!q('queuePanel').hidden && q('queueStrip').querySelector('[data-slot="1"]').disabled &&
      !q('queueBox').inert && reads.length===1,'pending skip allows scrolling but blocks a conflicting queue jump')
    check(q('previous').disabled && q('seek').getAttribute('aria-disabled')==='true' &&
      !q('album').getClientRects().length,'no old seek or album while waiting for a new clock')
    q('next').click()
    check(attempts===1,'no second skip from the same clock')
    emit({...track,title:'',artist:'',length:0,status:'Stopped',generation:5,canPause:false})
    check(q('title').textContent==='A' && q('next').disabled,'no blank title between recordings')
    emit({...track,title:'D',generation:6,status:'Paused',canPlay:true,position:0})
    await settle()
    check(q('next').disabled && q('toggle').disabled && q('artist').textContent.includes('下一首') &&
      covers===1,'defer new artwork and controls until playback starts')
    check(reads.length===1,'no queue work against the intermediate clock')
    q('verseToggle').click()
    await settle()
    check(covers===1,'opening lyrics does not force a fetch for an unconfirmed title')
    q('queueToggle').click()
    Object.assign(track,{title:'D',generation:6,position:0})
    emit({...track})
    check(q('title').textContent==='D' && q('artist').textContent==='B' && !q('next').disabled && covers===2,'new song confirmed')
    await settle()
    check(reads.join(',')==='4,6' && !q('shuffle').disabled && !q('repeat').disabled &&
      q('queueStrip').firstElementChild.dataset.slot==='1','one fresh queue read on confirmed playback')
    q('previous').click()
    check(q('artist').textContent.includes('上一首'),'direction')
    pending.reject(new Error('切歌失败'))
    await settle()
    check(messages.length===1 && !q('next').disabled && q('artist').textContent==='B','rejected skip')
    check(!q('repeat').disabled && !q('shuffle').disabled,'rejected skip releases queue')
    emit({...track,position:48})
    q('previous').click()
    emit({...track,position:0})
    pending.resolve({...track,position:48})
    await settle()
    check(!q('previous').disabled && q('artist').textContent==='B','same recording restarted before ack')
    q('next').click()
    pending.resolve({...track})
    await settle()
    q('toggle').click()
    pending.resolve({...track,status:'Paused',canPlay:true})
    await settle()
    check(!q('toggle').disabled && !q('next').disabled && q('artist').textContent==='B',
      'an intentional pause cancels the pending transition')
  } finally { leave() }
}

async function alternateVersions(root,inspect) {
  const rows=[181,206].map((duration,i)=>({title:'A',subtitle:'B',duration,
    type:'songs',available:true,ref:String(i+1).repeat(24)}))
  const state={available:true,active:true,native:true,status:'Playing',playerId:'9'.repeat(24),
    title:'A',artist:'B',canPause:true,canSeek:true,generation:1,length:181,position:179,ref:rows[0].ref}
  let notify,selection,finish,toggled=false
  const leave=mount(root,{
    on(_,fn){notify=fn;return ()=>{notify=null}},
    async call(op,args){
      if (op==='music.status') return {...state}
      if (op==='music.control') { toggled=true; return {...state} }
      if (args.kind==='songs') return {code:'ok',signed:true,region:'us',rows}
      if (args.kind==='artwork') return {code:'ok',album:'A'}
      if (args.kind==='playlists') return {code:'ok',signed:true,region:'us',
        rows:[{type:'playlists',title:'歌单甲',available:true,ref:'7'.repeat(24)}]}
      if (args.kind==='queue') return {code:'ok',rows:[],position:0,total:2,shuffle:0,repeat:0}
      if (args.kind==='play') {
        selection=args.ref
        return new Promise(resolve=>{finish=resolve})
      }
      throw Error('unexpected request')
    },
    toast(){throw Error('unexpected message')},go(){throw Error('unexpected route')},
  })
  const buttons=()=>[...root.querySelectorAll('[data-id=rows] .mu-entry')]
  const active=()=>buttons().filter(b=>b.classList.contains('now'))
  try {
    await settle()
    check(active().length===1 && active()[0]===buttons()[0],'first version identified by reference')
    Object.assign(state,{generation:2,length:205,position:2,ref:''})
    notify({...state})
    await settle()
    check(active().length===1 && active()[0]===buttons()[1],'natural change highlights just the other version')
    buttons()[0].click()
    await settle()
    check(!root.querySelector('[data-id=album]').getClientRects().length,'do not mix pending title with previous album')
    check(!toggled && selection===rows[0].ref && buttons()[0].classList.contains('waiting'),
      'the other recording starts a new request instead of pausing')
    const zone=root.querySelector('[data-id=list]')
    const lists=root.querySelector('[data-scope=playlists]')
    check(!zone.inert && !lists.disabled && !lists.closest('[inert]'),'browsing remains interactive during selection')
    lists.click()
    await settle()
    check(buttons()[0].textContent.includes('歌单甲') && root.querySelector('[data-id=artist]').textContent.includes('正在载入'),
      'new page visible without losing the loading song')
    finish({code:'ok'})
    await settle()
    check(buttons()[0].textContent.includes('歌单甲') && !root.querySelector('[data-id=artist]').textContent.includes('正在载入'),
      'finishing playback keeps the visited list')
    const byline=()=>root.querySelector('[data-id=artist]').textContent
    const transport=root.querySelector('[data-id=toggle]')
    check(byline().includes('正在同步') && transport.disabled,'old recording cannot take over after SDK ack')
    const badge=root.querySelector('[data-id=status]').parentElement
    const cover=root.querySelector('[data-id=deck]').getBoundingClientRect()
    const flag=badge.getBoundingClientRect()
    check(!badge.hidden && flag.width>0 && flag.left>=cover.left && flag.right<=cover.right &&
      flag.top>=cover.top && flag.bottom<=cover.bottom && flag.right<=root.querySelector('[data-id=info]').getBoundingClientRect().left,
      'sync indicator stays inside the jacket, clear of the artist')
    await inspect('syncing')
    const seek=root.querySelector('[data-id=seek]')
    check(seek.getAttribute('aria-disabled')==='true' && seek.getAttribute('aria-valuemax')==='0' &&
      root.querySelector('[data-id=position]').textContent==='-:--','an acknowledged title cannot seek the previous song')
    notify({...state,status:'Stopped',title:'',ref:'',length:0})
    await settle()
    check(root.querySelector('[data-id=title]').textContent==='A' && byline().includes('正在同步'),
      'keep the accepted song through a stopped clock')
    Object.assign(state,{generation:3,length:181,position:0,ref:rows[0].ref})
    notify({...state})
    await settle()
    check(byline()==='B' && !transport.disabled && seek.getAttribute('aria-disabled')==='false' &&
      seek.getAttribute('aria-valuemax')==='181','matching clock reveals the selected recording and releases seek')
  } finally { leave() }
}

async function queueHandoff(root) {
  const idle={available:true,active:true,native:true,playerId:'4'.repeat(24),status:'Stopped'}
  const track={...idle,status:'Playing',title:'A',length:60,position:10,canPause:true,generation:1}
  const rows=['A','B'].map((title,slot)=>({title,slot,type:'songs',ref:String(slot).repeat(24),
    subtitle:'',duration:60,available:true}))
  let notify,jump,refresh,position=0
  const leave=mount(root,{
    on(_,fn){notify=fn;return ()=>{notify=null}},
    async call(op,args){
      if (op==='music.status') return jump ? new Promise(resolve=>{refresh=resolve}) : track
      if (args.kind==='songs') return {code:'ok',signed:true,region:'us',rows}
      if (args.kind==='artwork') return {code:'ok',album:'Test'}
      if (args.kind==='queue') return {code:'ok',rows,position,total:2,shuffle:0,repeat:0}
      if (args.kind==='jump' && args.slot===1) return new Promise(resolve=>{jump=resolve})
      throw Error('unexpected request')
    },
    toast(){throw Error('unexpected message')},go(){throw Error('unexpected route')},
  })
  const q=id=>root.querySelector('[data-id="'+id+'"]')
  try {
    await settle()
    q('deck').click()
    q('queueToggle').click()
    await settle()
    q('queueStrip').querySelector('[data-slot="1"]').click()
    notify(idle)
    await settle()
    check(jump && !q('queuePanel').hidden && q('browser').inert,'queue stays open while jumping')
    check(q('toggle').disabled && !root.firstElementChild.classList.contains('playing') &&
      q('position').textContent==='-:--','no simulated playback during the gap')
    jump({code:'ok'})
    await settle()
    check(refresh && !q('queuePanel').hidden,'await new status in queue')
    refresh(idle)
    await settle()
    check(!q('queuePanel').hidden,'stopped refresh can precede new track')
    position=1
    notify({...track,generation:2,title:'B'})
    await settle()
    check(!q('queuePanel').hidden && q('title').textContent==='B' &&
      q('queueStrip').querySelector('[data-slot="1"]').disabled,'queue follows confirmed second track')
    notify(idle)
    notify({...track,generation:3})
    await settle()
    check(!q('queuePanel').hidden,'short same-player gap keeps the split view')
    notify({available:true,active:false,status:'Stopped'})
    check(q('queuePanel').hidden && !q('browser').inert,'disconnection exits immediately')
  } finally { leave() }
}

async function coldStart(root,inspect) {
  const tag='a'.repeat(32)
  const rows=Array.from({length:12},(_,i)=>({type:'songs',title:'海边组曲  ·  '+(i+1),subtitle:'林语',
    duration:224,available:true,hasCover:true,cover:jacket(i%5,96)}))
  let deliver,reads=0,plays=[],publish
  const idle={available:true,active:false,status:'Stopped',volume:0,volumeAt:10}
  const leave=mount(root,{
    on(_,fn){publish=fn;return ()=>{publish=null}},
    async call(op,args) {
      if(op==='music.status')return {...idle,
        landing:args?.landing ? {rows,region:'us',tag} : undefined}
      if(op==='music.collection' && args.kind==='songs') {
        reads++
        return new Promise(resolve=>{deliver=resolve})
      }
      if(op==='music.collection' && args.kind==='play') {
        plays.push(args)
        return {code:'ok',signed:true,region:'us'}
      }
      throw Error('unexpected cold read')
    },toast(){throw Error('unexpected message')}
  })
  const q=id=>root.querySelector('[data-id="'+id+'"]')
  try {
    await settle()
    check(reads===1 && !q('cached').hidden && q('all').hidden && q('refresh').hidden,'one read for cold cache')
    const row=q('rows').querySelector('button')
    check(row?.textContent.includes(rows[0].title) && row.querySelector('img'),'display cache before live read')
    row.click()
    await settle()
    check(row.classList.contains('waiting') && !plays.length,'cold tap deferred')
    check(q('title').textContent===rows[0].title && q('artist').textContent.includes('正在连接'),'cold player feedback')
    check(q('levelToggle').classList.contains('silent') && !q('levelToggle').disabled,'master at zero')
    publish({...idle,volume:5,volumeAt:11})
    check(q('levelFlash').textContent==='5%' && !q('levelFlash').hidden,'key before player ready')
    publish({...idle,volume:0,volumeAt:12})
    await inspect('cold-library')
    row.click()
    check(!row.classList.contains('waiting') && !plays.length,'tap again cancels')
    q('list').dispatchEvent(new WheelEvent('wheel',{deltaY:228,cancelable:true}))
    await new Promise(r=>requestAnimationFrame(r))
    const previous=q('rows').style.transform
    deliver({code:'ok',signed:true,region:'us',tag,
      rows:rows.map((row,i)=>({...row,ref:String(i).padStart(24,'0')}))})
    await settle()
    check(q('cached').hidden && !q('all').hidden && !q('refresh').hidden && !plays.length,'cold cache replaced')
    check(q('rows').style.transform===previous,'cold scroll maintained')
  } finally {leave()}
}
